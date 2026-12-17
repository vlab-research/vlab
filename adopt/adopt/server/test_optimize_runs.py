"""Optimize runs: the queue (start, dedupe, claim, expire, release), the worker's
attempt handling, and the routes. Needs the test database (`make -C devops
test-db`, or VLAB_TEST_PG_URL)."""

import os
import uuid
from test.dbfix import _reset_db
from test.dbfix import cnf as db_conf
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from ..db import execute, query

os.environ["PG_URL"] = db_conf
os.environ["AUTH0_DOMAIN"] = "_"
os.environ["AUTH0_AUDIENCE"] = "_"
os.environ["API_KEY_DOMAIN"] = "test-domain"
os.environ["API_KEY_AUDIENCE"] = "test-audience"
os.environ["API_KEY_SECRET"] = "api-key-secret"

from . import api_keys as ak  # noqa: E402
from . import optimize_runs as runs  # noqa: E402
from . import optimize_worker as worker  # noqa: E402
from . import optimize_worker_test_targets as targets  # noqa: E402
from .server import app  # noqa: E402

client = TestClient(app)

USER = "test|111"
HEADERS = {"Authorization": "Bearer verysecret"}


def _setup(slugs=("foo-study",)):
    _reset_db()
    execute(db_conf, "insert into users (id) values (%s)", (USER,))
    org_id = uuid.uuid4()
    execute(db_conf, "insert into orgs (id, name) values (%s, %s)", (org_id, "org"))
    execute(
        db_conf,
        "insert into orgs_lookup (org_id, user_id) values (%s, %s)",
        (org_id, USER),
    )
    studies = {}
    for slug in slugs:
        rows = query(
            db_conf,
            "insert into studies (user_id, org_id, name, slug) "
            "values (%s, %s, %s, %s) returning id",
            (USER, org_id, slug, slug),
        )
        studies[slug] = str(list(rows)[0][0])
    return org_id, studies


def _row(run_id):
    return list(
        query(
            db_conf,
            "select * from optimize_runs where id = %s",
            (run_id,),
            as_dict=True,
        )
    )[0]


def _age(run_id, column, seconds):
    execute(
        db_conf,
        f"update optimize_runs set {column} = now() - %s * INTERVAL '1 second' "
        "where id = %s",
        (seconds, run_id),
    )


# --------------------------------------------------------------------------
# The queue
# --------------------------------------------------------------------------


def test_start_run_dedupes_per_study_while_active():
    _, studies = _setup(("a", "b"))
    first = runs.start_run(db_conf, studies["a"], USER)
    again = runs.start_run(db_conf, studies["a"], USER)
    other = runs.start_run(db_conf, studies["b"], USER)

    assert first["status"] == "Requested"
    assert again["id"] == first["id"]
    assert other["id"] != first["id"]

    claimed = runs.claim_run(db_conf)
    assert claimed["id"] == first["id"]
    assert runs.start_run(db_conf, studies["a"], USER)["id"] == first["id"]

    assert runs.finish_run(db_conf, first["id"], claimed["attempts"], [])
    assert runs.start_run(db_conf, studies["a"], USER)["id"] != first["id"]


def test_claim_takes_the_oldest_and_only_once():
    _, studies = _setup(("a", "b"))
    old = runs.start_run(db_conf, studies["a"], USER)
    runs.start_run(db_conf, studies["b"], USER)
    _age(old["id"], "created_at", 30)

    claimed = runs.claim_run(db_conf)
    assert claimed["id"] == old["id"]
    assert claimed["attempts"] == 1
    row = _row(old["id"])
    assert row["status"] == "Processing"
    assert row["locked_at"] is not None

    second = runs.claim_run(db_conf)
    assert second["id"] != old["id"]
    assert runs.claim_run(db_conf) is None


def test_finish_and_fail_only_touch_the_claimed_attempt():
    _, studies = _setup()
    run = runs.start_run(db_conf, studies["foo-study"], USER)
    claimed = runs.claim_run(db_conf)

    assert not runs.finish_run(db_conf, run["id"], claimed["attempts"] + 1, [])
    assert not runs.fail_run(db_conf, run["id"], claimed["attempts"] + 1, {})
    assert _row(run["id"])["status"] == "Processing"

    assert runs.finish_run(db_conf, run["id"], claimed["attempts"], targets.PLAN)
    row = _row(run["id"])
    assert row["status"] == "Finished"
    assert row["result"] == targets.PLAN
    assert row["finished_at"] is not None
    # Finished is final: a late failure from the same attempt is not recorded.
    assert not runs.fail_run(db_conf, run["id"], claimed["attempts"], {})


