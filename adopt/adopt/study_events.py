"""adopt's writer for study_run_events, the study-health event log.

The log's semantics are owned by planning/study-errors-surfacing.md and by
the derivation the reader already runs (`get_study_errors`,
adopt/adopt/server/db.py: latest event per (source, fingerprint), kept while
its severity is error/warning and it was re-emitted inside the reader's
recency window). A writer only appends immutable facts, so its whole job is
picking column values the derivation renders honestly:

  * one fingerprint per problem class, re-emitted by every run that still
    sees it -- the reader collapses a group to its latest event, and
    resolves it by the writer simply going quiet;
  * severity 'error' or 'warning' is what makes the reader treat the group
    as open at all, and picks the red/amber dot in the dashboard;
  * the audience cron runs every 4 hours (devops/values/*.yaml,
    adopt-audience) while the recency window is 90 minutes: an open error
    re-appears on every failing run rather than staying lit between runs.
    Closing the gap needs a per-source recency window (see the plan's
    "Open questions"), not anything a writer can do about its own rows.
"""

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import psycopg
from facebook_business.adobjects.customaudience import CustomAudience

from .db import execute
from .facebook.api import call
from .facebook.update import Instruction

# The Errors tab groups rows under `source` as a heading; `source` also
# keys the Phase 2 heartbeat sweep's expected-run pairs, so the audience
# cron claims its own name rather than reusing "optimizer" (the optimizer
# is a different job with a different expected cadence).
SOURCE_ADOPT_AUDIENCE = "adopt:audience"

NODE_CUSTOM_AUDIENCE = "custom_audience"
ACTION_ADD_USERS = "add_users"

FINGERPRINT_UPLOAD_ERROR = "adopt:audience:upload-failed"
FINGERPRINT_STALE_CONTENT = "adopt:audience:content-stale"

EVENT_UPLOAD_ERROR = "audience_upload_error"
EVENT_STALENESS_ERROR = "audience_staleness_error"

SEVERITY_ERROR = "error"

# Meta ingests upload sessions asynchronously, so a *healthy* add_users can
# leave `time_content_updated` unchanged for a while after the call returns.
# Stale therefore cannot mean "not updated by this run" -- it means "not
# updated in 24 hours", six periods of the 4-hour audience cron. A value
# that old has survived six runs that each tried to move it; that is the
# silent-failure signature (uploads return success but Meta never ingests
# them), not a healthy upload still in flight.
STALENESS_THRESHOLD = timedelta(hours=24)


def record_study_event(
    db_conf,
    study_id,
    event_type: str,
    fingerprint: str,
    severity: str,
    message: str,
    details: Optional[dict] = None,
    run_id: str = "",
):
    """Append one fact to study_run_events, on a best-effort basis.

    The log is display/audit only and must never gate or interrupt the
    run's primary work (the same contract swoosh's writer in
    inference/swoosh/events.go follows). A missing table is the *expected*
    state wherever the migration has not been applied yet, and gets the same
    quiet tolerance the reader (`get_study_errors`) already gives it.
    """
    q = """
        INSERT INTO study_run_events
            (study_id, source, run_id, event_type, fingerprint, severity,
             message, details)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """

    try:
        execute(
            db_conf,
            q,
            (
                study_id,
                SOURCE_ADOPT_AUDIENCE,
                run_id,
                event_type,
                fingerprint,
                severity,
                message,
                json.dumps(details) if details is not None else None,
            ),
        )
    except psycopg.errors.UndefinedTable:
        logging.warning(
            f"study_run_events missing; dropping event for study {study_id}: "
            f"{message}"
        )
    except Exception:
        logging.exception(
            f"Could not record study_run_events row for study {study_id}"
        )


def _names_by_id(state) -> Dict[str, str]:
    """The audience names this run's state already knows, by Meta id.

    The list is cached on the state from generating the instructions, so
    this costs no Graph call. A failure to build it must not lose the
    event -- the raw id still identifies the audience.
    """
    try:
        return {a["id"]: a["name"] for a in state.custom_audiences}
    except BaseException:
        logging.exception("Could not name custom audiences for an event row")
        return {}


def _instruction_label(names: Dict[str, str], i: Instruction) -> str:
    """An audience identity for a message. Deliberately built only from the
    identifying fields: the add_users params also carry the user payload,
    and that must never reach an event row."""
    if i.id:
        name = names.get(i.id)
        return f"{name} ({i.id})" if name else str(i.id)
    # A create instruction has no id yet; its params name the audience.
    return str(i.params.get(CustomAudience.Field.name, "unnamed audience"))


