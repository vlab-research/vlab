# Fixing the helm migration job

> **Status: DEPLOYED AND IN USE** (live `vlab.schema_migrations` =
> 20260904000001, dirty=f). Since CockroachDB went secure the hook connects as
> user `vlab` with the password from Secret `cockroach-users` (key `vlab`)
> instead of `root`; see "Secure-mode credentials" in `devops/README.md`. The
> historical notes below describe the original design and rollout.
>
> *Original status:* design locked, implementation not started. Surfaced while
> deploying `feat/study-run-events` (swoosh v0.1.8 + adopt v0.1.75). The
> deploy is blocked on applying `20260718000000_add_study_run_events` to prod,
> which exposed that the helm-managed migration job has been broken for months
> and prod migrations are applied by hand. This doc is the fix plan.
>
> **Decisions locked (2026-07-19):**
> - Architecture = **golang-migrate as a tagged image**
>   (`ghcr.io/vlab-research/vlab-migrations:<tag>`), run by a `pre-upgrade`
>   helm hook. **Not** a chart ConfigMap; SQL stays in `devops/migrations/`.
> - `connector_runs` drop is **approved and safe** — dead code since
>   2026-05-19, no snapshot needed.
> - First prod run uses **path A** — let the hook apply the two pending
>   migrations automatically (after a `kind` proof), no manual DB commands.
> - Prod state **verified live 2026-07-19**: `schema_migrations` =
>   `20260511000000 / f`, `connector_runs` present (1682 rows),
>   `study_run_events` absent. `gbv-cockroachdb-public:26257` (insecure) is
>   the reachable DB service.
>
> **Next action:** inspect release tooling (`scripts/release.sh`,
> `.github/workflows/release.yml`) to learn how a new service is wired, then
> implement in order: `devops/migrations/Dockerfile` → release wiring for
> `vlab-migrations` → `devops/helm/templates/migrations.yaml` (hook Job) →
> `migrations.*`/`db.*` in `devops/values/toixo-prod.yaml` → delete stale
> `inference/README.md` "Activity-Based Quiescence" section. See "Rollout
> plan" below.
>
> **Implementation status (2026-07-19): steps 1–4 DONE, prod deploy pending.**
> - `devops/migrations/Dockerfile`, release wiring (`scripts/release.sh` +
>   `.github/workflows/release.yml`), the hook `migrations.yaml`, and the
>   `migrations.*`/`db.*` values are committed on `main`
>   (`f55eb4f2` machinery, `0053e36a` chart+values+README).
> - `ghcr.io/vlab-research/vlab-migrations:v0.1.0` is **built and published**
>   (release run 29690679057; image pulled & digest confirmed
>   `sha256:046351a…`).
> - **`kind` proof PASSED** against a prod-identical DB (seeded to
>   `20260511000000`, `connector_runs` present, `study_run_events` absent):
>   the rendered hook Job applied `drop_connector_runs` then
>   `add_study_run_events`, landed at `20260718000000`, and re-ran as a
>   `no change` no-op. Ran on CockroachDB **v23.1.14** (see version gate below).
> - **Still pending (needs prod access — not done here): rollout steps 5–7**
>   (prod `helm upgrade` path A, verify, delete the orphaned
>   `apply-db-migration` Job + `sql-files` ConfigMap).
>
> **✅ PROD COCKROACHDB VERSION GATE — CLEARED (2026-07-19).** The
> `add_study_run_events` migration uses CockroachDB **row-level TTL**
> (`WITH (ttl_expire_after = '90 days', ttl_job_cron = '@daily')`), which
> requires **CockroachDB ≥ v22.2**. Live prod (`gbv-cockroachdb-0` in `vprod`,
> a 4-node StatefulSet) runs **`v24.1.28`, cluster version `24.1`** — verified
> via `kubectl exec -n vprod gbv-cockroachdb-0 -- ./cockroach sql --insecure
> -e "SELECT version();"`. Well above the floor; the TTL clause applies
> cleanly. (The commented-out `v21.2.6` in `toixo-prod.yaml` is stale and
> unrelated to the live cluster.) Re-check with the same command if the deploy
> slips by weeks.
>
> **Nit found in `scripts/release.sh`:** the final GHCR verification does a
> raw-`gh auth token` Bearer `curl` against the registry v2 manifest API,
> which returns **403** for a freshly-created private package unless the token
> carries `read:packages` (and even then GHCR wants the token-endpoint
> exchange that `docker login` performs). It gave a false 403 on this release
> even though the image was pushed fine (the `docker/build-push-action`
> `push: true` step is the real success signal, and `docker pull` confirmed
> it). Consider switching the check to `docker manifest inspect` / a
> `docker login`-based pull, or `gh api .../packages/.../versions` with a
> `read:packages` token, so `make release` stops exiting 73 spuriously.

