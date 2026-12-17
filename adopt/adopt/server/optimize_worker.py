"""The optimize worker: claims queued optimize runs and computes their plans.

Run as `python -m adopt.server.optimize_worker` (the `optimize-worker`
deployment). The queue itself is `optimize_runs.py`; the design is in
planning/optimize-runs.md, modelled on fly's exporter.

Each claimed run is computed in a child process, not the worker thread: the
Graph calls on the plan path have no socket timeout, and only a process can be
stopped when a read hangs past MAX_RUN_SECONDS.
"""

import logging
import multiprocessing
import os
import signal
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

from environs import Env

from . import optimize_runs as runs

env = Env()

POLL_INTERVAL_SECONDS = env.float("OPTIMIZE_POLL_INTERVAL_SECONDS", 2)
WORKER_THREADS = env.int("OPTIMIZE_WORKER_THREADS", 2)
# The liveness probe checks this file's age (devops/helm/templates/workers.yaml).
ALIVE_FILE = Path(env("OPTIMIZE_WORKER_ALIVE_FILE", "/tmp/optimize-worker-alive"))

log = logging.getLogger("adopt.optimize_worker")

# Spawn, not fork: the parent has threads (workers, heartbeats), and a forked
# child inherits whatever locks they held at that instant.
_mp = multiprocessing.get_context("spawn")


def plan_in_child(study_id: str, conn) -> None:
    """Child process entry: compute the plan and send `("ok", instructions)` or
    `("error", {status, detail})` back through `conn`."""
    from ..facebook.api import fail_fast

    logging.basicConfig(level=logging.INFO)
    try:
        # A Graph error ends the run at once instead of sleeping in the
        # cron's retry loop: a researcher is waiting on this.
        with fail_fast():
            conn.send(("ok", runs.plan_study(study_id)))
    except BaseException as e:
        logging.exception(f"Optimize plan failed for study {study_id}")
        conn.send(("error", runs.error_for(e)))
    finally:
        conn.close()


@contextmanager
def heartbeating(cnf, run_id, attempt: int, interval: float):
    """Refresh the run's lock every `interval` seconds while the block runs. A
    failed heartbeat is logged and retried; if they keep failing the run is
    reset as stale, which is the right outcome for a worker cut off from the
    database."""
    stop = threading.Event()

    def beat():
        while not stop.wait(interval):
            try:
                runs.heartbeat(cnf, run_id, attempt)
            except Exception:
                log.warning(
                    f"Heartbeat failed for optimize run {run_id}", exc_info=True
                )

    t = threading.Thread(target=beat, daemon=True, name=f"heartbeat-{run_id}")
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join()


class Shutdown:
    """Whether this process is shutting down, and what each worker is running.
    Claiming and recording a run happen under one lock with the shutdown
    check, so every run is either refused or seen by `begin()`."""

    def __init__(self):
        self.requested = threading.Event()
        self._lock = threading.Lock()
        self._running: dict = {}

    def claim(self, worker_id, claim: Callable[[], Optional[dict]]):
        with self._lock:
            if self.requested.is_set():
                return None
            run = claim()
            if run is not None:
                self._running[worker_id] = {"run": run, "process": None}
            return run

    def started(self, worker_id, process) -> None:
        with self._lock:
            if worker_id in self._running:
                self._running[worker_id]["process"] = process

    def done(self, worker_id) -> None:
        with self._lock:
            self._running.pop(worker_id, None)

    def begin(self) -> list:
        """Refuse every later claim; return what is running."""
        with self._lock:
            self.requested.set()
            return list(self._running.values())