def test_a_lost_worker_is_retried_then_failed():
    _, studies = _setup()
    run = runs.start_run(db_conf, studies["foo-study"], USER)

    runs.claim_run(db_conf)
    _age(run["id"], "locked_at", runs.STALE_SECONDS + 5)
    runs.expire_runs(db_conf)
    row = _row(run["id"])
    assert row["status"] == "Requested"
    assert row["attempts"] == 1

    second = runs.claim_run(db_conf)
    assert second["attempts"] == 2
    # The first attempt can no longer write.
    assert not runs.finish_run(db_conf, run["id"], 1, [])

    _age(run["id"], "locked_at", runs.STALE_SECONDS + 5)
    runs.expire_runs(db_conf)
    row = _row(run["id"])
    assert row["status"] == "Failed"
    assert row["error"]["status"] == 500
    assert "stopped" in row["error"]["detail"]


def test_a_live_heartbeat_keeps_the_run():
    _, studies = _setup()
    run = runs.start_run(db_conf, studies["foo-study"], USER)
    claimed = runs.claim_run(db_conf)
    _age(run["id"], "locked_at", runs.STALE_SECONDS + 5)

    runs.heartbeat(db_conf, run["id"], claimed["attempts"])
    runs.expire_runs(db_conf)

    assert _row(run["id"])["status"] == "Processing"


def test_an_attempt_past_the_max_duration_fails():
    _, studies = _setup()
    run = runs.start_run(db_conf, studies["foo-study"], USER)
    runs.claim_run(db_conf)
    _age(run["id"], "claimed_at", runs.MAX_RUN_SECONDS + 5)

    runs.expire_runs(db_conf)

    row = _row(run["id"])
    assert row["status"] == "Failed"
    assert row["error"]["status"] == 504
    assert "did not finish within 10 minutes" in row["error"]["detail"]


def test_a_run_nobody_claims_fails_when_read():
    _, studies = _setup()
    run = runs.start_run(db_conf, studies["foo-study"], USER)
    _age(run["id"], "created_at", runs.QUEUE_TIMEOUT_SECONDS + 5)

    row = runs.get_run(db_conf, studies["foo-study"], run["id"])

    assert row["status"] == "Failed"
    assert row["error"]["status"] == 503
    assert "No optimize worker" in row["error"]["detail"]
    # ...and no longer blocks a new run.
    assert runs.start_run(db_conf, studies["foo-study"], USER)["id"] != run["id"]


def test_release_returns_the_run_without_counting_the_attempt():
    _, studies = _setup()
    run = runs.start_run(db_conf, studies["foo-study"], USER)
    claimed = runs.claim_run(db_conf)

    runs.release_run(db_conf, run["id"], claimed["attempts"])

    row = _row(run["id"])
    assert row["status"] == "Requested"
    assert row["attempts"] == 0
    assert row["locked_at"] is None


def test_latest_run_is_the_newest():
    _, studies = _setup()
    study = studies["foo-study"]
    assert runs.get_latest_run(db_conf, study) is None

    first = runs.start_run(db_conf, study, USER)
    claimed = runs.claim_run(db_conf)
    runs.fail_run(
        db_conf, first["id"], claimed["attempts"], {"status": 500, "detail": "x"}
    )
    second = runs.start_run(db_conf, study, USER)

    assert runs.get_latest_run(db_conf, study)["id"] == second["id"]


def test_runs_expire_with_a_row_ttl():
    (row,) = query(
        db_conf,
        "SELECT create_statement FROM [SHOW CREATE TABLE optimize_runs]",
    )
    assert "ttl_expire_after = '7 days'" in row[0]


# --------------------------------------------------------------------------
# The worker
# --------------------------------------------------------------------------


def _claimed():
    _, studies = _setup()
    runs.start_run(db_conf, studies["foo-study"], USER)
    return runs.claim_run(db_conf)


def test_worker_records_the_plan():
    run = _claimed()
    status = worker.run_attempt(
        db_conf, run, target=targets.succeeds, heartbeat_seconds=1
    )

    assert status == "Finished"
    assert _row(run["id"])["result"] == targets.PLAN


def test_worker_records_the_plans_error():
    run = _claimed()
    status = worker.run_attempt(db_conf, run, target=targets.fails, heartbeat_seconds=1)

    assert status == "Failed"
    assert _row(run["id"])["error"] == {
        "status": 429,
        "detail": "Facebook is rate limiting",
    }


