"""Tests for adopt's writer into study_run_events (adopt/adopt/study_events.py).

The writer's contract is with the Phase 1 derivation in
adopt/adopt/server/db.py (`get_study_errors`): rows must carry a
(source, fingerprint) group per problem, an error/warning severity the
reader keeps, and a message plus details that surface the audience the
problem belongs to. The DB-backed test at the bottom runs a written row
through that derivation end-to-end -- rendering there is the whole point
of the row shape, so it is tested against the real reader rather than
re-deriving it here.
"""

import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import psycopg
from facebook_business.adobjects.customaudience import CustomAudience

from .facebook.update import Instruction
from .study_events import (
    EVENT_STALENESS_ERROR,
    EVENT_UPLOAD_ERROR,
    FINGERPRINT_STALE_CONTENT,
    FINGERPRINT_UPLOAD_ERROR,
    SEVERITY_ERROR,
    SOURCE_ADOPT_AUDIENCE,
    STALENESS_THRESHOLD,
    record_audience_sync_outcome,
    record_study_event,
)

NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
STUDY_ID = "11111111-1111-1111-1111-111111111111"


def _make_audience(name, id_):
    a = CustomAudience()
    a["name"] = name
    a["id"] = id_
    return a


def _state(audiences=()):
    state = Mock()
    state.custom_audiences = list(audiences)
    return state


def _study():
    study = Mock()
    study.id = STUDY_ID
    return study


def _add_users(aud_id, users=("16162345678901234",)):
    # The payload shape add_users_to_audience (marketing.py) builds; the
    # tests use it to pin that identifiers of real users never reach an
    # event row.
    data = [[u] for u in users]
    return Instruction(
        node="custom_audience",
        action="add_users",
        params={"payload": {"schema": ["PHONE"], "data": data}},
        id=aud_id,
    )


def _graph_response(seconds):
    """The thing `call(...)` hands back for one audience's api_get."""
    res = Mock()
    res.export_all_data.return_value = {"time_content_updated": seconds}
    return res


def _event_calls(recorder):
    # record_study_event is called positionally up to `message`, so the
    # row a run would write is laid out across args and kwargs.
    return [
        {
            "study_id": c.args[1],
            "event_type": c.args[2],
            "fingerprint": c.args[3],
            "severity": c.args[4],
            "message": c.args[5],
            "details": c.kwargs.get("details") or {},
        }
        for c in recorder.call_args_list
    ]


# ---------------------------------------------------------------------------
# record_study_event: the insert, and its tolerance for a schema not yet
# applied (the same tolerance the reader has).
# ---------------------------------------------------------------------------


def test_record_study_event_inserts_the_expected_row():
    with patch("adopt.study_events.execute") as ex:
        record_study_event(
            "db-conf",
            STUDY_ID,
            EVENT_UPLOAD_ERROR,
            FINGERPRINT_UPLOAD_ERROR,
            SEVERITY_ERROR,
            "boom",
            details={"count": 1},
            run_id="run-1",
        )

    c = ex.call_args
    q, vals = c.args[1], c.args[2]
    assert "INSERT INTO study_run_events" in q.replace("\n", " ")
    # study_id, source, run_id, event_type, fingerprint, severity, message, details
    assert vals[1] == SOURCE_ADOPT_AUDIENCE
    assert vals[2] == "run-1"
    assert vals[3:7] == (
        EVENT_UPLOAD_ERROR,
        FINGERPRINT_UPLOAD_ERROR,
        SEVERITY_ERROR,
        "boom",
    )
    assert json.loads(vals[7]) == {"count": 1}


def test_record_study_event_gives_the_run_id_a_default():
    with patch("adopt.study_events.execute") as ex:
        record_study_event(
            "db-conf", STUDY_ID, EVENT_UPLOAD_ERROR, FINGERPRINT_UPLOAD_ERROR,
            SEVERITY_ERROR, "boom",
        )

    assert ex.call_args.args[2][2] == ""


