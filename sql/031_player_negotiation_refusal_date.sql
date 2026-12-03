-- Persist the in-game date when a player refuses personal contract negotiations.
ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS rejected_on DATE;

-- Preserve a best-effort cooldown for player refusals recorded before this field existed.
UPDATE sm27_transfer_deals
   SET rejected_on=proposed_on
 WHERE rejected_on IS NULL
   AND stage='rejected'
   AND last_message LIKE 'Игрок отказался от предложения по зарплате%';

CREATE INDEX IF NOT EXISTS idx_sm27_transfer_player_refusal_cooldown
    ON sm27_transfer_deals(game_state_id,player_source_id,rejected_on)
    WHERE stage='rejected' AND rejected_on IS NOT NULL;
