-- Rollback for 0058: drop the focus and motion checks' page counts.
ALTER TABLE scans DROP COLUMN reading_order_pages_checked;
ALTER TABLE scans DROP COLUMN motion_pages_checked;
ALTER TABLE scans DROP COLUMN focus_pages_checked;
