-- Store every personal-contract term separately from the selling club's transfer offer.
ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS appearance_bonus BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS goal_bonus BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS clean_sheet_bonus BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS release_clause_offer BIGINT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname='sm27_transfer_deals_appearance_bonus_nonnegative'
          AND conrelid='sm27_transfer_deals'::regclass
    ) THEN
        ALTER TABLE sm27_transfer_deals
            ADD CONSTRAINT sm27_transfer_deals_appearance_bonus_nonnegative
            CHECK (appearance_bonus >= 0) NOT VALID;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname='sm27_transfer_deals_goal_bonus_nonnegative'
          AND conrelid='sm27_transfer_deals'::regclass
    ) THEN
        ALTER TABLE sm27_transfer_deals
            ADD CONSTRAINT sm27_transfer_deals_goal_bonus_nonnegative
            CHECK (goal_bonus >= 0) NOT VALID;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname='sm27_transfer_deals_clean_sheet_bonus_nonnegative'
          AND conrelid='sm27_transfer_deals'::regclass
    ) THEN
        ALTER TABLE sm27_transfer_deals
            ADD CONSTRAINT sm27_transfer_deals_clean_sheet_bonus_nonnegative
            CHECK (clean_sheet_bonus >= 0) NOT VALID;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname='sm27_transfer_deals_release_clause_offer_nonnegative'
          AND conrelid='sm27_transfer_deals'::regclass
    ) THEN
        ALTER TABLE sm27_transfer_deals
            ADD CONSTRAINT sm27_transfer_deals_release_clause_offer_nonnegative
            CHECK (release_clause_offer IS NULL OR release_clause_offer >= 0) NOT VALID;
    END IF;
END $$;
