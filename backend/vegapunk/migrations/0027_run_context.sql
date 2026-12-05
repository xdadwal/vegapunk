-- How full the model's context was at a run's last request: that request's input (cache
-- reads and writes included) plus its output, so what the next answer starts from. Shown in a
-- chat's details on the Agent page. NULL for runs recorded before it, and when the provider
-- reports no usage.
ALTER TABLE agent_runs ADD COLUMN context_tokens INTEGER;
