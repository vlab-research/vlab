import os

import psycopg
import pytest

from adopt.db import _connect

# `_reset_db` truncates every table, so two pytest processes pointed at the same
# database will delete each other's fixtures mid-run. Overriding this lets
# concurrent test runs (parallel agents, or a local run alongside CI) each get
# their own migrated database in the same CockroachDB container. The default is
# what `make -C devops test-db` creates, so nothing changes without the env var.
cnf = os.getenv("VLAB_TEST_PG_URL", "postgresql://root@localhost:5433/test")


def _reset_db():
    with _connect(cnf) as conn:
        with conn.cursor() as cur:
            # Delete in order of dependencies (child tables first)
            # Tables must be deleted in reverse dependency order
            tables = [
                # ad_attributions has no FK to studies (it is append-only and
                # must outlive both the ad and, in principle, the study), so it
                # is not cascade-deleted with the rest and has to be listed.
                "ad_attributions",
                "adopt_reports",  # depends on studies
                "optimize_runs",  # depends on studies
                "study_run_events",  # depends on studies
                "inference_data",  # depends on studies
                "inference_data_events",  # depends on studies
                "recruitment_data_events",  # depends on studies
                "study_confs",  # depends on studies (has ON DELETE CASCADE but clean up anyway)
                "studies",  # depends on users
                "credentials",  # depends on users
                "credential_events",  # depends on nothing, tracks all of the above
                "api_keys",  # depends on users
                "orgs_lookup",  # depends on users and orgs
                "orgs",  # no dependencies
                "users",  # no dependencies
            ]
            for t in tables:
                cur.execute(f"delete from {t}")
            conn.commit()


def _create_user(conn, user_id, org_id):
    with conn.cursor() as cur:
        cur.execute(
            "insert into users (id, org_id) values (%s, %s)",
            (user_id, org_id),
        )
        conn.commit()
