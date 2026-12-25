-- 0059 — a new browser check needs no migration.
--
-- Until now each one needed two changes here: its name in the list of names that
-- page_a11y_findings.pipeline accepts, and columns on scans for its counts. The
-- list of checks is now one place in the code (audit.browser_checks), which
-- refuses a name it does not have (audit.db.repo). So:
--
-- 1. pipeline takes any name. SQLite cannot drop a CHECK constraint in place, so
--    the column is rebuilt as 0038 did, keeping every value. The two indexes that
--    cover it are dropped first, because SQLite will not drop an indexed column.
--
-- 2. scan_check_counts holds what each browser check counted in a scan: "pages",
--    the pages it gave an answer on, and what else it counts (the form error
--    check's pressed, skipped and not_checked forms, the visual check's
--    reading_order_pages). No row means zero. What the scans table held is copied.
--
-- The old columns of scans stay, unread from here on, so that an older Axcess can
-- still open this database. It shows a zero for a scan made after this.

DROP INDEX IF EXISTS idx_a11y_pipeline;
DROP INDEX IF EXISTS idx_a11y_rule_lookup;
ALTER TABLE page_a11y_findings ADD COLUMN _pipeline_tmp TEXT;
UPDATE page_a11y_findings SET _pipeline_tmp = pipeline;
ALTER TABLE page_a11y_findings DROP COLUMN pipeline;
ALTER TABLE page_a11y_findings ADD COLUMN pipeline TEXT NOT NULL DEFAULT 'axe';
UPDATE page_a11y_findings SET pipeline = _pipeline_tmp
 WHERE _pipeline_tmp IS NOT NULL;
ALTER TABLE page_a11y_findings DROP COLUMN _pipeline_tmp;
CREATE INDEX idx_a11y_pipeline ON page_a11y_findings(scan_id, pipeline);
CREATE INDEX idx_a11y_rule_lookup
    ON page_a11y_findings(scan_id, pipeline, rule_id, page_id);

CREATE TABLE scan_check_counts (
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    check_key TEXT NOT NULL,
    name TEXT NOT NULL,
    value INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (scan_id, check_key, name)
) WITHOUT ROWID;

INSERT INTO scan_check_counts (scan_id, check_key, name, value)
SELECT id, 'keyboard', 'pages', keyboard_pages_probed FROM scans WHERE keyboard_pages_probed > 0
UNION ALL
SELECT id, 'responsive', 'pages', responsive_pages_probed FROM scans WHERE responsive_pages_probed > 0
UNION ALL
SELECT id, 'focus', 'pages', focus_pages_checked FROM scans WHERE focus_pages_checked > 0
UNION ALL
SELECT id, 'markup', 'pages', markup_pages_checked FROM scans WHERE markup_pages_checked > 0
UNION ALL
SELECT id, 'visual', 'pages', motion_pages_checked FROM scans WHERE motion_pages_checked > 0
UNION ALL
SELECT id, 'visual', 'reading_order_pages', reading_order_pages_checked
  FROM scans WHERE reading_order_pages_checked > 0
UNION ALL
SELECT id, 'forms', 'pages', forms_pages_checked FROM scans WHERE forms_pages_checked > 0
UNION ALL
SELECT id, 'forms', 'pressed', forms_pressed FROM scans WHERE forms_pressed > 0
UNION ALL
SELECT id, 'forms', 'skipped', forms_skipped FROM scans WHERE forms_skipped > 0
UNION ALL
SELECT id, 'forms', 'not_checked', forms_not_checked FROM scans WHERE forms_not_checked > 0;
