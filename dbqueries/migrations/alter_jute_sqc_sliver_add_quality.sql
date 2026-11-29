-- Migration: sliver-weight SQC tests — free-text quality (same as Breaker Card)
-- Module: juteSQC (card_sliver_wt, draw_sliver_wt, fin_draw_sliver_wt, spreader_sliver_wt)
-- Date: 2026-11-29
--
-- The register writes the quality beside each machine as free text ("Qua 10.5 lbs", "Mesta"),
-- not an item_mst / batch row. Run AFTER alter_jute_sqc_breaker_card_swt_add_quality.sql.

ALTER TABLE jute_sqc_card_sliver_wt     ADD COLUMN quality VARCHAR(100) NULL;
ALTER TABLE jute_sqc_draw_sliver_wt     ADD COLUMN quality VARCHAR(100) NULL;
ALTER TABLE jute_sqc_fin_draw_sliver_wt ADD COLUMN quality VARCHAR(100) NULL;
ALTER TABLE jute_sqc_spreader_sliver_wt ADD COLUMN quality VARCHAR(100) NULL;

-- Rollback:
-- ALTER TABLE jute_sqc_card_sliver_wt     DROP COLUMN quality;
-- ALTER TABLE jute_sqc_draw_sliver_wt     DROP COLUMN quality;
-- ALTER TABLE jute_sqc_fin_draw_sliver_wt DROP COLUMN quality;
-- ALTER TABLE jute_sqc_spreader_sliver_wt DROP COLUMN quality;
