# Credentials & API keys: end state and migration plan

Status: **Phases 0 and 1 IMPLEMENTED** (branch `fix/migration-hook-secure-crdb`,
2026-12-06). Phase 0 shipped the redacted `GET /accounts`, api_key/api_token
write rejection, replace-style edit, one error shape
(`{error:{message,code}}` with a clean 409 on FK-referenced deletes), client
hygiene (reveal-once modal, no secret prefill, lockfile mock without secrets),
doc corrections, and the facebook seed shape. Phase 1 shipped api_keys v2 —
the `api_keys` + `credential_events` tables (migration
`20261206000001_api_keys`), the opaque `vlab_` token with SHA-256 storage and
constant-time compare, the five `/users/api-keys` routes, `last_used_at`,
the audit trail, the Access page in the dashboard, the MCP/SDK/CLI retarget,
and the clean break (HS256 path, `API_KEY_SECRET`, legacy tombstones and the
v1 routes are gone; every pre-cutover key 401s and must be re-minted).
Phases 2-4 remain **PLAN — nothing implemented**. Modeled on fly's plan of
the same name (`fly:planning/credentials-and-api-keys.md`, branch
`feature/credentials-phase0`, 2026-12-06, plus its decided UI
`fly:planning/api-key-ui-designs.md` Option C), but rewritten against
vlab's own audit — the two systems agree on the destination and differ in
almost every detail of the road there. §2 is those differences; skip it
only if you have already internalized the fly plan. Predecessors inside
this repo: `planning/api-key-hardening.md` (the 2026-09-04 hardening,
shipped) and `planning/agent-study-authoring.md` §8 (its parent plan).

Audited against this working tree (branch `fix/migration-hook-secure-crdb`,
2026-12-06). Covers the dashboard's "Connected Accounts" surface, the Go
`api/` server's accounts routes, every route that reads or writes
`credentials`, and the API-key auth path in `adopt/`. Infrastructure
secrets (`.env` → k8s Secrets) are out of scope, as in fly.

## TL;DR

The current system conflates two different things in one table: credentials
that grant access **into** vlab (API keys) and credentials that grant
access **out of** vlab (Typeform/Alchemer/Qualtrics/fly tokens, the
Facebook ad token). They have different lifecycles, different readers, and
different security properties.

The end state is **two tables**:

- **`api_keys`** (new) — access into vlab. Opaque `vlab_…` tokens, stored
  as SHA-256, scopes and expiry required at mint, last-used, rotate, soft
  revoke. Managed entirely by the adopt conf server, which is already the
  only place a researcher key is verified.
- **`credentials`** (existing, shape and semantics untouched) — access out
  of vlab. Managed by the Go `api/` server, behind one redaction rule:
  **the name is public; `details` never crosses the management API at
  all.** vlab has no loose `secrets` entity, so this rule needs no
  registry tiers — it is absolute (§1.2).

The usage plane — the inference connectors, the Meta proxy, the legacy ad
queries, the ops scripts — is **untouched**: same table, same rows, same
reads. All of the work is the management plane (two backend services plus
one "Access" page in the dashboard client).

Migration: **Phase 0** hotfixes today's leaks (no migration, no break).
**Phase 1** ships `api_keys` v2 and deletes every researcher-key row and
route outright — a clean break; every HS256 key in existence stops
verifying at deploy, and because `API_KEY_SECRET` has exactly one consumer
(`adopt/adopt/server/auth.py`), the secret itself dies with the phase.
**Phase 2** ships the credentials management plane (stable ids, timestamps,
secret hints, replace-secret, disconnect).
**Phase 3** is cleanup. **Phase 4** holds the deliberate maybes.

---

## 1. The end state

### 1.1 Two tables, two services

| | `api_keys` (new) | `credentials` (existing) |
|---|---|---|
| Grants access | **into** vlab — the bearer token is the credential | **out of** vlab — to Typeform, Alchemer, Qualtrics, fly, Meta |
| Who consumes it | adopt's auth (`auth.py` / `api_keys.py`), every request | inference connectors, adopt's Meta proxy + legacy ad queries, ops scripts — reading the table directly by `(user_id, entity, key)` |
| Stored form | `SHA-256(secret)` only; the token exists once, at mint | plaintext `details`, as today |
| Managed by | **adopt conf server** (`/users/api-keys`) | **Go `api/` server** (`/accounts`) |
| Shape change in this plan | created | none to its shape or semantics |

