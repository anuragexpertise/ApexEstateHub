-- alter_004_events_updated_at.sql
-- Bug fix: trg_events_updated (fn_trg_set_updated_at) sets NEW.updated_at, but the events table had no such column,
-- so EVERY update of an event failed with: record "new" has no field "updated_at".
-- Idempotent. Apply with:
--   python3 database/alter_database.py --file database/alter_004_events_updated_at.sql --yes
-- (Fresh installs already carry the column in estatehub.sql; --upsert covers it too.)

ALTER TABLE events ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT NOW();
