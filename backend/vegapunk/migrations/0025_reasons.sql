-- The administrator's optional one-line reason for rejecting a fix or reviewing a finding.
-- The agent reads it in later runs about the same finding or container.
ALTER TABLE fixes ADD COLUMN reject_reason TEXT;
ALTER TABLE findings ADD COLUMN review_reason TEXT;
