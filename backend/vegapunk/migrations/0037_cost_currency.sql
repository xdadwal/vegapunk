-- The cost of agent runs: the currency prices are typed in (no conversion), an optional
-- price for cached input tokens, and when the cost totals were last started again (NULL:
-- never). Nothing is deleted by a reset.
ALTER TABLE ai_settings ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD';
ALTER TABLE ai_settings ADD COLUMN price_cached REAL;
ALTER TABLE ai_settings ADD COLUMN costs_since TEXT;