def test_record_study_event_tolerates_a_missing_table(caplog):
    """The migration may not be applied in an environment the cron still runs
    in; the reader treats the absence as "no errors", and so must the
    writer."""
    caplog.set_level(logging.WARNING)
    with patch(
        "adopt.study_events.execute",
        side_effect=psycopg.errors.UndefinedTable("no table"),
    ):
        record_study_event(
            "db-conf", STUDY_ID, EVENT_UPLOAD_ERROR, FINGERPRINT_UPLOAD_ERROR,
            SEVERITY_ERROR, "boom",
        )

    assert any("study_run_events missing" in r.getMessage() for r in caplog.records)


def test_record_study_event_tolerates_an_unexpected_db_failure(caplog):
    caplog.set_level(logging.ERROR)
    with patch(
        "adopt.study_events.execute",
        side_effect=RuntimeError("db on fire"),
    ):
        record_study_event(
            "db-conf", STUDY_ID, EVENT_UPLOAD_ERROR, FINGERPRINT_UPLOAD_ERROR,
            SEVERITY_ERROR, "boom",
        )

    assert any(
        "Could not record study_run_events" in r.getMessage()
        for r in caplog.records
        if r.levelname == "ERROR"
    )


# ---------------------------------------------------------------------------
# record_audience_sync_outcome: which problems get rows, and which don't.
# ---------------------------------------------------------------------------


def test_a_healthy_run_records_nothing():
    fresh = datetime.timestamp(NOW - timedelta(hours=2))
    instructions = [_add_users("aud-1")]

    with patch("adopt.study_events.call", return_value=_graph_response(fresh)):
        with patch("adopt.study_events.record_study_event") as rec:
            record_audience_sync_outcome(
                _study(), _state(), "db-conf", instructions, [], now=NOW
            )

    rec.assert_not_called()


def test_a_failed_upload_records_one_error_row():
    failing = _add_users("aud-1")
    instructions = [_add_users("aud-2"), failing]

    with patch("adopt.study_events.record_study_event") as rec:
        record_audience_sync_outcome(
            _study(),
            _state([_make_audience("Greeks", "aud-1")]),
            "db-conf",
            instructions,
            [failing],
            now=NOW,
        )

    [event] = _event_calls(rec)
    assert event["event_type"] == EVENT_UPLOAD_ERROR
    assert event["fingerprint"] == FINGERPRINT_UPLOAD_ERROR
    assert event["severity"] == SEVERITY_ERROR
    assert event["study_id"] == STUDY_ID
    assert "Greeks (aud-1)" in event["message"]
    assert "aud-2" not in event["message"]
    assert event["details"] == {"count": 1, "audiences": ["Greeks (aud-1)"]}


def test_upload_chunks_and_failures_collapse_to_one_row_per_audience():
    """A failing upload is one instruction per 1000-user chunk; the Errors
    tab collapses a (source, fingerprint) group to its latest row, so one
    row per audience -- not per chunk -- is what each run should write."""
    chunks = [_add_users("aud-1") for _ in range(3)]
    create = Instruction(
        node="custom_audience", action="create", params={"name": "Romans"},
    )

    with patch("adopt.study_events.record_study_event") as rec:
        record_audience_sync_outcome(
            _study(),
            _state([_make_audience("Greeks", "aud-1")]),
            "db-conf",
            chunks + [create],
            chunks + [create],
            now=NOW,
        )

    [event] = _event_calls(rec)
    assert event["details"]["count"] == 4  # the event says how many calls failed
    assert event["details"]["audiences"] == ["Greeks (aud-1)", "Romans"]


def test_no_user_identifier_ever_reaches_the_event_row():
    """The add_users params carry the payload of real user ids; the event row
    is visible to study owners in the dashboard and must identify the
    audience only."""
    failing = _add_users("aud-1", users=("2348012345678",))

    with patch("adopt.study_events.record_study_event") as rec:
        record_audience_sync_outcome(
            _study(), _state(), "db-conf", [failing], [failing], now=NOW
        )

    row = json.dumps(
        [c.args for c in rec.call_args_list] + [c.kwargs for c in rec.call_args_list]
    )
    assert "2348012345678" not in row
    assert "payload" not in row