## What's broken right now

`devops/helm/templates/migrations.yaml` defines two resources:

1. A `ConfigMap` `sql-files` bundling every `*.sql` under the chart (via
   `.Files.Glob "**.sql"`).
2. A `Job` `apply-db-migration` that runs
   `cockroach sql --certs-dir=/cockroach/cockroach-certs --host=cockroachdb-public --database=vlab --file=/sql/init.sql`,
   mounting TLS certs from secrets `cockroachdb-node` and `cockroachdb-root`.

It has five independent problems, any one of which stops it from working:

1. **Wrong host.** It talks to `cockroachdb-public`, but the actual service
   in `vprod` is `gbv-cockroachdb-public` (the CockroachDB cluster is owned
   by the legacy `gbv` release; the `vlab` release shares it). There is no
   `cockroachdb-public` service. DNS resolution never succeeds.
2. **Missing secrets.** It mounts `cockroachdb-node` / `cockroachdb-root`,
   which do not exist in `vprod`. The pod's projected volume can never be
   populated, so the pod sits in `ContainerCreating` forever. Confirmed:
   `kubectl get pod -n vprod` shows `apply-db-migration-tk9t9` stuck
   `ContainerCreating` for 5d10h.
3. **Wrong auth model.** The cluster runs `--insecure` (see the
   `gbv-cockroachdb-init` job, which uses `--insecure
   --host=gbv-cockroachdb-0.gbv-cockroachdb:26257`). The job's cert-based
   config is fiction.
4. **Wrong SQL.** It runs `init.sql`, the fresh-cluster bootstrap
   (`CREATE TABLE …`, not `CREATE TABLE IF NOT EXISTS`). Re-running `init.sql`
   against an existing DB errors on every duplicate table. The
   `devops/migrations/*.up.sql` files (golang-migrate format) are never
   touched by this job.
5. **Not a hook.** The Job has no `helm.sh/hook` annotation, so Helm treats
   it as an ordinary resource: it runs once on `helm install` (when freshly
   created) and on every `helm upgrade` it is patched in place. Because
   `spec.template` is immutable and the spec doesn't change, the patch is a
   no-op and the already-completed/stuck Job is **not** re-run. So even if
   1–4 were fixed, new migrations would not be applied on upgrade.

Net effect: the helm migration job has never applied a migration to prod.
The release is at revision 130; the job pod has been stuck for 5d. Prod is
migrated by hand.

## Prod migration reality (as of 2026-07-19)

Prod **does** use golang-migrate — there is a `schema_migrations` table in
the `vlab` database:

```
$ kubectl exec -n vprod gbv-cockroachdb-0 -- ./cockroach sql --insecure \
    --database=vlab -e "SELECT * FROM schema_migrations"
version	        dirty
20260511000000	f
```

So golang-migrate is the established system; the apply step is just manual
(likely `kubectl port-forward` + local `migrate` CLI, or a one-off pod).

**Two migrations are currently unapplied in prod:**

| Migration | Status | Notes |
|---|---|---|
| `20260515000000_drop_connector_runs` | unapplied | `DROP TABLE IF EXISTS connector_runs`. Table still exists in prod (~1682 rows) but **no code reads or writes it** — the feature was removed in 2026-05-19. Safe, intended drop; see the audit section. |
| `20260718000000_add_study_run_events` | unapplied | Needed for swoosh v0.1.8 + adopt v0.1.75. Purely additive. Blocks the current deploy. |

