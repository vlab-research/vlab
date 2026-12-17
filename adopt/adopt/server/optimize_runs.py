"""Optimize runs: a study's plan computed off the request path.

`POST /{org}/optimize/{slug}/runs` queues a run and answers at once; the
`optimize-worker` deployment (`optimize_worker.py`) claims it, computes the
plan, and writes the instructions or the error back to the row; the dashboard
polls `GET …/runs/{id}`. Modelled on fly's export queue. The design, and where
it differs from exports, is in planning/optimize-runs.md.

The queue functions take the connection string so tests can point them at
their own database.
"""

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Annotated, Any, Optional, Sequence

from environs import Env
from facebook_business.exceptions import FacebookRequestError
from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from ..db import execute, query
from ..facebook.api import is_rate_limit
from .db import db_cnf, get_study_id
from .deps import User, get_current_user

env = Env()

REQUESTED = "Requested"
PROCESSING = "Processing"
FINISHED = "Finished"
FAILED = "Failed"
ACTIVE = (REQUESTED, PROCESSING)

# A running attempt heartbeats every HEARTBEAT_SECONDS, so a lock older than
# STALE_SECONDS means its worker died; the run is retried until MAX_ATTEMPTS.
HEARTBEAT_SECONDS = env.int("OPTIMIZE_HEARTBEAT_SECONDS", 20)
STALE_SECONDS = env.int("OPTIMIZE_STALE_SECONDS", 90)
MAX_ATTEMPTS = env.int("OPTIMIZE_MAX_ATTEMPTS", 2)
# Runs take about 90s; one still going at 10 minutes is stuck on a read.
MAX_RUN_SECONDS = env.int("OPTIMIZE_MAX_RUN_SECONDS", 600)
# Long enough to wait behind other studies' runs, short enough that a missing
# worker shows up as an error instead of a spinner.
QUEUE_TIMEOUT_SECONDS = env.int("OPTIMIZE_QUEUE_TIMEOUT_SECONDS", 900)


class OptimizeInstruction(BaseModel):
    node: str
    action: str
    params: dict[str, Any]
    id: Optional[str] = None


class RunError(BaseModel):
    status: int
    detail: str


class OptimizeRun(BaseModel):
    id: str
    status: str
    attempts: int
    created_at: datetime
    claimed_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    age_seconds: float
    instructions: Optional[Sequence[OptimizeInstruction]] = None
    error: Optional[RunError] = None


class OptimizeRunResult(BaseModel):
    data: Optional[OptimizeRun]


def facebook_http_error(e: FacebookRequestError) -> HTTPException:
    """The HTTP shape of a Graph error raised under `fail_fast`.

    A rate limit (code 17) is a 429 carrying Meta's own "wait a bit" text, so
    the dashboard shows the researcher something they can act on instead of
    "something went wrong". Every other Graph error is a 500 with the message.
    """
    if is_rate_limit(e):
        body = e.body() if isinstance(e.body(), dict) else {}
        user_msg = body.get("error", {}).get("error_user_msg") or e.api_error_message()
        return HTTPException(
            status_code=429,
            detail=(
                "Facebook is rate limiting this ad account, so nothing was "
                f"changed. {user_msg} (Graph error 17)"
            ),
        )
    return HTTPException(status_code=500, detail=f"{e}")


def error_for(e: BaseException) -> dict:
    """What a failed plan stores as the run's error: the status and detail the
    synchronous route would have answered with."""
    if isinstance(e, FacebookRequestError):
        http = facebook_http_error(e)
        return {"status": http.status_code, "detail": str(http.detail)}
    if isinstance(e, HTTPException):
        return {"status": e.status_code, "detail": str(e.detail)}
    return {"status": 500, "detail": str(e)[:2000]}


def plan_study(study_id: str) -> list[dict]:
    """The study's instructions, as `GET /{org}/optimize/{slug}` computes them."""
    from ..malaria import load_basics, update_ads_for_campaign

    study, state = load_basics(study_id, db_cnf, env)
    instructions, _ = update_ads_for_campaign(db_cnf, study, state)
    return [
        OptimizeInstruction(**i._asdict()).model_dump(mode="json") for i in instructions
    ]


# --------------------------------------------------------------------------
# The queue
# --------------------------------------------------------------------------

_RUN_COLUMNS = """
    id, study_id, status, attempts, created_at, claimed_at, finished_at,
    result, error, EXTRACT(EPOCH FROM now() - created_at)::FLOAT8 AS age_seconds
"""


