-- Retry the 2026/27 RPL live Transfermarkt import after the explicit JSONB text cast fix.
-- A succeeded import is never reset. The previous failed/running attempt is allowed to retry
-- on this deployment's application startup (the retry gate is 30 minutes).

UPDATE sm27_rpl_transfermarkt_import_state
SET status='failed',
    attempted_at=now()-interval '31 minutes',
    finished_at=now(),
    error_message='Retry permitted after explicit text cast for rpl_roster_season JSONB metadata'
WHERE import_key='rpl-2026-27'
  AND status<>'succeeded';
