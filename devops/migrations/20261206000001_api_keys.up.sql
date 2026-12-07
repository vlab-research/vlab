-- API keys v2 (`planning/credentials-and-api-keys.md` §4 Phase 1).
--
-- api_keys: access INTO vlab. Opaque bearer token, stored only as SHA-256; the
-- public_id is the handle the UI and rotate/revoke address. Soft revoke via
-- revoked_at, so history survives and the partial unique index below frees the
-- name for reuse once a key is revoked.
--
-- users.id is the Auth0 VARCHAR id, NOT a UUID.
CREATE TABLE api_keys (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      VARCHAR NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  public_id    VARCHAR NOT NULL UNIQUE,
  secret_hash  BYTES NOT NULL,
  name         VARCHAR NOT NULL,
  scopes       STRING[] NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at   TIMESTAMPTZ NOT NULL,
  last_used_at TIMESTAMPTZ,
  created_via  VARCHAR NOT NULL,
  revoked_at   TIMESTAMPTZ
);

-- One LIVE key per (user, name); revoked keys release theirs.
CREATE UNIQUE INDEX active_name_per_user
  ON api_keys (user_id, name) WHERE revoked_at IS NULL;

-- Audit trail for every management mutation on both new and legacy tables.
CREATE TABLE credential_events (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    VARCHAR NOT NULL,
  entity     VARCHAR NOT NULL,
  object_key VARCHAR NOT NULL,
  action     VARCHAR NOT NULL,
  actor      VARCHAR NOT NULL,
  at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Clean break: v2 rows, their tombstones, and the plaintext copies the old
-- dashboard used to persist. Legacy keys have no rows -- they die with the
-- HS256 acceptance branch the deploy that ships this removes, not here.
-- This DELETE is not reversible: the .down migration drops the new tables but
-- deliberately does not resurrect key rows nobody can reconstruct.
DELETE FROM credentials WHERE entity IN ('api_token', 'api_token_revoked', 'api_key');
