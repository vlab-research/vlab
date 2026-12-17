"""Child-process targets for test_optimize_worker.py.

A module of its own because the worker spawns children, which import a
target's module by name: this one imports nothing, so a child starts fast and
without the app's environment.
"""

import os
import time

PLAN = [
    {"node": "adset", "action": "update", "params": {"daily_budget": 100}, "id": "1"}
]


def succeeds(study_id, conn):
    conn.send(("ok", PLAN))
    conn.close()


def fails(study_id, conn):
    conn.send(("error", {"status": 429, "detail": "Facebook is rate limiting"}))
    conn.close()


def crashes(study_id, conn):
    os._exit(3)


def hangs(study_id, conn):
    time.sleep(600)
