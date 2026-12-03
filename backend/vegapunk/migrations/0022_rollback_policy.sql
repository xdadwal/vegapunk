-- The restart policy the container had before an update (JSON: Name, MaximumRetryCount).
-- The kept copy's own policy is set to "no" while it waits, so a rollback that finds no
-- container under the name (nothing to take the policy from) gives it this one back.
ALTER TABLE fixes ADD COLUMN rollback_policy TEXT;
