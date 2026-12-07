-- Whether a check run was started by the administrator ("Run check now") rather than by the
-- daily schedule, so the two can be told apart. 0 for every other run, and for runs recorded
-- before this migration.
ALTER TABLE agent_runs ADD COLUMN on_demand INTEGER NOT NULL DEFAULT 0;
