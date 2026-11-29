-- Migration: R-08-05/06/07 Breaker Card SQC — free-text quality
-- Module: juteSQC (breaker_card_swt)
-- Date: 2026-11-29
--
-- The register writes the quality beside each B/card as free text ("Qua 22 lbs", "Mesta",
-- "10.5 lbs"), which is not an item_mst row. Store it as typed; item_id stays for old rows.

ALTER TABLE jute_sqc_breaker_card_swt
    ADD COLUMN quality VARCHAR(100) NULL AFTER item_id;

-- Rollback:
-- ALTER TABLE jute_sqc_breaker_card_swt DROP COLUMN quality;
