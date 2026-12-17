# Optimize runs: a queue the dashboard polls

## Why

`GET /{org}/optimize/{slug}` computes a study's plan (the instructions the
researcher then applies one by one with `POST …/instruction`). It reads the
study's whole Meta state and rebuilds the respondents-over-time and
cost-over-time reports first, which takes minutes: about 90s for
`mentality-scale-up-messenger` on 2026-12-17. The dashboard aborted at 30s and
ingress-nginx would have cut it at 60s (`proxy-read-timeout` default), so the
plan never reached the browser.

Raising both timeouts to five minutes works, but it keeps an HTTP request (and
a researcher's tab) hanging on a long computation, which any proxy, reload or
flaky connection loses. So the dashboard now starts a run, gets an id back at
once, and polls.

## Modelled on fly's exports

Fly's exports already solve this shape (`fly/exporter/README.md`,
`fly/exporter/exporter/main.py`, `fly/documentation/exports-storage.md`):

- `POST /api/v1/exports` inserts an `export_status` row and returns its id.
- The exporter, a separate deployment, runs worker threads that poll
  `export_status`, claim a `Requested` row with a guarded `UPDATE`, process
  it, and write `Finished`/`Failed` with the result back to the row.
- A running job heartbeats `locked_at`; a stale lock means the worker died,
  and the row goes back to `Requested`. SIGTERM releases running jobs without
  counting the attempt.
- The dashboard polls the status.

