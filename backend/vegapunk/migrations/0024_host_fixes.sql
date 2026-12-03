-- Host fixes can now be approved. Those proposed before this version were written when they
-- could not run, never with root in mind: reject them, so a new one must be proposed.
UPDATE fixes
SET status = 'rejected',
    report = 'Proposed before host fixes could run. Propose a fix again.',
    decided_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE kind = 'host' AND status = 'proposed';
