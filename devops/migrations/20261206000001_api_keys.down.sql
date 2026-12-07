-- Drops the v2 key tables. The deleted `credentials` rows of the up migration
-- are NOT restored: the tokens were never stored (and the api_key rows stored
-- them in plaintext, which is the reason they were deleted in the first
-- place). Reverting a clean break was never on the menu; the escape hatch is
-- minting new keys.
DROP TABLE credential_events;
DROP TABLE api_keys;
