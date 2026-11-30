-- Keep transfer history on the exact in-game date the player arrives.
-- Idempotent data repair: no deal, player, club, or financial record is deleted.
UPDATE sm27_world_transfer_deals
SET visible_on=arrival_on,updated_at=now()
WHERE visible_on IS DISTINCT FROM arrival_on;

UPDATE sm27_transfer_deals
SET visible_on=arrival_on,updated_at=now()
WHERE arrival_on IS NOT NULL
  AND visible_on IS DISTINCT FROM arrival_on;
