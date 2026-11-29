-- The daily check can start on the hour or the half hour (UTC), so its time can be a round
-- one in time zones that are offset by half an hour.
ALTER TABLE check_settings ADD COLUMN minute INTEGER NOT NULL DEFAULT 0 CHECK (minute IN (0, 30));