def _one(cnf, q, vals=()) -> Optional[dict]:
    rows = list(query(cnf, q, vals, as_dict=True))
    return rows[0] if rows else None


def expire_runs(cnf, study_id: Optional[str] = None) -> None:
    """Resolve runs no worker will finish. Idempotent, so every worker poll and
    every read of a run may call it.

    - An attempt past MAX_RUN_SECONDS: Failed. Its worker kills it too, but a
      worker that died with it can't.
    - A lost lock (worker died): back to Requested, or Failed after MAX_ATTEMPTS.
    - Requested past QUEUE_TIMEOUT_SECONDS: Failed. Checked on read, so it
      holds when no worker is running at all.
    """
    scope, vals = ("AND study_id = %s", (study_id,)) if study_id else ("", ())
    fail = """
        UPDATE optimize_runs
        SET status = 'Failed', locked_at = NULL, finished_at = now(),
            error = jsonb_build_object('status', %s::INT, 'detail', %s::STRING)
        WHERE """

    execute(
        cnf,
        fail + "status = 'Processing' "
        f"AND claimed_at < now() - %s * INTERVAL '1 second' {scope}",
        (504, timed_out_message(), MAX_RUN_SECONDS, *vals),
    )
    execute(
        cnf,
        fail + "status = 'Processing' "
        f"AND locked_at < now() - %s * INTERVAL '1 second' AND attempts >= %s {scope}",
        (
            500,
            "The optimize worker stopped while computing this plan. Nothing "
            "was changed on Facebook. Try again; if it keeps happening, "
            "contact support.",
            STALE_SECONDS,
            MAX_ATTEMPTS,
            *vals,
        ),
    )
    execute(
        cnf,
        f"""
        UPDATE optimize_runs
        SET status = 'Requested', locked_at = NULL, claimed_at = NULL
        WHERE status = 'Processing'
          AND locked_at < now() - %s * INTERVAL '1 second' AND attempts < %s
        {scope}
        """,
        (STALE_SECONDS, MAX_ATTEMPTS, *vals),
    )
    execute(
        cnf,
        fail + "status = 'Requested' "
        f"AND created_at < now() - %s * INTERVAL '1 second' {scope}",
        (
            503,
            "No optimize worker picked this run up within "
            f"{QUEUE_TIMEOUT_SECONDS // 60} minutes. Nothing was changed on "
            "Facebook. Contact support.",
            QUEUE_TIMEOUT_SECONDS,
            *vals,
        ),
    )


def timed_out_message() -> str:
    return (
        f"The optimize run did not finish within {MAX_RUN_SECONDS // 60} "
        "minutes, so it was stopped. Nothing was changed on Facebook. Try "
        "again; if it keeps happening, contact support."
    )


def start_run(cnf, study_id: str, requested_by: str) -> dict:
    """A new Requested run for the study, or its active run if it has one."""
    expire_runs(cnf, study_id)
    # The active run can finish between the INSERT losing to it and the
    # SELECT that looks it up; then the next INSERT wins.
    for _ in range(3):
        row = _one(
            cnf,
            f"""
            INSERT INTO optimize_runs (study_id, requested_by) VALUES (%s, %s)
            ON CONFLICT (study_id) WHERE status IN ('Requested', 'Processing')
            DO NOTHING
            RETURNING {_RUN_COLUMNS}
            """,
            (study_id, requested_by),
        )
        if row:
            return row
        row = _one(
            cnf,
            f"""
            SELECT {_RUN_COLUMNS} FROM optimize_runs
            WHERE study_id = %s AND status IN ('Requested', 'Processing')
            """,
            (study_id,),
        )
        if row:
            return row
    raise RuntimeError(f"could not start or find an optimize run for {study_id}")


def get_run(cnf, study_id: str, run_id: str) -> Optional[dict]:
    expire_runs(cnf, study_id)
    return _one(
        cnf,
        f"SELECT {_RUN_COLUMNS} FROM optimize_runs WHERE id = %s AND study_id = %s",
        (run_id, study_id),
    )


def get_latest_run(cnf, study_id: str) -> Optional[dict]:
    expire_runs(cnf, study_id)
    return _one(
        cnf,
        f"""
        SELECT {_RUN_COLUMNS} FROM optimize_runs
        WHERE study_id = %s ORDER BY created_at DESC LIMIT 1
        """,
        (study_id,),
    )


