-- Migration: SQC reports — signed copies
-- Module: juteSQC (sqc_reports)
-- Date: 2026-11-29
--
-- The QC office prints each SQC report (PDF), signs it and writes remarks by hand, then
-- uploads the scan here. One report type + date + branch can carry several uploads
-- (re-signed copies, extra pages). File bytes live in the row, like hrms_employee_face.

CREATE TABLE IF NOT EXISTS jute_sqc_report_upload (
    report_upload_id INT AUTO_INCREMENT PRIMARY KEY,
    co_id            INT          NOT NULL,
    branch_id        INT          NOT NULL,
    report_type      VARCHAR(40)  NOT NULL,   -- sliver_weight | jute_bag_test | width_check | yarn_test
    report_date      DATE         NOT NULL,
    file_name        VARCHAR(255) NOT NULL,
    content_type     VARCHAR(100) NOT NULL,
    file_size        INT          NOT NULL,
    file_data        LONGBLOB     NOT NULL,
    remarks          TEXT         NULL,
    active           TINYINT      NOT NULL DEFAULT 1,
    updated_by       INT          NULL,
    updated_date_time DATETIME    NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY idx_sqc_report_upload_lookup (co_id, branch_id, report_type, report_date)
);

-- Rollback:
-- DROP TABLE jute_sqc_report_upload;
