-- Optimize runs: the queue behind POST /{org}/optimize/{slug}/runs, worked by
-- the optimize-worker deployment. Design: planning/optimize-runs.md.
CREATE TABLE optimize_runs (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  study_id     UUID NOT NULL REFERENCES studies(id) ON DELETE CASCADE,
  requested_by VARCHAR NOT NULL,
  status       STRING NOT NULL DEFAULT 'Requested',
  attempts     INT NOT NULL DEFAULT 0,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  claimed_at   TIMESTAMPTZ,   -- start of the current attempt
  locked_at    TIMESTAMPTZ,   -- the running worker's heartbeat
  finished_at  TIMESTAMPTZ,
  result       JSONB,         -- the planned instructions, when Finished
  error        JSONB,         -- {status, detail}, when Failed
  CONSTRAINT optimize_runs_status
    CHECK (status IN ('Requested', 'Processing', 'Finished', 'Failed'))
) WITH (ttl_expire_after = '7 days', ttl_job_cron = '@daily');

-- At most one queued or running run per study: starting another returns it.
CREATE UNIQUE INDEX optimize_runs_one_active_per_study
  ON optimize_runs (study_id) WHERE status IN ('Requested', 'Processing');

CREATE INDEX optimize_runs_by_study ON optimize_runs (study_id, created_at DESC);

CREATE INDEX optimize_runs_queue ON optimize_runs (status, created_at);