def run_attempt(
    cnf,
    run: dict,
    *,
    target=plan_in_child,
    max_seconds: Optional[float] = None,
    heartbeat_seconds: Optional[float] = None,
    on_start: Callable = lambda process: None,
) -> str:
    """Compute one claimed run in a child process and record the outcome.
    Returns the status written, or "" if the row had moved on (expired or
    reset) and nothing was written."""
    max_seconds = runs.MAX_RUN_SECONDS if max_seconds is None else max_seconds
    heartbeat_seconds = (
        runs.HEARTBEAT_SECONDS if heartbeat_seconds is None else heartbeat_seconds
    )
    run_id, attempt = run["id"], run["attempts"]

    receive, send = _mp.Pipe(duplex=False)
    process = _mp.Process(target=target, args=(str(run["study_id"]), send), daemon=True)
    deadline = time.monotonic() + max_seconds

    with heartbeating(cnf, run_id, attempt, heartbeat_seconds):
        process.start()
        send.close()
        on_start(process)
        outcome = None
        while outcome is None:
            if receive.poll(0.5):
                try:
                    outcome = receive.recv()
                except EOFError:
                    process.join(5)
                    outcome = (
                        "error",
                        {
                            "status": 500,
                            "detail": "The optimize process exited unexpectedly "
                            f"(exit code {process.exitcode}). Nothing was "
                            "changed on Facebook.",
                        },
                    )
            elif time.monotonic() > deadline:
                process.kill()
                outcome = ("error", {"status": 504, "detail": runs.timed_out_message()})
        process.join(10)
        receive.close()

    kind, payload = outcome
    if kind == "ok":
        written = runs.finish_run(cnf, run_id, attempt, payload)
        status = runs.FINISHED
    else:
        written = runs.fail_run(cnf, run_id, attempt, payload)
        status = runs.FAILED
    log.info(
        f"Optimize run {run_id} (attempt {attempt}): {status}"
        + ("" if written else ", not recorded: the run had already moved on")
    )
    return status if written else ""


def worker_loop(worker_id, cnf, shutdown: Shutdown, poll_interval: float) -> None:
    log.info(f"Optimize worker {worker_id} started")
    while not shutdown.requested.is_set():
        try:
            run = shutdown.claim(worker_id, lambda: runs.claim_run(cnf))
            if run is None:
                shutdown.requested.wait(poll_interval)
                continue
            try:
                run_attempt(cnf, run, on_start=lambda p: shutdown.started(worker_id, p))
            finally:
                shutdown.done(worker_id)
        except BaseException:
            log.exception(f"Optimize worker {worker_id}: unexpected error")
            shutdown.requested.wait(poll_interval)


def handle_sigterm(cnf, shutdown: Shutdown, exit=os._exit) -> None:
    """Stop the running plans, put their runs back in the queue for another pod,
    and exit. Kubernetes kills the pod shortly after SIGTERM anyway, and a
    released run is picked up on the next poll rather than after STALE_SECONDS."""
    running = shutdown.begin()
    log.info(f"SIGTERM: releasing {len(running)} optimize run(s) and exiting")
    for entry in running:
        run = entry["run"]
        # Released before the kill: the worker thread records a failure when
        # its child dies, and the release must win that race.
        try:
            runs.release_run(cnf, run["id"], run["attempts"])
        except Exception:
            log.exception(f"Could not release optimize run {run['id']}")
        if entry["process"] is not None:
            entry["process"].kill()
    exit(0)


def check_timing() -> None:
    """A lock that goes stale before three heartbeats would reset live runs and
    compute every slow plan twice."""
    if runs.STALE_SECONDS < 3 * runs.HEARTBEAT_SECONDS:
        raise ValueError(
            f"OPTIMIZE_STALE_SECONDS={runs.STALE_SECONDS} must be at least three "
            f"heartbeats (OPTIMIZE_HEARTBEAT_SECONDS={runs.HEARTBEAT_SECONDS})"
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    check_timing()
    cnf = runs.db_cnf
    shutdown = Shutdown()
    signal.signal(signal.SIGTERM, lambda *_: handle_sigterm(cnf, shutdown))

    def start(i):
        t = threading.Thread(
            target=worker_loop,
            args=(i, cnf, shutdown, POLL_INTERVAL_SECONDS),
            daemon=True,
            name=f"optimize-worker-{i}",
        )
        t.start()
        return t

    log.info(f"Starting {WORKER_THREADS} optimize worker thread(s)")
    threads = [start(i) for i in range(WORKER_THREADS)]
    while True:
        ALIVE_FILE.touch()
        for i, t in enumerate(threads):
            if not t.is_alive():
                log.warning(f"Optimize worker {i} died, restarting it")
                threads[i] = start(i)
        time.sleep(10)


if __name__ == "__main__":
    main()