def test_stale_content_after_successful_uploads_records_an_error_row(caplog):
    """The silent-failure signature: every upload returned success, yet Meta
    has not registered a content change in over 24 hours."""
    caplog.set_level(logging.ERROR)
    old = datetime.timestamp(NOW - STALENESS_THRESHOLD - timedelta(minutes=1))
    instructions = [_add_users("aud-1")]

    with patch("adopt.study_events.call", return_value=_graph_response(old)):
        with patch("adopt.study_events.record_study_event") as rec:
            record_audience_sync_outcome(
                _study(),
                _state([_make_audience("Greeks", "aud-1")]),
                "db-conf",
                instructions,
                [],
                now=NOW,
            )

    [event] = _event_calls(rec)
    assert event["event_type"] == EVENT_STALENESS_ERROR
    assert event["fingerprint"] == FINGERPRINT_STALE_CONTENT
    assert "Greeks (aud-1)" in event["message"]
    assert event["details"]["count"] == 1
    # Logged at ERROR: this class of failure is the one that runs for weeks
    # without any other trace.
    [log_line] = [
        r for r in caplog.records
        if r.levelname == "ERROR" and "Greeks" in r.getMessage()
    ]
    assert "failing silently" in log_line.getMessage()


def test_never_updated_content_is_stale():
    old = datetime.timestamp(NOW - STALENESS_THRESHOLD + timedelta(minutes=1))
    responses = {"aud-1": _graph_response(0), "aud-2": _graph_response(old)}

    def by_audience(fn, **kwargs):
        # fn is the bound api_get; its self is the CustomAudience queried
        return responses[fn.__self__["id"]]

    instructions = [_add_users("aud-1"), _add_users("aud-2")]

    with patch("adopt.study_events.call", side_effect=by_audience):
        with patch("adopt.study_events.record_study_event") as rec:
            record_audience_sync_outcome(
                _study(), _state(), "db-conf", instructions, [], now=NOW
            )

    [event] = _event_calls(rec)
    assert "never updated" in event["message"]
    # aud-2's upload happened just under 24h ago: a healthy run's async
    # processing, not a failure, so it must not be flagged.
    assert "aud-2" not in event["message"]


def test_a_failed_upload_is_not_re_reported_as_stale():
    """A failed upload already got its own row, and its content is certainly
    unchanged; re-reporting it as stale would be the same fact twice under
    two fingerprints -- and the staleness check's whole purpose is the
    uploads that *claimed* success."""
    failing = _add_users("aud-1")
    fresh = datetime.timestamp(NOW - timedelta(hours=1))
    instructions = [_add_users("aud-1"), _add_users("aud-2")]

    with patch("adopt.study_events.call", return_value=_graph_response(fresh)) as c:
        with patch("adopt.study_events.record_study_event") as rec:
            record_audience_sync_outcome(
                _study(), _state(), "db-conf", instructions, [failing], now=NOW
            )

    # aud-1 failed loudly, so only aud-2's content gets read back.
    queried = [c.args[0].__self__["id"] for c in c.call_args_list]
    assert queried == ["aud-2"]
    [event] = _event_calls(rec)
    assert event["event_type"] == EVENT_UPLOAD_ERROR


def test_an_audience_that_cannot_be_read_again_is_skipped_not_flagged():
    instructions = [_add_users("aud-1")]

    with patch("adopt.study_events.call", side_effect=RuntimeError("graph down")):
        with patch("adopt.study_events.record_study_event") as rec:
            record_audience_sync_outcome(
                _study(), _state(), "db-conf", instructions, [], now=NOW
            )

    rec.assert_not_called()


def test_create_only_runs_neither_report_nor_probe():
    """A first run for a new audience only creates it, and Meta ingests its
    users next run; there is nothing to verify yet."""
    create = Instruction(
        node="custom_audience", action="create", params={"name": "Greeks"},
    )

    with patch("adopt.study_events.call") as c:
        with patch("adopt.study_events.record_study_event") as rec:
            record_audience_sync_outcome(
                _study(), _state(), "db-conf", [create], [], now=NOW
            )

    rec.assert_not_called()
    c.assert_not_called()


