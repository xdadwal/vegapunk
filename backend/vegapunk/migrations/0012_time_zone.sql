-- The time zone a host says it is in (an IANA name such as Europe/Berlin), when it can be
-- read, and the one the administrator chose for the screens. NULL there means "the host's".
ALTER TABLE hosts ADD COLUMN timezone TEXT;

CREATE TABLE display_settings (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  timezone TEXT
);
