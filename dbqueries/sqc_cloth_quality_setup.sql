-- =============================================================================
-- SQC / Weaving: Cloth Quality + Loom master setup (tenant DB)
-- =============================================================================
-- Feeds:
--   * Cloth Quality dropdown  -> beaming_query.get_beaming_cloth_items_query
--       item_mst under any item_grp_mst (or descendant) with item_type_id = 5, co_id = @co_id
--   * Loom dropdown           -> weaving_query.get_weaving_entry_machines_query
--       machine_mst (active=1) whose machine_type_mst.machine_type_name = 'Loom'
--       and whose dept_mst.branch_id = the selected branch
--
-- Idempotent: safe to run more than once. Nothing is updated or deleted.
-- USAGE: `USE <tenant_db>;`, set the variables in section 0, run section 1
-- (diagnostics), review, then run sections 2-5.
-- =============================================================================

-- USE dev3;   -- <-- set your tenant database

-- -----------------------------------------------------------------------------
-- 0. Parameters (EDIT)
-- -----------------------------------------------------------------------------
SET @co_id      := 1;        -- company id (co_mst.co_id)
SET @branch_id  := 1;        -- branch for looms (branch_mst.branch_id)
SET @user_id    := 1;        -- updated_by
SET @grp_code   := 'JC';
SET @grp_name   := 'JUTE CLOTH';

-- -----------------------------------------------------------------------------
-- 1. Diagnostics (read-only) - run these first
-- -----------------------------------------------------------------------------
SELECT * FROM item_type_master ORDER BY item_type_id;

SELECT item_grp_id, parent_grp_id, item_grp_code, item_grp_name, item_type_id, active
FROM item_grp_mst WHERE co_id = @co_id AND item_type_id = 5;

-- Existing cloth-like items that may be in an un-typed group (move them instead of re-creating)
SELECT i.item_id, i.item_code, i.item_name, g.item_grp_id, g.item_grp_name, g.item_type_id
FROM item_mst i JOIN item_grp_mst g ON g.item_grp_id = i.item_grp_id
WHERE g.co_id = @co_id AND (i.item_name LIKE '%cloth%' OR i.item_name LIKE '%hessian%'
       OR i.item_name LIKE '%sacking%' OR g.item_grp_name LIKE '%cloth%');

SELECT * FROM machine_type_mst WHERE machine_type_name = 'Loom';

SELECT m.machine_id, m.mech_code, m.machine_name, m.active, d.dept_id, d.dept_desc, d.branch_id
FROM machine_mst m
JOIN machine_type_mst mt ON mt.machine_type_id = m.machine_type_id
JOIN dept_mst d ON d.dept_id = m.dept_id
WHERE mt.machine_type_name = 'Loom';

-- -----------------------------------------------------------------------------
-- 2. Item type 5 = Jute Cloth (only if id 5 is free; if section 1 shows id 5 under
--    another name, STOP and resolve that first - code hard-codes 5 as cloth)
-- -----------------------------------------------------------------------------
INSERT INTO item_type_master (item_type_id, item_type_name, updated_by)
SELECT 5, 'Jute Cloth', @user_id
WHERE NOT EXISTS (SELECT 1 FROM item_type_master WHERE item_type_id = 5);

-- -----------------------------------------------------------------------------
-- 3. Top-level JUTE CLOTH item group for the company (skipped if any type-5 group exists)
-- -----------------------------------------------------------------------------
INSERT INTO item_grp_mst (parent_grp_id, active, co_id, updated_by, item_grp_name, item_grp_code, item_type_id)
SELECT NULL, '1', @co_id, @user_id, @grp_name, @grp_code, 5
WHERE NOT EXISTS (SELECT 1 FROM item_grp_mst WHERE co_id = @co_id AND item_type_id = 5);

SET @cloth_grp_id := (SELECT item_grp_id FROM item_grp_mst
                      WHERE co_id = @co_id AND item_type_id = 5
                      ORDER BY (parent_grp_id IS NULL) DESC, item_grp_id LIMIT 1);
SELECT @cloth_grp_id AS cloth_grp_id;

-- -----------------------------------------------------------------------------
-- 4. Cloth qualities (EDIT the list - these are your sorts/qualities)
--    Option A: move existing items found in section 1 into the group:
--      UPDATE item_mst SET item_grp_id = @cloth_grp_id WHERE item_id IN (...);
--    Option B: create new items below (skipped per code if it already exists in the group)
-- -----------------------------------------------------------------------------
DROP TEMPORARY TABLE IF EXISTS tmp_cloth;
CREATE TEMPORARY TABLE tmp_cloth (item_code VARCHAR(255), item_name VARCHAR(255));
INSERT INTO tmp_cloth (item_code, item_name) VALUES
  ('JC-HES-40',  'HESSIAN 40" 10 OZ'),     -- EDIT / REPLACE
  ('JC-SAC-B',   'SACKING B-TWILL'),       -- EDIT / REPLACE
  ('JC-CBC',     'CARPET BACKING CLOTH');  -- EDIT / REPLACE

INSERT INTO item_mst (active, updated_by, item_grp_id, item_code, item_name,
                      tangible, saleable, manufacturable, purchaseable, consumable)
SELECT 1, @user_id, @cloth_grp_id, t.item_code, t.item_name, 1, 1, 1, 0, 0
FROM tmp_cloth t
WHERE @cloth_grp_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM item_mst i
                  WHERE i.item_grp_id = @cloth_grp_id AND i.item_code = t.item_code);

-- -----------------------------------------------------------------------------
-- 5. Loom machine type (looms themselves: add via Machine Master UI under a
--    weaving department of @branch_id, machine type = 'Loom', active = 1)
-- -----------------------------------------------------------------------------
INSERT INTO machine_type_mst (machine_type_name, updated_by, active)
SELECT 'Loom', @user_id, 1
WHERE NOT EXISTS (SELECT 1 FROM machine_type_mst WHERE machine_type_name = 'Loom');

-- -----------------------------------------------------------------------------
-- 6. Verify - exactly what the dropdowns will return
-- -----------------------------------------------------------------------------
WITH RECURSIVE cloth_grp AS (
    SELECT item_grp_id, 1 AS depth FROM item_grp_mst WHERE co_id = @co_id AND item_type_id = 5
    UNION ALL
    SELECT c.item_grp_id, p.depth + 1 FROM item_grp_mst c
    JOIN cloth_grp p ON c.parent_grp_id = p.item_grp_id WHERE p.depth < 10
)
SELECT DISTINCT i.item_id, i.item_code, i.item_name
FROM item_mst i JOIN cloth_grp cg ON cg.item_grp_id = i.item_grp_id
WHERE i.active = 1 ORDER BY i.item_name;

SELECT m.machine_id, m.mech_code, m.machine_name
FROM machine_mst m
JOIN machine_type_mst mt ON mt.machine_type_id = m.machine_type_id
JOIN dept_mst d ON d.dept_id = m.dept_id
WHERE m.active = 1 AND mt.active = 1 AND mt.machine_type_name = 'Loom' AND d.branch_id = @branch_id;