def test_ad_instructions_belong_to_the_ads_cron_and_are_ignored():
    instructions = [Instruction(node="ad", action="update", params={}, id="ad-1")]

    with patch("adopt.study_events.call") as c:
        with patch("adopt.study_events.record_study_event") as rec:
            record_audience_sync_outcome(
                _study(), _state(), "db-conf", instructions, instructions, now=NOW
            )

    rec.assert_not_called()
    c.assert_not_called()


# ---------------------------------------------------------------------------
# End-to-end with the real derivation: what the dashboard's reader makes of
# a row this writer produced. DB-backed (adopt/test/dbfix.py); like the
# server's DB tests, these need a migrated CockroachDB (VLAB_TEST_PG_URL).
# ---------------------------------------------------------------------------

# get_study_errors reads PG_URL at module import, so it must be pinned to
# the test DB before the import -- the same ordering server/test_study_errors.py
# relies on.
os.environ["PG_URL"] = os.getenv(
    "VLAB_TEST_PG_URL", "postgresql://root@localhost:5433/test"
)

from test.dbfix import _reset_db  # noqa: E402
from test.dbfix import cnf as db_conf  # noqa: E402

from .db import execute, query  # noqa: E402
from .server.db import get_study_errors  # noqa: E402

USER_ID = "test|study-events"


def _create_study():
    execute(db_conf, "insert into users (id) values (%s)", (USER_ID,))
    org_id = uuid.uuid4()
    execute(db_conf, "insert into orgs (id, name) values (%s, %s)", (org_id, "t"))
    execute(
        db_conf,
        "insert into orgs_lookup (org_id, user_id) values (%s, %s)",
        (org_id, USER_ID),
    )
    res = query(
        db_conf,
        """
        insert into studies (user_id, org_id, name, slug)
        values (%s, %s, 'aud-sync', 'aud-sync')
        returning id
        """,
        (USER_ID, org_id),
        as_dict=True,
    )
    return list(res)[0]["id"]


def test_a_written_row_renders_in_the_study_errors_reader():
    _reset_db()
    study_id = _create_study()

    # study.id arrives from StudyConf as a str; exercise that shape.
    record_study_event(
        db_conf,
        str(study_id),
        EVENT_STALENESS_ERROR,
        FINGERPRINT_STALE_CONTENT,
        SEVERITY_ERROR,
        "Facebook shows these audiences as stale.",
        details={"count": 1, "audiences": [{"audience": "Greeks (1)"}]},
    )

    errors = get_study_errors(study_id)

    assert len(errors) == 1
    [e] = errors
    assert e["source"] == SOURCE_ADOPT_AUDIENCE
    assert e["fingerprint"] == FINGERPRINT_STALE_CONTENT
    assert e["severity"] == SEVERITY_ERROR
    assert e["message"] == "Facebook shows these audiences as stale."
    assert e["details"] == {"count": 1, "audiences": [{"audience": "Greeks (1)"}]}
    assert e["last_seen"] is not None
    assert e["first_seen"] is not None


def test_two_problem_classes_render_as_two_distinct_groups():
    _reset_db()
    study_id = _create_study()

    record_study_event(
        db_conf, study_id, EVENT_UPLOAD_ERROR, FINGERPRINT_UPLOAD_ERROR,
        SEVERITY_ERROR, "upload failed",
    )
    record_study_event(
        db_conf, study_id, EVENT_STALENESS_ERROR, FINGERPRINT_STALE_CONTENT,
        SEVERITY_ERROR, "content stale",
    )

    errors = get_study_errors(study_id)

    assert {e["fingerprint"] for e in errors} == {
        FINGERPRINT_UPLOAD_ERROR,
        FINGERPRINT_STALE_CONTENT,
    }


def test_no_events_for_a_study_render_as_no_errors():
    _reset_db()
    study_id = _create_study()

    assert get_study_errors(study_id) == []