Both are safe to apply together — see the migration audit below.

## Migration audit: what `migrate up` will actually run

golang-migrate applies **all** pending migrations in version order when you
run `migrate up`, so before enabling it against prod we audited the full set
(verified 2026-07-19). Live prod confirmed the same day via
`kubectl exec -n vprod gbv-cockroachdb-0 -- ./cockroach sql --insecure
--database=vlab`: `schema_migrations` = `20260511000000 / f` (not dirty),
`connector_runs` present with **1682 rows**, `study_run_events` absent. So
the pending set below is exactly what will run — nothing else. Only two
migrations are pending:

| Version | Statement(s) | Destructive? |
|---|---|---|
| `20260515000000_drop_connector_runs` | `DROP TABLE IF EXISTS connector_runs` | Yes — **intended**, see below |
| `20260718000000_add_study_run_events` | `CREATE TABLE study_run_events` + `CREATE INDEX` | No — purely additive |

**Guarantee (whole repo, every migration file): the only `DROP TABLE`
anywhere in `devops/migrations/` is `connector_runs`. There are zero
`DELETE` and zero `TRUNCATE` statements in any migration.** The only other
destructive-*looking* keywords are both harmless:

- `ON DELETE CASCADE` — foreign-key constraint clauses inside `CREATE TABLE`
  (defines referential behavior; destroys nothing on apply).
- `DROP INDEX IF EXISTS …` — idempotency guards inside the *already-applied*
  `init`/`organisation` migrations (they drop indexes, not data, and are at
  versions ≤ `20260511000000` so they won't re-run).

`study_run_events` carries a CockroachDB row-level TTL
(`ttl_expire_after = '90 days'`), which auto-expires rows in *that new audit
table only* after 90 days. By design; touches no existing data.

Scope note: the `inittest/` and `initvlab/` subdirs hold a `dbsetup`
migration, but golang-migrate reads its `-path` flat (non-recursive), so
`migrate -path /migrations up` never applies those subdir files even though
the image copies the whole `devops/migrations/` tree. Confirmed.

### The connector_runs drop is safe and intended (not a landmine)

`connector_runs` was an append-only audit log powering an "activity-based
quiescence" gating feature. That feature misfired (blew the active set up to
116 studies on source-fly), and commit `999b09d1` (2026-05-19,
"fix(connector): replace reconciliation with simple grace window") reverted
to a simple grace-window rule and **removed all code that reads or writes the
table** — the drop migration is that commit's "…and the table itself" step.
It only lingers because prod migrations are applied by hand, the same lag
that left `add_study_run_events` unapplied. It was never "deliberately kept."

Verified 2026-07-19: **zero references to `connector_runs` in any code**
(grep across `inference/**/*.go` and the whole tree). The only mentions are
the migration files, two planning docs, and a stale "Activity-Based
Quiescence" section in `inference/README.md` (~lines 325–338) that still
documents the removed feature — that section should be deleted/rewritten
(rollout step 7).

Dropping the table simply completes the 2026-05-19 refactor. The ~1682 rows
are orphaned audit data no code consumes — confirmed disposable, no snapshot
needed. So `migrate up` **cleanly applies both pending migrations in order —
no `migrate force`, no manual skip, no reconciliation gate.**

## How the job should work

### Principles

