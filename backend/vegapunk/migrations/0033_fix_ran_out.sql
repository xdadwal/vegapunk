-- Why a fix's agent stopped short, for the next proposal: 'actions' (it used every action or
-- command allowed), 'steps' (its step limit) or 'time' (its time limit). NULL when it ended on
-- its own, and for fixes recorded before this migration.
ALTER TABLE fixes ADD COLUMN ran_out TEXT CHECK (ran_out IS NULL OR ran_out IN ('actions', 'steps', 'time'));
