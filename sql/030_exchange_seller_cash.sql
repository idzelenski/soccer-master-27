-- Additive, idempotent cash component paid by the selling club in a player exchange.
ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS exchange_cash_from_seller BIGINT NOT NULL DEFAULT 0;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname='sm27_transfer_deals_exchange_cash_from_seller_nonnegative'
          AND conrelid='sm27_transfer_deals'::regclass
    ) THEN
        ALTER TABLE sm27_transfer_deals
            ADD CONSTRAINT sm27_transfer_deals_exchange_cash_from_seller_nonnegative
            CHECK (exchange_cash_from_seller >= 0) NOT VALID;
    END IF;
END $$;

-- Existing AI free-agent signings are also announced immediately, even when
-- the deal was agreed before this migration and the player is still in transit.
INSERT INTO sm27_news_items
    (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
SELECT d.game_state_id,
       'free-agent-agreed:'||d.player_id::text,
       'transfer',
       p.name||' согласовал переход в '||buyer.name,
       p.name||' согласовал контракт с клубом '||buyer.name||
           '. Прибытие ожидается '||coalesce(d.arrival_on,d.proposed_on)::text||'.',
       d.proposed_on,
       d.player_source_id
FROM sm27_transfer_deals d
JOIN players p ON p.id=d.player_id AND p.game_state_id=d.game_state_id
JOIN clubs buyer ON buyer.id=d.buying_club_id AND buyer.game_state_id=d.game_state_id
WHERE d.selling_club_id IS NULL
  AND d.is_ai IS TRUE
  AND d.deal_type='permanent'
  AND d.stage IN ('pending_arrival','completed')
ON CONFLICT (game_state_id,event_key) DO NOTHING;
