-- Every time is UTC, on every screen and for the agent (decided 2026-12-06): the screens' time
-- zone setting and the host's own zone, which it defaulted to, are no longer kept.
DROP TABLE display_settings;
ALTER TABLE hosts DROP COLUMN timezone;