def test_worker_fails_a_run_whose_process_dies():
    run = _claimed()
    status = worker.run_attempt(
        db_conf, run, target=targets.crashes, heartbeat_seconds=1
    )

    assert status == "Failed"
    assert "exit code 3" in _row(run["id"])["error"]["detail"]


def test_worker_kills_an_attempt_at_the_max_duration():
    run = _claimed()
    processes = []

    status = worker.run_attempt(
        db_conf,
        run,
        target=targets.hangs,
        max_seconds=3,
        heartbeat_seconds=1,
        on_start=processes.append,
    )

    assert status == "Failed"
    assert _row(run["id"])["error"]["status"] == 504
    assert not processes[0].is_alive()


def test_worker_does_not_overwrite_a_run_that_moved_on():
    run = _claimed()
    runs.release_run(db_conf, run["id"], run["attempts"])

    status = worker.run_attempt(
        db_conf, run, target=targets.succeeds, heartbeat_seconds=1
    )

    assert status == ""
    assert _row(run["id"])["status"] == "Requested"


def test_sigterm_releases_running_runs():
    run = _claimed()
    shutdown = worker.Shutdown()
    shutdown.claim(0, lambda: run)
    exits = []

    worker.handle_sigterm(db_conf, shutdown, exit=exits.append)

    assert exits == [0]
    assert _row(run["id"])["status"] == "Requested"
    assert shutdown.claim(1, lambda: pytest.fail("claimed after SIGTERM")) is None


def test_error_for_maps_a_rate_limit_to_429():
    from facebook_business.exceptions import FacebookRequestError

    e = FacebookRequestError(
        "msg",
        {},
        400,
        {},
        '{"error": {"code": 17, "message": "User request limit reached",'
        ' "error_user_msg": "Wait a bit"}}',
    )

    assert runs.error_for(e) == {
        "status": 429,
        "detail": "Facebook is rate limiting this ad account, so nothing was "
        "changed. Wait a bit (Graph error 17)",
    }


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------


@patch("adopt.server.auth.verify_token")
def test_routes_start_resume_and_read_a_run(verify_mock):
    verify_mock.return_value = {"sub": USER}
    org_id, studies = _setup(("foo-study", "other"))

    res = client.post(f"/{org_id}/optimize/foo-study/runs", headers=HEADERS)
    assert res.status_code == 202, res.text
    run = res.json()["data"]
    assert run["status"] == "Requested"
    assert run["instructions"] is None

    again = client.post(f"/{org_id}/optimize/foo-study/runs", headers=HEADERS)
    assert again.json()["data"]["id"] == run["id"]

    latest = client.get(f"/{org_id}/optimize/foo-study/runs/latest", headers=HEADERS)
    assert latest.json()["data"]["id"] == run["id"]

    claimed = runs.claim_run(db_conf)
    runs.finish_run(db_conf, run["id"], claimed["attempts"], targets.PLAN)

    done = client.get(f"/{org_id}/optimize/foo-study/runs/{run['id']}", headers=HEADERS)
    assert done.status_code == 200
    body = done.json()["data"]
    assert body["status"] == "Finished"
    assert body["instructions"] == targets.PLAN
    assert body["error"] is None

    # Another study's path does not reach this run.
    wrong = client.get(f"/{org_id}/optimize/other/runs/{run['id']}", headers=HEADERS)
    assert wrong.status_code == 404
    malformed = client.get(f"/{org_id}/optimize/foo-study/runs/nope", headers=HEADERS)
    assert malformed.status_code == 404
    none = client.get(f"/{org_id}/optimize/other/runs/latest", headers=HEADERS)
    assert none.json() == {"data": None}


@patch("adopt.server.auth.verify_token")
def test_routes_404_for_an_unknown_study(verify_mock):
    verify_mock.return_value = {"sub": USER}
    org_id, _ = _setup()

    res = client.post(f"/{org_id}/optimize/nope/runs", headers=HEADERS)

    assert res.status_code == 404


def test_starting_a_run_needs_only_optimize_read():
    org = str(uuid.uuid4())
    assert ak.required_scope("POST", f"/{org}/optimize/s/runs") == "optimize:read"
    assert ak.required_scope("GET", f"/{org}/optimize/s/runs/latest") == "optimize:read"
    assert (
        ak.required_scope("POST", f"/{org}/optimize/s/instruction") == "optimize:write"
    )
