-- Rollback for 0058: drop the focus and motion checks' page counts, and the mark
-- that says a report has them. With the mark left in, a report would read 0 for
-- "Not recorded" once 0058 is applied again.
UPDATE scans SET config_json = json_remove(config_json, '$.focus_visual_coverage_version')
 WHERE json_valid(config_json)
   AND json_type(config_json, '$.focus_visual_coverage_version') IS NOT NULL;
ALTER TABLE scans DROP COLUMN reading_order_pages_checked;
ALTER TABLE scans DROP COLUMN motion_pages_checked;
ALTER TABLE scans DROP COLUMN focus_pages_checked;