def claim_run(cnf) -> Optional[dict]:
    """Claim the oldest Requested run. Find a candidate, then take it only if it
    is still Requested, so concurrent workers lose the race safely."""
    expire_runs(cnf)
    candidate = _one(
        cnf,
        "SELECT id FROM optimize_runs WHERE status = 'Requested' "
        "ORDER BY created_at LIMIT 1",
    )
    if not candidate:
        return None
    return _one(
        cnf,
        """
        UPDATE optimize_runs
        SET status = 'Processing', attempts = attempts + 1,
            claimed_at = now(), locked_at = now()
        WHERE id = %s AND status = 'Requested'
        RETURNING id, study_id, attempts
        """,
        (candidate["id"],),
    )


# The writes below are guarded on the attempt that was claimed, so an attempt
# that was reset or failed by `expire_runs` meanwhile can't touch the row.
_THIS_ATTEMPT = "id = %s AND status = 'Processing' AND attempts = %s"


def heartbeat(cnf, run_id, attempt: int) -> None:
    execute(
        cnf,
        f"UPDATE optimize_runs SET locked_at = now() WHERE {_THIS_ATTEMPT}",
        (run_id, attempt),
    )


def finish_run(cnf, run_id, attempt: int, instructions: list[dict]) -> bool:
    return bool(
        _one(
            cnf,
            f"""
            UPDATE optimize_runs
            SET status = 'Finished', result = %s, locked_at = NULL, finished_at = now()
            WHERE {_THIS_ATTEMPT} RETURNING id
            """,
            (Jsonb(instructions), run_id, attempt),
        )
    )


def fail_run(cnf, run_id, attempt: int, error: dict) -> bool:
    return bool(
        _one(
            cnf,
            f"""
            UPDATE optimize_runs
            SET status = 'Failed', error = %s, locked_at = NULL, finished_at = now()
            WHERE {_THIS_ATTEMPT} RETURNING id
            """,
            (Jsonb(error), run_id, attempt),
        )
    )


def release_run(cnf, run_id, attempt: int) -> None:
    """Back to the queue without counting the attempt: the worker being shut
    down is not the run's failure."""
    execute(
        cnf,
        f"""
        UPDATE optimize_runs
        SET status = 'Requested', attempts = attempts - 1,
            locked_at = NULL, claimed_at = NULL
        WHERE {_THIS_ATTEMPT}
        """,
        (run_id, attempt),
    )


def to_model(row: Optional[dict]) -> Optional[OptimizeRun]:
    if row is None:
        return None
    return OptimizeRun(
        id=str(row["id"]),
        status=row["status"],
        attempts=row["attempts"],
        created_at=row["created_at"],
        claimed_at=row["claimed_at"],
        finished_at=row["finished_at"],
        age_seconds=row["age_seconds"],
        instructions=row["result"],
        error=row["error"],
    )


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------

router = APIRouter()


def _study_id(user: User, org_id: str, slug: str) -> str:
    return str(get_study_id(user.user_id, org_id, slug))


@router.post("/{org_id}/optimize/{slug}/runs", status_code=202)
async def start_optimize_run(
    org_id: str,
    slug: str,
    user: Annotated[User, Depends(get_current_user)],
) -> OptimizeRunResult:
    """Queue a plan of the study, or return the run already queued or running."""
    study_id = await asyncio.to_thread(_study_id, user, org_id, slug)
    row = await asyncio.to_thread(start_run, db_cnf, study_id, user.user_id)
    logging.info(f"Optimize run {row['id']} for study {slug} is {row['status']}")
    return OptimizeRunResult(data=to_model(row))


@router.get("/{org_id}/optimize/{slug}/runs/latest")
async def get_latest_optimize_run(
    org_id: str,
    slug: str,
    user: Annotated[User, Depends(get_current_user)],
) -> OptimizeRunResult:
    study_id = await asyncio.to_thread(_study_id, user, org_id, slug)
    row = await asyncio.to_thread(get_latest_run, db_cnf, study_id)
    return OptimizeRunResult(data=to_model(row))


@router.get("/{org_id}/optimize/{slug}/runs/{run_id}")
async def get_optimize_run(
    org_id: str,
    slug: str,
    run_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> OptimizeRunResult:
    not_found = HTTPException(
        status_code=404, detail=f"Optimize run not found: {run_id}"
    )
    try:
        uuid.UUID(run_id)
    except ValueError:
        raise not_found
    study_id = await asyncio.to_thread(_study_id, user, org_id, slug)
    row = await asyncio.to_thread(get_run, db_cnf, study_id, run_id)
    if row is None:
        raise not_found
    return OptimizeRunResult(data=to_model(row))
