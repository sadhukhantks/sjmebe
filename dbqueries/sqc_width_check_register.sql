-- =============================================================================
-- R-08-21 Loom Width Check register layout (tenant DB)
-- Adds the fields on the paper register: cloth Type, remarks/sign-off note,
-- free-typed loom number (when looms are not in machine_mst) and the re-check width
-- written beside a circled (below-standard) reading. A row with a loom number and no
-- width = loom stopped ("—" on the register).
-- Additive, nullable columns only.
-- =============================================================================

ALTER TABLE jute_sqc_width_picks
  ADD COLUMN cloth_type VARCHAR(20) NULL AFTER std_picks,
  ADD COLUMN remarks VARCHAR(500) NULL AFTER inspector_name;

ALTER TABLE jute_sqc_width_picks_dtl
  ADD COLUMN loom_no VARCHAR(20) NULL AFTER loom_id,
  ADD COLUMN recheck_width_cm DECIMAL(6,2) NULL AFTER width_cm;
