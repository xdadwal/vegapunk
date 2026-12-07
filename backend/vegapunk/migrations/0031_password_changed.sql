-- When the admin's password was last set (on the Profile page or with reset-password). NULL
-- until the first change after this migration: the account's own created_at stands for it.
ALTER TABLE admin ADD COLUMN password_changed_at TEXT;