def _time_content_updated_epoch(state, aud_id: str) -> Optional[float]:
    """`time_content_updated` for one audience, as a Unix timestamp.

    The bulk audience fetch (`get_custom_audiences`, facebook/state.py) does
    not request this field, so it is read per audience with its own light
    GET, through `call` so the bounded-retry behavior and its error logs
    match the uploads themselves.

    None means "could not read" -- no claim either way. That is distinct
    from 0, which is Meta's own "this audience has never had content
    ingested" and, for an audience this run just uploaded to, is precisely
    the silent-failure signature.
    """
    try:
        aud = call(
            CustomAudience(aud_id, api=state.api).api_get,
            fields=[CustomAudience.Field.time_content_updated],
        )
        return float(
            aud.export_all_data().get(CustomAudience.Field.time_content_updated)
            or 0
        )
    except BaseException:
        logging.exception(
            f"Could not read time_content_updated for audience {aud_id}; "
            "skipping its staleness check"
        )
        return None


def _stale_audiences(
    state,
    aud_ids: Iterable[str],
    names: Dict[str, str],
    now: Optional[datetime] = None,
) -> List[Tuple[str, Optional[datetime]]]:
    """The uploaded-to audiences Meta shows as not having changed recently.

    Returns (label, last content update) pairs, where a None update means
    Meta reports the audience as never ingested.
    """
    now = now if now is not None else datetime.now(timezone.utc)
    stale: List[Tuple[str, Optional[datetime]]] = []

    for aud_id in sorted(set(aud_ids)):
        ts = _time_content_updated_epoch(state, aud_id)
        if ts is None:
            continue

        updated = datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None
        if updated is not None and now - updated < STALENESS_THRESHOLD:
            continue

        name = names.get(aud_id)
        label = f"{name} ({aud_id})" if name else str(aud_id)
        stale.append((label, updated))

    return stale


def record_audience_sync_outcome(
    study, state, db_conf, instructions: Sequence[Instruction],
    failed: Sequence[Instruction], now: Optional[datetime] = None,
):
    """Post-run bookkeeping for one study's audience sync.

    Two problem classes, two fingerprints -- the reader's latest-per-group
    derivation shows them as separate Errors-tab rows, each with its own
    message and each resolving on its own once its runs stop re-emitting it:

      * an upload that failed this run (the loud failure, already traced by
        run_instructions), and
      * `time_content_updated` still stale after a run whose uploads all
        returned success -- the silent one. Checked only on audiences
        nothing already failed on, so the second row answers "it said ok
        and still nothing changed" rather than repeating the first.
    """
    run_id = uuid.uuid4().hex
    names = _names_by_id(state)

    failures = [i for i in failed if i.node == NODE_CUSTOM_AUDIENCE]
    if failures:
        labels = sorted({_instruction_label(names, i) for i in failures})
        message = (
            f"Audience upload failed for {', '.join(labels)}. These audiences "
            "were not updated with this run's users."
        )
        logging.error(f"study {study.id}: {message}")
        record_study_event(
            db_conf,
            study.id,
            EVENT_UPLOAD_ERROR,
            FINGERPRINT_UPLOAD_ERROR,
            SEVERITY_ERROR,
            message,
            details={"count": len(failures), "audiences": labels},
            run_id=run_id,
        )

    known_failed = {i.id for i in failures}
    uploaded = {
        i.id
        for i in instructions
        if i.node == NODE_CUSTOM_AUDIENCE
        and i.action == ACTION_ADD_USERS
        and i.id
    } - known_failed

    stale = _stale_audiences(state, uploaded, names, now=now)
    if stale:
        described = "; ".join(
            f"{label}: "
            + ("never updated" if updated is None else f"last updated {updated.isoformat()}")
            for label, updated in stale
        )
        message = (
            "Facebook shows these audiences as stale, so uploads to them "
            f"appear to be failing silently: {described}"
        )
        logging.error(f"study {study.id}: {message}")
        record_study_event(
            db_conf,
            study.id,
            EVENT_STALENESS_ERROR,
            FINGERPRINT_STALE_CONTENT,
            SEVERITY_ERROR,
            message,
            details={
                "count": len(stale),
                "audiences": [
                    {
                        "audience": label,
                        "time_content_updated": (
                            updated.isoformat() if updated is not None else None
                        ),
                    }
                    for label, updated in stale
                ],
            },
            run_id=run_id,
        )