Optimize runs copy that: same statuses, same claim, heartbeat, release and
stale-lock reset, same separate worker deployment. There is no Kafka (the
exporter README's `KAFKA_*` vars are stale) and no new infrastructure: the
queue is a CockroachDB table in the `vlab` database.

### Where this deliberately differs from exports

| | exports | optimize runs | why |
|---|---|---|---|
| Duplicates | any number per survey | **at most one active run per study**, enforced by a partial unique index; starting while one is active returns that one | two plans of the same study at once cost Meta calls and race each other's reports |
| Max duration | none: a heartbeating export may run forever | **10 min per attempt**; the worker kills the attempt's process and the run is `Failed` | a researcher is waiting; the Graph calls on this path have no socket timeout, so a hung read would otherwise hang forever |
| Where an attempt runs | worker thread | **a child process per attempt** (spawn), watched by a worker thread | a thread can't be killed, a process can; a crash or OOM fails the run, not the worker |
| Retries | failed jobs retried up to 3 times | **only lost workers are retried** (2 attempts in all); a plan that raises is `Failed` at once | a plan error is a config or Meta error and recurs; retrying a Meta rate limit makes it worse |
| Never picked up | stays `Requested` | **`Failed` after 15 min in the queue**, checked when the run is read, so it works with no worker alive | a missing worker deployment must show up as an error, not an endless spinner |
| Result | file in object storage, link in the row | instructions as JSONB in the row | a plan is a few KB |
| Cleanup | bucket lifecycle on files; rows stay | **row TTL, 7 days** (`ttl_expire_after`) | runs are only worth reading while their plan is fresh |

## Table

`optimize_runs` (migration `devops/migrations/20261217000000_add_optimize_runs`):

| column | |
|---|---|
| `id` UUID PK | the run id the API returns |
| `study_id` UUID → `studies` (cascade) | |
| `requested_by` VARCHAR | user id that started it (audit only; the plan runs with the study's own Facebook credential, as the cron does) |
| `status` | `Requested` → `Processing` → `Finished` \| `Failed` (CHECK) |
| `attempts` INT | incremented on each claim |
| `created_at`, `claimed_at`, `locked_at`, `finished_at` | `claimed_at` starts the current attempt; `locked_at` is the heartbeat |
| `result` JSONB | the instruction list, when `Finished` |
| `error` JSONB | `{status, detail}` when `Failed`; `status` is the HTTP status the old synchronous route would have answered (429 for a Meta rate limit, 500 otherwise, 504 for the time limits) |

Indexes: unique `(study_id) WHERE status IN ('Requested','Processing')` (the
dedupe), `(study_id, created_at DESC)` (latest run), `(status, created_at)`
(the queue).

## Endpoints (conf-dashboard / adopt)

All under the existing org membership check and the `optimize:read` scope.
Starting a run is pinned to `read` although it is a POST, the same way
`validate` is: it plans, it never changes Meta.

- `POST /{org}/optimize/{slug}/runs` → **202** `{data: run}`: a new
  `Requested` run, or the study's active run if there is one.
- `GET /{org}/optimize/{slug}/runs/latest` → `{data: run | null}`: what a
  reloaded page resumes from.
- `GET /{org}/optimize/{slug}/runs/{run_id}` → `{data: run}`, 404 if it isn't
  this study's.

`run` is `{id, status, attempts, created_at, claimed_at, finished_at,
age_seconds, instructions, error}`.

`GET /{org}/optimize/{slug}` (synchronous) stays for the SDK, CLI and MCP
`plan_study`, unchanged. It is still bound by the 60s ingress timeout; moving
those callers to runs is a follow-up.

## Worker

`python -m adopt.server.optimize_worker`, the `optimize-worker` deployment in
`devops/values/*.yaml` (the adopt image, no Service or Ingress). Like the
exporter it runs `WORKER_THREADS` threads (default 2) that each:

1. Reset lost and overdue runs (`expire_runs`): `Processing` with a lock older
   than `STALE_SECONDS` (90s) goes back to `Requested`, or to `Failed` after
   `MAX_ATTEMPTS` (2); `Processing` longer than `MAX_RUN_SECONDS` (600) is
   `Failed`; `Requested` older than `QUEUE_TIMEOUT_SECONDS` (900) is `Failed`.
2. Claim the oldest `Requested` run (SELECT, then `UPDATE … WHERE status =
   'Requested'`, so concurrent workers lose the race safely).
3. Start a child process that runs the existing plan code
   (`load_basics` + `update_ads_for_campaign`, under `fail_fast`), heartbeat
   `locked_at` every `HEARTBEAT_SECONDS` (20) while waiting, and kill the
   child at `MAX_RUN_SECONDS`.
4. Write `Finished` + result or `Failed` + error, guarded on `status =
   'Processing' AND attempts = <this attempt>`, so an attempt that was reset
   or failed meanwhile can't overwrite the row.

SIGTERM: stop claiming, kill children, put running runs back to `Requested`
without counting the attempt, exit. Liveness: the main thread touches
`/tmp/optimize-worker-alive` every 10s and the probe checks its age.

Why a separate deployment rather than a loop in conf-dashboard: conf-dashboard
runs 4 uvicorn workers (4 processes), restarts on every API deploy and is
sized for requests; a loop there would run four times per pod and die with
every rollout. A worker deployment restarts and scales on its own, and the
API pods stay request-only. This is also what exports do.

## Dashboard

`useOptimizeRun` (react-query):

- On mount, `GET …/runs/latest`. An active run is resumed; any other run
  created in the last 30 minutes is shown (its plan with the time it was
  planned, or its error); anything older is ignored, so nobody applies a
  stale plan.
- Optimize → `POST …/runs`, then poll `GET …/runs/{id}` with backoff by the
  run's age (2s under 20s, 3s under a minute, 5s under three, then 10s)
  until `Finished` or `Failed`.
- While active: "Queued…" or "Optimizing… Running for 1m 20s", the button
  disabled.
- `Finished`: the instructions, applied as before (`POST …/instruction`).
- `Failed`: the run's own error inline. If polling itself fails, the page
  says the run may still be going and enables Optimize again: starting a run
  while one is active returns that run, so it doubles as "check again".

## Deploy order

Backend before dashboard: the new dashboard needs the new routes, while the
old dashboard keeps working against the new backend (`GET /{org}/optimize/
{slug}` is unchanged). Netlify publishes main as soon as it is merged, so
either pause auto-publishing on Netlify for the merge, or accept that
Optimize answers 404 in production until step 4 finishes.

1. Merge to main.
2. Migration image: `make release SERVICE=vlab-migrations VERSION=v0.5.0`.
3. adopt image: `make release SERVICE=adopt VERSION=v0.1.104`.
4. In `devops/values/toixo-prod.yaml` set `versionAdopt: v0.1.104` and
   `migrations.tag: v0.5.0`, commit, then `cd devops && helm upgrade vlab
   helm -f values/toixo-prod.yaml -n vprod`. The pre-upgrade hook applies the
   migration before any pod rolls; then conf-dashboard rolls and the new
   `optimize-worker` deployment starts.
5. Check: `kubectl -n vprod get deploy vlab-optimize-worker`, its logs show
   "Starting 2 optimize worker thread(s)", and Optimize on a study goes
   Queued → Optimizing → plan.
6. Unpause Netlify (if paused) so the dashboard publishes.

Rollback: the dashboard is the only caller of the new routes, so reverting
the dashboard alone restores the old flow; the table can stay.
