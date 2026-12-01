-- Additive, idempotent personal-contract terms for negotiated transfers.
ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS appearance_bonus BIGINT NOT NULL DEFAULT 0;

ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS goal_bonus BIGINT NOT NULL DEFAULT 0;

ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS clean_sheet_bonus BIGINT NOT NULL DEFAULT 0;

ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS release_clause_offer BIGINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid='sm27_transfer_deals'::regclass
          AND conname='sm27_transfer_deals_release_clause_offer_check'
    ) THEN
        ALTER TABLE sm27_transfer_deals
            ADD CONSTRAINT sm27_transfer_deals_release_clause_offer_check
            CHECK (release_clause_offer IS NULL OR release_clause_offer >= 0);
    END IF;
END $$;
