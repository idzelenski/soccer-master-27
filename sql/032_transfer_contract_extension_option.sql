-- Persist the player's agreed club extension option as part of a permanent transfer.
ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS contract_extension_option BOOLEAN NOT NULL DEFAULT FALSE;