The split of management between two services is not new and is kept: the
Go api already owns accounts and never verifies researcher keys (it is
Auth0-only, `api/internal/server/middleware/auth/auth.go`), while adopt
already owns minting and verification. The dashboard's Access page simply
talks to both, as Connected Accounts does today
(`dashboard/src/helpers/api.ts` — `/accounts` to the Go api,
`/users/api-key` to `REACT_APP_CONF_SERVER_URL`).

### 1.2 The credentials table: one absolute redaction rule

vlab has no loose user-defined entity the way fly's `secrets` is loose.
Every entity is known code (§2 of the audit below lists them), and none of
them has a detail field the UI genuinely needs to display — fly needed
public fields (waba ids, display numbers) because its rows *are* messaging
accounts; vlab's rows are API tokens, whose only displayable fact is the
last four characters. So the rule is simpler than fly's registry:

> **The name (`key`) is public. `details` never appears in any management
> API response, for any entity, known or unknown. Display uses
> `secret_hint` (last 4, Phase 2) — never the secret.**

Writes stay typed: `POST /accounts/:type` validates the payload against a
per-entity field list in Go (the existing `types.*ConnectedAccount`
structs already are that list). An entity type that appears tomorrow is
invisible to the API surface until someone adds a struct — fail closed
without freezing flexibility.

### 1.3 Two planes: usage vs. management

| Plane | Who | Changes in this plan |
|---|---|---|
| **Usage** — how credentials get spent | `inference/connector` (typeform, fly, alchemer, qualtrics, tarot, literacy_data_api collectors), adopt `db.py` Meta proxy + `campaign_queries.get_user_info` (facebook, facebook_ad_user), `adopt/scripts/*` probes (facebook_ad_user, whatsapp_business) | **None.** Same table, same rows, same reads. No deploy sequencing across services. |
| **Management** — created, seen, changed, removed | Go `api/` accounts routes + adopt key routes + dashboard UI | **All of it.** Typed writes, no-details reads, timestamps, hints, replace-secret, delete, audit events. |

One consequence of the usage plane's shape: the inference connector INNER
JOINs `credentials` (`inference/connector/connector.go:34-69`), so a
deleted row doesn't error — the study's data collection silently stops.
That hazard is documented at the disconnect route (§4 Phase 2) rather
than guarded, per the 2026-12-06 simplicity decision; the one thing the
DB forces is a clean error for legacy-FK deletes, which fly never had.

### 1.4 API keys v2

- **Format**: `vlab_<8-char public id>_<32 bytes random, base62>`. The
  prefix makes leaked keys greppable (and registrable with GitHub secret
  scanning later); the public id is the handle the UI shows
  (`vlab_k7Q2mX9a…`) and that rotate/revoke address. It is not secret.
- **Storage**: `SHA-256(secret)` — sufficient for 256-bit random input. No
  slow hash needed. Lookup by public id, compare in constant time.
- **No PII in the token, not signed with anything.** Today's HS256 JWT
  carries `sub` (the Auth0 id) and the key name; v2 carries neither. The
  shared `API_KEY_SECRET` disappears entirely — verified to have exactly
  one reader (`auth.py`), unlike fly where internal services kept the
  HS256 path alive (fly needed a Phase 3 for that; vlab gets it for free
  in Phase 1).
- **Scopes required at mint.** Keep today's vocabulary unchanged —
  `studies`, `responses`, `stats`, `optimize`, `meta`, `auth` with
  `read`/`write`/`*` (`api_keys.py` RESOURCES). "Full access" is an
  explicit `*`, badged in the UI, not the absence of a claim. This drops
  today's "absent scopes ⇒ unrestricted" compatibility rule, which only
  existed to keep pre-hardening keys working.