- **golang-migrate, not `init.sql`.** The `devops/migrations/` directory is
  the source of truth for incremental schema changes; `init.sql` stays as
  the fresh-cluster bootstrap only (dev `kind` cluster, brand-new prod
  cluster). The comment already in `init.sql` ("Every future schema change
  to study_run_events touches both paths") is correct and stays.
- **Migrations are a tagged image, not chart-bundled SQL.** The SQL stays in
  `devops/migrations/` and is baked into a versioned artifact,
  `ghcr.io/vlab-research/vlab-migrations:<tag>`, shipped through the same
  `scripts/release.sh` discipline as every other service. The chart does
  **not** carry the schema — it references the image by tag from values. See
  "The migrations image" below for why this beats a ConfigMap.
- **pre-upgrade hook.** Migrations must run **before** the new pods start,
  so a new image that writes to a new table never beats the table's
  creation. Use `helm.sh/hook: pre-upgrade,pre-install` with
  `helm.sh/hook-delete-policy: before-hook-creation,hook-succeeded` so each
  upgrade gets a fresh job and successful jobs are cleaned up.
- **Values-driven connection.** No hardcoded host. The `vlab` release
  borrows the `gbv` release's CockroachDB cluster; that coupling should be
  explicit in values, not buried in a template.
- **Fail loud.** A failed migration must fail the `helm upgrade` (hook
  non-zero exit → helm aborts). This is the "fail fast" guard: a broken
  migration stops the deploy rather than letting new pods 500 against a
  missing table.

### The migrations image (why an image, not a ConfigMap)

The migrations ship as their own versioned, tagged artifact rather than being
globbed into a chart ConfigMap:

- **First-class version boundary.** `vlab-migrations:v0.1.0` *is* "the schema
  through migration 20260718000000" — immutable, promotable, rollback-
  addressable, testable as a unit (`docker run` it against a throwaway
  cockroach in CI). A ConfigMap glob makes the schema a side effect of
  whichever chart commit you happen to deploy, with no clean version handle.
- **Fits the existing release discipline.** The whole release process
  (`scripts/release.sh`, "image must exist in ghcr before the values bump")
  is built for ghcr-tagged images; the migrations image slots in as just
  another service.
- **Tag alignment is auditable.** The migrations tag bumps in the *same*
  `devops/values/*.yaml` commit as the swoosh/adopt tags, making "schema vN +
  app vN land together" a fact you can read in a diff.
- **No chart coupling, no glob gymnastics.** The Docker build context reads
  `devops/migrations/` where it already lives — no moving the dir under
  `helm/`, no `.Files.Glob`, no `devops/Makefile` path ripple, no ConfigMap
  1 MB ceiling.

Separation of concerns:

| Concern | Lives in |
|---|---|
| **What** the schema is (`vN`) | the tagged image, immutable |
| **Where** it applies (host/port/db/sslmode) | `devops/values/*.yaml`, as Job args |
| **When** it runs (pre-upgrade hook wiring) | the chart template, stable |

**`devops/migrations/Dockerfile`:**

```dockerfile
FROM migrate/migrate:v4.15.2
# `migrate` is already the entrypoint; we only add our SQL.
COPY . /migrations
```

Build/tag/push via the standard path (so the image provably exists before any
values bump):

```
make release SERVICE=vlab-migrations VERSION=v0.1.0
```

This requires adding `vlab-migrations` to the release tooling's service list
and CI (`release.yml`) so a `vlab-migrations-v0.1.0` tag builds
`ghcr.io/vlab-research/vlab-migrations:v0.1.0` from `devops/migrations/`. The
connection string is **not** baked into the image — the same image runs
against any environment; the DB coordinates come from values at runtime.

### Values additions (`devops/values/toixo-prod.yaml`)

```yaml
migrations:
  image: ghcr.io/vlab-research/vlab-migrations
  tag: v0.1.0                        # bump in lockstep with schema changes
db:
  host: gbv-cockroachdb-public       # the shared cluster's public service
  port: 26257
  name: vlab                         # database within the cluster
  sslmode: disable                   # cluster runs --insecure
  # For a future secure cluster, set sslmode: require and provide a
  # secretName whose keys are ca.crt, client.root.crt, client.root.key.
  # secretName: cockroachdb-root
```

Only `toixo-prod.yaml` matters today — `toixo-staging.yaml` and
`curiouslearning.yaml` are **not live** (confirmed 2026-07-19). Add the keys
to them as inert placeholders if they come up; the dev `kind` cluster uses
`init.sql` for bootstrap and can point the hook at its own cockroach.

### New `devops/helm/templates/migrations.yaml`

No ConfigMap — the SQL is in the image. Just the hook Job:

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: vlab-apply-migrations
  annotations:
    helm.sh/hook: pre-upgrade,pre-install
    helm.sh/hook-delete-policy: before-hook-creation,hook-succeeded
    helm.sh/hook-weight: "-10"   # run before any pre-upgrade pod churn
spec:
  backoffLimit: 0                # one shot; fail the upgrade if it fails
  template:
    spec:
      restartPolicy: Never
      containers:
        - name: migrate
          image: "{{ .Values.migrations.image }}:{{ .Values.migrations.tag }}"
          args:                  # `migrate` is the image entrypoint
            - -path
            - /migrations
            - -database
            - "cockroach://root@{{ .Values.db.host }}:{{ .Values.db.port }}/{{ .Values.db.name }}?sslmode={{ .Values.db.sslmode }}"
            - up
```

Notes:

- `image` is our tagged `vlab-migrations`; `migrate` is already the image's
  entrypoint, so the Job supplies only `args`. The SQL lives at `/migrations`
  inside the image.
- `backoffLimit: 0` + `restartPolicy: Never` = fail fast. A stuck migration
  aborts the upgrade rather than retrying silently.
- No TLS secret mounts by default. When `db.sslmode: require`, add a
  conditional `volume`/`volumeMount` for `db.secretName` and query params
  (`sslrootcert=…` etc.). Left out of v1 to match the `--insecure` cluster.
- `hook-weight: "-10"` runs this before any other pre-upgrade hooks (none
  today, cheap insurance).
- Because the image is pinned by tag, a `helm upgrade` that doesn't bump
  `migrations.tag` re-runs the *same* image — `migrate up` finds nothing
  pending and no-ops. Only a tag bump introduces new migrations.

## First-run strategy on the existing prod DB

Prod already has `schema_migrations` at `20260511000000`, so golang-migrate
is adopted and there is **no reconciliation gate** — the audit proved both
pending migrations are safe to apply together. Since staging isn't live,
confidence comes from the local `kind` cluster, not a staging dry-run:

1. **Prove the mechanism in `kind`.** `helm install`/`upgrade` the chart into
   the dev cluster and watch the pre-upgrade hook Job pull
   `vlab-migrations:<tag>` and run `migrate up` against a throwaway cockroach.
   This exercises the entire hook path with zero prod risk.
2. **Let the first prod deploy do the real work (path A).** Once the image is
   published and the mechanism is `kind`-proven, the first prod `helm upgrade`
   runs the hook, which applies the two pending migrations
   (`drop_connector_runs`, then `add_study_run_events`) and *then* rolls the
   new pods. This is the fully-automatic path — no manual DB commands — and
   its failure mode is safe: a misconfigured hook exits non-zero, helm aborts,
   no new pods roll, nothing is half-applied beyond golang-migrate's
   per-migration transactions.

Conservative fallback (path B): apply the two pending by hand first so the
hook's prod debut is a no-op. That is the manual step we're eliminating and
doesn't test the automation doing real work, so path A is preferred now that
the SQL is audited and the mechanism is `kind`-tested.

## Cleanup of the stuck job

The current broken `apply-db-migration` Job (pod stuck `ContainerCreating`)
and its `sql-files` ConfigMap are part of the live release. The new template
uses a different Job name (`vlab-apply-migrations`) and **no** ConfigMap, so
the old resources become orphans (Helm leaves orphaned resources in place):

- After the first successful hook run, delete them by hand, once:
  `kubectl delete job -n vprod apply-db-migration` and
  `kubectl delete configmap -n vprod sql-files`. Delete any lingering stuck
  pod too (`kubectl delete pod -n vprod apply-db-migration-<id>`).

## Relationship to `init.sql` (don't delete it)

`devops/helm/migrations/init.sql` is the **fresh-cluster** bootstrap: it
creates every table from scratch for a brand-new database (dev `kind`
cluster, or a wiped prod). golang-migrate is for **incremental** changes on
an existing DB. Both are needed:

- `init.sql` must continue to be updated for every schema change (the
  in-file NOTE already says this) so a fresh cluster matches a migrated
  one.
- The migration job applies `devops/migrations/*.up.sql` on top of an
  existing DB and never touches `init.sql`.

The current `init.sql` already includes `study_run_events` (committed in
this branch), so a fresh cluster would have it. The gap is only on the
existing prod cluster, which is what the migration job fixes.

## Rollout plan

1. **Re-verify prod state live** (done 2026-07-19: `20260511000000 / f`;
   re-check right before deploying):
   ```
   kubectl exec -n vprod gbv-cockroachdb-0 -- ./cockroach sql --insecure \
     --database=vlab -e "SELECT * FROM schema_migrations"
   ```
   Expect `20260511000000 / f`. If the version differs or `dirty = t`,
   re-audit before proceeding.
2. **Build the migrations image.** Add `devops/migrations/Dockerfile`, wire
   `vlab-migrations` into `scripts/release.sh` + `release.yml`, then
   `make release SERVICE=vlab-migrations VERSION=v0.1.0`. Confirm
   `ghcr.io/vlab-research/vlab-migrations:v0.1.0` exists before touching
   values.
3. **Land the chart change:** replace `migrations.yaml` with the hook Job and
   add `migrations.*` + `db.*` to `toixo-prod.yaml`. Render-check with
   `helm template`.
4. **Prove it in `kind`.** `helm upgrade` into the dev cluster; watch the hook
   pull the image and run `migrate up` against a throwaway cockroach.
5. **Deploy to prod (path A).** `helm upgrade vlab devops/helm -f
   devops/values/toixo-prod.yaml -n vprod`. The pre-upgrade hook applies
   `drop_connector_runs` + `add_study_run_events`, then rolls swoosh v0.1.8 /
   adopt v0.1.75 — which now have the table they expect. `make check-pulls`
   to confirm no `ImagePullBackOff`.
6. **Verify:** `schema_migrations` shows `20260718000000 / f`, `SHOW TABLES`
   has `study_run_events` and no `connector_runs`; the hook Job logs show two
   migrations applied.
7. **Delete the orphaned `apply-db-migration` Job + `sql-files` ConfigMap**
   from `vprod`.
8. **Delete/rewrite the stale `inference/README.md` "Activity-Based
   Quiescence" section** (~lines 325–338) — it documents the removed
   connector_runs feature and is now misleading.

From here, every future schema change is: add a `*.up.sql`/`*.down.sql` pair,
`make release SERVICE=vlab-migrations VERSION=vX.Y.Z`, bump `migrations.tag`
in values alongside the app tags, `helm upgrade`. No manual DB commands.

## Why this matters beyond the current deploy

The current deploy (study run events) is the trigger, but the underlying
problem is structural: every prior schema change was applied by hand, with
no enforcement that the values-bumped image and the DB schema landed
together. That's the same class of risk as the May 19 `ImagePullBackOff`
incident — a values bump ahead of its prerequisite. Fixing the job makes
"schema is at the version the image expects" a deploy-time guarantee
instead of a human remembering to run a manual step.

## TL;DR for the implementer

- The helm migration job is broken 5 ways; prod migrations are manual.
- **Migration audit is clean:** the only `DROP TABLE` in all of
  `devops/migrations/` is `connector_runs` (dead since 2026-05-19, no code
  references it — confirmed disposable). Zero `DELETE`/`TRUNCATE` anywhere.
  `add_study_run_events` is purely additive. `migrate up` applies both
  cleanly — no reconciliation gate, no `migrate force`.
- Fix = golang-migrate as a **versioned image**
  (`ghcr.io/vlab-research/vlab-migrations:<tag>`, built from
  `devops/migrations/` via `scripts/release.sh`) run by a `pre-upgrade` helm
  hook, values-driven host (`gbv-cockroachdb-public`), `--insecure`,
  `backoffLimit: 0` to fail fast. **No ConfigMap, no moving the migrations
  dir** — the SQL stays put and ships in the image.
- Schema (image) / deploy (chart) / target (values) stay separate; the chart
  references the image by tag from values.
- Prove the hook in `kind`, then let the first prod `helm upgrade` apply the
  two pending migrations automatically (path A); failure mode is a safe helm
  abort.
- Keep `init.sql` for fresh clusters; it already has `study_run_events`.
- Also delete the stale `inference/README.md` "Activity-Based Quiescence"
  section — it documents the removed connector_runs feature.