- **Expiry: 365 days, the only lifetime** (matching fly's decision). No
  menu, no "never" — a key that shouldn't live a year gets rotated or
  revoked, not given a shorter leash. Today's `API_TOKEN_TTL_DAYS` /
  `MAX_API_TOKEN_TTL_DAYS` pair (`auth.py:49-50`) collapses to one
  constant, and `expires_in_days` disappears from the mint request.
- **Rotate**: a new secret on the same row — name, scopes, `public_id`
  unchanged. No grace period; anyone needing overlap mints a second key
  and revokes the first once its users have moved.
- **Scopes narrow in place, never widen** (PATCH rejects any scope the row
  does not already hold, and rejects removal of `*` unless every remaining
  scope is granted by it — simplest rule: PATCH may only drop scopes or
  rename). No generic writer can touch key rows, so the escalation class
  fly's C1 described is closed by construction here.
- **Soft revoke** (`revoked_at`) keeps history and frees the name for
  reuse (`UNIQUE (user_id, name) WHERE revoked_at IS NULL`).
- **`last_used_at`** written at most once per hour per key, fire-and-forget,
  on the verifier's cache miss.
- **MCP keeps `list_api_keys` and `revoke_api_key`, retargeted at the new
  table; mint and rotate are human-only.** This is a deliberate divergence
  from fly's "human-only key management" — vlab's MCP surface exists
  precisely for agent-driven study authoring, and list/revoke cannot widen
  a key's power. No `auth:write`-bearing mint tool, ever.

### 1.5 The Access page

One page, two cards, same visual language (fly's Option C), replacing
"Connected Accounts". Route stays `/accounts` (renaming the route breaks
nothing but buys nothing); the nav item is renamed
**Connected Accounts → Access** (`dashboard/src/components/Header.tsx`).

**API keys** — a table, fed by adopt's `GET /users/api-keys`:

| Name | Key | Scopes | Created | Last used | Expires | |
|---|---|---|---|---|---|---|
| hpv-agent | `vlab_k7Q2mX9a…` | studies:write | 2026-11-02 | 3 h ago | in 61 d | Rotate · Revoke |

- Sorted with problems first: full-access, expiring < 14 d, unused > 30 d,
  revoked-hidden-by-default (text toggle to reveal, dimmed, no actions).
- **Create** modal: name, scope presets ("Agent — manage recruitment"
  (studies:write, stats:read, responses:read, meta:read, optimize:write — the
  2026-12-07 revision: the optimizer runs on a schedule anyway, so a
  study-write key already decides spend, and pretending otherwise was
  misleading), "Read-only" (studies:read, stats:read), "Custom…", "Full
  access — not recommended"). Expiry is not chosen —
  the modal states the fixed life ("works for 365 days") and links
  rotate/revoke as the way to shorten it.
- **Reveal** modal: monospace key, Copy button, "This is the only time
  you'll see it". The dashboard **never** writes the token anywhere — this
  is the fix for the `api_key` entity row it creates today.
- Revoke confirms and says "stops working within 30 seconds" (the TTL
  cache bound, which carries over unchanged).

**Connected services** — one row per credential, fed by the Go
`GET /accounts`: type, label (`key`), connected date, and (Phase 2)
`••••a1b2` hint, last updated, actions **Replace secret · Edit ·
Disconnect**. Phase 1 fidelity: type, label, connected date only, with the
existing connect flows linked — exactly fly's Option C staging.

### 1.6 Invariants (each testable)

1. Secret material crosses the management API **exactly once**, on the
   write that stores it. `GET /accounts` and `GET /users/api-keys` return
   no secret material of any kind, for any entity.
2. All reads are allowlists by construction (no `details` in responses);
   unknown entity types are invisible, not exposed.
3. Power is explicit — absent never means full; full is badged.
4. Every management mutation emits an **audit event** (actor: `dashboard`
   | `api:<public_id>` | `oauth:facebook`).
5. Revocation has a stated bound ("dead within 30 s on every replica,
   immediately on the serving one") and the UI says it.
6. Tokens carry no PII; leaked keys are greppable by the `vlab_` prefix.
7. Errors are one shape; nothing echoes the request body or a driver
   error. Disconnect is one call with a standard confirm dialog; a
   legacy-FK conflict is a clean 409 naming the studies, never a raw
   SQLSTATE error. (The silent-dropout hazard of §4 Phase 2 is accepted,
   not guarded.)

---

## 2. How vlab differs from fly, and what each difference buys

| # | fly | vlab | Consequence for this plan |
|---|---|---|---|
| 1 | One Node dashboard-server owns credentials routes and key auth | Two services: Go `api/` (accounts, Auth0-only) and adopt conf server (keys, studies, MCP) | Keys work lives wholly in adopt; accounts work wholly in the Go api; the Access page spans both. No verifier change in Go — it never saw a researcher key. |
| 2 | Phase 0 had to build redaction, scopes, revocation from nothing | The 2026-09-04 hardening already shipped scopes, expiry, positive-validity rows, list + revoke routes, scope-enforcement middleware, an MCP pair | Phase 0 here is only about the *accounts* plane's leaks. Phase 1 is a model swap (JWT+row → opaque+hash), not a from-scratch build; the TTL cache, scope algebra, and middleware carry over verbatim. |
| 3 | Legacy keys had rows; clean break = `DELETE … WHERE entity='api_token'` | v2 keys have rows (jti-keyed); **legacy keys have no rows at all** — nothing was ever persisted, they die the moment the verifier drops the legacy path | The break is cleaner than fly's: one migration deletes rows, one deploy deletes the legacy acceptance branch, and the whole tombstone apparatus (`api_token_revoked`, name-matching, its cache keys) dies with it. |
| 4 | The HS256 secret is shared with replybot/hermes — splitting it is Phase 3 | `API_KEY_SECRET` is read in exactly one place (`auth.py`) | vlab deletes the secret outright in Phase 1. No Phase 3 coordination problem exists here. |
| 5 | `users.id` is a UUID | `users.id` is the Auth0 VARCHAR id | `api_keys.user_id` is VARCHAR; `id` is UUID `gen_random_uuid()`. Don't copy fly's FK types blindly. |
| 6 | A deliberately loose `secrets` entity must stay loose; reads need a two-tier registry | No loose entity exists; every entity is a known struct in Go | One absolute rule — `details` never returned — instead of fly's public/secret field tiers. Simpler, and strictly safer. |
| 7 | Studies reference credentials only through app-level checks | `studies` has a real FK `credentials_key_exists (user_id, credentials_entity, credentials_key) REFERENCES credentials`, and the inference connector INNER JOINs credentials so a missing row silently stops data collection | The DB already rejects the legacy-FK deletes, so disconnect stays a single call and the only addition is translating that rejection into a clean 409 naming the studies. The silent-dropout hazard is documented (§4 Phase 2), not guarded — simplicity over ceremony, per the 2026-12-06 decision. |
| 8 | Key management decided human-only (no MCP tools) | `list_api_keys` / `revoke_api_key` MCP tools already ship, scoped `auth:read`/`auth:write` | Keep them (they cannot mint), retarget at `api_keys`; document the divergence. Never add mint/rotate tools. |
| 9 | The Facebook user token passed through the browser (fly M5) | The OAuth code is exchanged server-side in the Go api (`handler/facebook/token.go`) | Already right; nothing to do. |
| 10 | Redaction was a two-entity denylist | There is **no redaction at all** — `GET /accounts` returns every secret, every time | Phase 0 item 1 is not a flip but a build — and it is the single most urgent line in this plan. |

One naming trap worth stating: the **`fly` entity in vlab's `credentials`
is an *outbound* connection** — a fly API key that vlab's inference
collectors use to read survey responses from fly. It stays in
`credentials`. The direction that matters is into-vs-out-of-*vlab*, not
the product name.

---

## 3. Where we are (verified against this tree)

Everything lives in `credentials(user_id VARCHAR, entity, key, created
TIMESTAMPTZ, details JSONB)`, `UNIQUE(user_id, entity, key)`
(`devops/migrations/20230322111807_init.up.sql:60-73`).

| Entity | Holds | Who reads it (usage) | Returned to browser by `GET /accounts`? | In UI |
|---|---|---|---|---|
| `api_token` | name, jti, scopes, issued/expiry (token itself not stored) | adopt auth (`api_keys.py`) | — (Go api doesn't list it; adopt's `GET /users/api-keys` returns metadata only) | name only, via adopt |
| `api_token_revoked` | `{}` tombstones for legacy keys | adopt auth | no | no |
| `api_key` | **the minted JWT itself, plaintext** (`{token, id}`) | nobody — display only | **yes, whole token** | name + token |
| `typeform` | `key` | typeform collector (fetches but never reads it — TODO at `sources/typeform/main.go:187`) | **plaintext, prefilled into the edit form** | name |
| `fly` | `api_key` | fly collector | **plaintext, prefilled** | name |
| `alchemer` | `api_token`, `api_token_secret` | alchemer collector | **plaintext, prefilled** | name |
| `qualtrics` | `api_key` | qualtrics collector | **plaintext, prefilled** | name |
| `facebook` | `access_token`, `expires_in`, `token_type` | Meta proxy, legacy ad queries | **plaintext** | name ("Facebook") |
| `facebook_ad_user` | ad-user token | Meta proxy, legacy `get_user_info`, ctwa probe | — (not created by the Go api; pre-existing rows) | no |
| `tarot`, `literacy_data_api` | none used | connectors (join-satisfying rows) | **plaintext** (if present) | name |
| `whatsapp_business` | number/waba/token | ops scripts only | — | no |

Management today: Go `POST /accounts` (delete-then-insert, so "update"
resets `created`), `GET /accounts` (paginated, full `details`),
`DELETE /accounts`; `POST /facebook/token` (server-side OAuth exchange,
writes entity `facebook` key `Facebook`). adopt: `POST /users/api-key`,
`GET /users/api-keys`, `DELETE /users/api-keys/{jti}`,
`POST /users/api-keys/legacy-revocations`. The dashboard mints via adopt
then **stores the returned JWT as an `api_key` account row**
(`AccountsPage.tsx:80-84` → `POST /accounts`).

### Findings

Severity is for this system as deployed.

- **V1 (critical) — every secret to the browser.** `GET /accounts`
  returns `details` whole (`storage/account.go:114-152`): Typeform,
  fly, Alchemer and Qualtrics keys, the Facebook access token — and the
  **API key JWT itself**. `CredentialsList.tsx` then prefills them into
  editable inputs (`initialState = account.connectedAccount?.credentials`).
  Gated by an Auth0 session, but that is the only gate.
- **V2 (critical) — the minted API key is persisted in plaintext.** The
  dashboard's create flow writes the token into `credentials` as entity
  `api_key` (`types/account.go:16`, `AccountsPage.tsx:80-84`), so a second,
  unencrypted, never-expiring copy of every key exists forever, echoed on
  every list (see V1) and untouched by revoke (revoking in adopt deletes
  the `api_token` row; the `api_key` row still shows a dead key as a
  connected account).
- **H1 — keys are unhashed JWTs on a shared secret.** No public id, no
  rotate, no `last_used_at`, no soft revoke; the token carries `sub` and
  the key name; not greppable. (Scopes, expiry, revocation and
  positive validity *are* already handled — the 2026-09-04 hardening.)
- **H2 — the Go api accepts `api_key` writes from any session**, so the
  V2 row can also be created directly, and `POST /accounts` accepts
  `api_token`-shaped rows for entities nobody should be writing through
  this route.
- **H3 — legacy keys are accepted with no row and no expiry**, killable
  only by an imprecise name tombstone (`api_keys.py` documents the
  two-keys-one-name imprecision itself).
- **M1 — `created` resets on every update** (delete-then-insert in
  `create.go:40-52`); no `updated_at`; no `last_used_at` for keys.
- **M2 — deletes have no dependency checks.** The studies FK makes some
  deletes fail with a raw SQLSTATE error surfaced to the browser; worse,
  deleting a row an inference collector or a stored conf depends on
  *succeeds* and silently stops data collection (connector INNER JOIN,
  `connector.go:85-86`).
- **M3 — error responses leak.** `handleCreateError` and `parsePayload`
  echo raw driver/validator errors; the duplicate-account error confirms
  which name exists; no single error shape.
- **M4 — edit forms prefill stored secrets** (see V1) — there is no
  replace-style "leave blank to keep" flow.
- **L1** — dead code: `insert_credential` (`adopt/adopt/server/db.py:70`)
  imported, never called; the typeform collector fetches credentials it
  then ignores; the seed's `facebook` row uses `{"token"}` where every
  reader expects `details->>'access_token'` (the proxy excludes it —
  `db.py:111-113`).
- **Already right (no action):** Facebook OAuth exchange is server-side;
  adopt's key routes return metadata only; scope enforcement is a
  fail-closed middleware; the jti lookup is an index-only seek.

---

## 4. The migration

Each phase ships on its own and leaves the system working. Migration
files below use `NN` placeholders; the next free slot in
`devops/migrations/` is after `20260904000001`, and new files follow the
timestamped `NN_name.up.sql` / `.down.sql` pairs golang-migrate already
consumes. Mind the repo lesson from the jti index: **a computed column
and an index on it cannot ship in one file** (CockroachDB refuses to
index a non-public column inside the adding transaction) — nothing in
this plan needs a computed column, keep it that way.

### Phase 0 — hotfixes on today's surface — no migration

Go `api/` + dashboard client only. No schema change, no cross-service
deploy sequencing, no key breakage. Closes V1, V2, M3, M4, L1 (the UI
half).

1. **`GET /accounts` stops returning `details`** (V1). The response
   carries `name`, `authType`, `createdAt` — nothing else — and omits
   `api_token`, `api_token_revoked` and `api_key` rows entirely (the
   key list already lives in adopt, metadata-only). Test: the response
   body contains no `credentials` object for any entity.
2. **`POST /accounts` rejects `api_key`, `api_token`,
   `api_token_revoked`** as authTypes (V2, H2); the dashboard's
   `api_key` branch calls adopt, shows the reveal modal, and writes
   nothing to the Go api. Test: POST with authType `api_key` is 400 and
   no row exists.
3. **Edit becomes replace-style.** The modal can no longer prefill (it
   has nothing to prefill); updating means re-entering the secret, and
   the form says so. The delete-then-insert stays (an `UPDATE` route is
   Phase 2's job), but `created` resetting stops mattering to the UI,
   which now shows the list order, not dates.
4. **One error shape** (`{error: {message, code}}`) on all three
   accounts routes and `/facebook/token`; never echo the body, never
   return a driver error; the duplicate case says "already exists"
   without naming which one (M3).
5. Client hygiene: remove any secret-carrying `console.log`s; make every
   save check `res.ok` and surface failures (verify — the AccountsPage
   hooks already use react-query error paths).
6. Doc corrections of §6, same PR.

### Phase 1 — API keys v2 (`api_keys` + events), adopt only

The security lift. New table, new routes, verifier swap, Access page keys
card, clean break. No Go api change beyond what Phase 0 already did.

**Migration `NN_api_keys.up.sql`** (new tables + the destructive deletes
at the end; everything else additive):

```sql
CREATE TABLE api_keys (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      VARCHAR NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  public_id    VARCHAR NOT NULL UNIQUE,
  secret_hash  BYTES NOT NULL,
  name         VARCHAR NOT NULL,
  scopes       STRING[] NOT NULL,          -- explicit; '*' must be asked for
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at   TIMESTAMPTZ NOT NULL,
  last_used_at TIMESTAMPTZ,
  created_via  VARCHAR NOT NULL,           -- 'dashboard' | 'api:<public_id>'
  revoked_at   TIMESTAMPTZ
);

CREATE UNIQUE INDEX active_name_per_user
  ON api_keys (user_id, name) WHERE revoked_at IS NULL;

CREATE TABLE credential_events (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    VARCHAR NOT NULL,
  entity     VARCHAR NOT NULL,             -- 'api_key' | credentials.entity
  object_key VARCHAR NOT NULL,             -- public_id or credentials key
  action     VARCHAR NOT NULL,             -- created | replaced | rotated | revoked | deleted | updated
  actor      VARCHAR NOT NULL,             -- 'dashboard' | 'api:<public_id>' | 'oauth:facebook'
  at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Clean break: v2 rows, their tombstones, and the plaintext copies.
-- Legacy keys have no rows — they die with the verifier path, not here.
DELETE FROM credentials WHERE entity IN ('api_token', 'api_token_revoked', 'api_key');
```

**Verifier** (`auth.py` / `api_keys.py`): Auth0 RS256 → `vlab_` opaque key
(parse, lookup by public id, constant-time hash compare, expiry/revocation,
load scopes) — **the HS256 branch is deleted**, and with it
`API_KEY_SECRET`, `generate_api_token`, `persist_api_token`,
`assert_token_row_live`'s legacy half, and the tombstone machinery. The
TTL cache design carries over unchanged, keyed by public id, negative
caching kept; `last_used_at` is written on the cache miss, at most hourly,
fire-and-forget. The scope algebra (`scopes_allow`, `required_scope`,
`scope_enforcement_middleware`) is untouched — it never cared how a token
verifies, only what it grants.

**API surface** (replaces `/users/api-key`, `/users/api-keys/{jti}` and
`/users/api-keys/legacy-revocations` in the same release):

| Method & path | Purpose | Returns the secret? |
|---|---|---|
| `GET /users/api-keys` | list own keys (+ revoked behind a query flag) | no |
| `POST /users/api-keys` `{name, scopes}` | mint (scopes **required**; life fixed at 365 d) | **once**, in the 201 body |
| `PATCH /users/api-keys/:public_id` `{name?, scopes?}` | rename / narrow only | no |
| `POST /users/api-keys/:public_id/rotate` | new secret, same row | **once** |
| `DELETE /users/api-keys/:public_id` | revoke (soft) | no |

**Legacy cutover — clean break.** Every HS256 researcher key stops
verifying at deploy: v2 keys' rows are deleted by the migration, legacy
keys never had rows and lose their acceptance branch. Users recreate keys
through the new surface; `documentation/agent-api.md`'s getting-a-key
section switches to `POST /users/api-keys` with explicit scopes; the MCP
`list_api_keys`/`revoke_api_key` tools retarget (`id` becomes the public
id). Announce ahead of the deploy (dashboard banner) so nobody is
surprised by 401s.

**UI**: the Access page (§1.5) replaces Connected Accounts; the keys card
ships fully built; the services card renders today's rows at Phase 0
fidelity (type, label, connected date — which is all `GET /accounts`
returns now anyway).

**Tests to pin**: narrow-only PATCH (a widening PATCH is 400 and the row
is unchanged); rotate preserves `public_id`, name, scopes; constant-time
compare; cache expiry by injected clock; rejection of any `fly_`/JWT-ish
bearer after deploy (the HS256 path is gone); every v1 route 404s;
`last_used_at` throttled to hourly; the mint body ignores any
  `expires_in_days` (the life is fixed) and the reveal response is the
  only response that ever contains the token.

### Phase 2 — the credentials management plane, Go `api/` only

Everything from §1.2/§1.5 that isn't key-shaped. Still no usage-plane
change.

**Migration `NN_credentials_metadata.up.sql`** (additive, on
`credentials`):
- `id UUID NOT NULL DEFAULT gen_random_uuid()` + unique index — the
  stable handle for routes, replacing `(entity, key)` in paths.
- `updated_at TIMESTAMPTZ` (backfilled to `created`); a real `UPDATE`
  path so `created` stops resetting (M1).
- `secret_hint VARCHAR` — last 4 of the primary secret, computed at write
  time (per-entity, in Go, where the struct already knows which field is
  the secret) and backfilled in SQL per entity.
- `created_by VARCHAR` — `dashboard` | `api:<public_id>` |
  `oauth:facebook`.

**API surface**:

| Method & path | Purpose |
|---|---|
| `GET /accounts` | list; no `details`, bounded (limit, default 200); + `secret_hint`, `updated_at` |
| `POST /accounts/:type` | create, validated against the entity's struct; `409` on duplicate |
| `PATCH /accounts/:id` | non-secret fields (label) only |
| `PUT /accounts/:id/secret` | replace the secret (never echoed; recomputes the hint) |
| `DELETE /accounts/:id` | disconnect — one call, standard confirm. A legacy-FK conflict returns a clean 409 naming the blocking studies; everything else deletes |

**Disconnect** (simple by decision, 2026-12-06): one call, a standard
confirm dialog, no typed confirmation, no pre-flight dependency
queries. The row-level FK (`credentials_key_exists`) makes the DB itself
reject deletes that legacy studies still reference — that rejection is
translated into a clean 409 naming the studies, which is the one place
vlab cannot be as simple as fly. The two hazards a pre-check would have
caught are accepted and documented instead: a stored general conf naming
the deleted `credentials_key` breaks ad spend for that study
(`campaign_queries.get_user_info`), and a deleted row silently stops an
inference collector's INNER JOIN from seeing the study
(`connector.go:85-86`). Recovery in both cases is reconnecting an
account under the same name — cheap, and rarer than the ceremony.

**UI**: the services card fills in — `••••a1b2` hint, last-updated,
Replace secret, Disconnect. Facebook's connect flow writes by id (the
OAuth exchange handler gains an upsert-by-id). Every mutation writes a
`credential_events` row.

### Phase 3 — cleanup

1. Drop the `api_token_jti` computed column and its partial index
   (`20260904000000`/`…000001`) — their only reader died in Phase 1.
   (Separate migration; CRDB drops a computed column cleanly, and the
   index must go first or in the same statement pair.)
2. Sweep dead references: `VlabApiKeyAccount` and its Go test, the
   dashboard's `generateApiKey`-then-store flow remnants, `insert_credential`
   (L1), `/users/api-key` in docs and client code, `API_KEY_SECRET` in
   devops values/helm templates and any deploy env.
3. Fix or delete the typeform collector's fetch-then-ignore credentials
   path (L1) — out of this plan's blast radius, but name it here so it
   is not lost.

### Phase 4 — later / decide separately

- GitHub secret-scanning partner registration for the `vlab_` prefix.
- Per-item history view over `credential_events`.
- Application-layer encryption of secret `details` (envelope/KMS).
  **DECIDED no** (2026-12-06), on three grounds:
  1. **What it would protect** is narrow: a leaked backup file or a
     read-only SQL dump in the hands of someone with *no* pod or KMS
     access. Any compromise of a service that legitimately decrypts —
     which after this change is every usage-plane reader — reads
     everything anyway.
  2. **What it would cost** is the plan's core boundary. The usage plane
     reads `details` in plaintext today from ~8 readers in three
     languages: six inference collector binaries (Go), adopt's Meta
     proxy and legacy ad queries (Python), and ops scripts hitting prod
     via kubectl. Encrypting `details` hands every one of them KMS
     decrypt rights and decrypt code — exactly the cross-service
     coordination this plan exists to avoid.
  3. **What is actually at risk** after Phase 1 is only outbound
     third-party tokens (ad spend, survey reads) — not the keys *into*
     vlab, which are SHA-256 and need no encryption — and every one of
     them is revocable at the provider, which is the real recovery path.

  The cheap infra layer covers most of the realistic scenario without
  touching code: GCP persistent disks are encrypted at rest by default;
  CockroachDB store-level encryption is available if the cluster holds
  an Enterprise license; backups land in GCS, which is server-side
  encrypted (CMEK optional) — so "stolen disk" and "leaked backup
  bucket" are access-control problems, not cryptography problems. What
  remains uncovered is a live read-only SQL foothold, which is an
  incident (rotate tokens at the providers), not a design gap.

  Revisit only if the contents change grade — payment credentials or
  PII-bearing secrets would flip the calculus, and fly's dinersclub
  payments path shows what that looks like. If it ever happens: envelope
  encryption at the Go write boundary, one shared decrypt library, and
  its own project — never a rider on this one.
- Org-scoped keys/credentials — today everything here is user-scoped
  (accounts routes sit outside the `/:org` group; adopt keys key on
  `user_id`). Orgs exist and studies moved under them; whether *access*
  should is a product question this plan does not answer.

---

## 5. Open questions

1. **Expiry policy — DECIDED (2026-12-06)**: one lifetime, 365 days,
   matching fly. No menu, no "never"; see §1.4.
2. **Clean break — DECIDED (2026-12-06)**: every HS256 key stops working
   at the Phase 1 deploy; announced ahead. No dual-verify grace period.
3. **MCP — DECIDED (2026-12-06)**: keep `list_api_keys`/`revoke_api_key`,
   never add mint/rotate tools.
4. **Phase 4 encryption — DECIDED (2026-12-06)**: no. A DB/backup leak
   is not in the threat model at today's contents grade; see Phase 4
   for the reasoning and the revisit conditions.
5. **Disconnect with live dependents — DECIDED (2026-12-06)**: don't
   over-guard. One call, standard confirm, no pre-checks; FK conflicts
   surface as clean 409s; the silent hazards are documented, not
   guarded.

## 6. Doc corrections owed (land with Phase 0)

- `documentation/agent-api.md` § Getting a key: names are unique per
  user; keys are HS256 JWTs carrying the owner's Auth0 id (until Phase 1);
  scopes are optional *today* and absent means unrestricted (until
  Phase 1 makes them required).
- `documentation/agent-api.md` + wherever the accounts API is documented:
  `GET /accounts` returns full credential details today (until Phase 0),
  and `POST /accounts` accepts the `api_key` entity that stores a
  minted token in plaintext (until Phase 0).
- After Phase 1: the v2 key format, the `/users/api-key` removal, scopes
  required at mint; after Phase 3: `API_KEY_SECRET` vanishes from every
  env inventory.
- The seed's `facebook` row (`devops/seeds/…credentials.up.sql`) writes
  `{"token"}` where every reader expects `details->>'access_token'`;
  fix the seed so local runs match production shape.
