-- Rollback for 0059: put the counts back on scans, and accept only the checks
-- there were. The occurrences of any later check go with it.
UPDATE scans SET
    keyboard_pages_probed = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'keyboard' AND name = 'pages'), 0),
    responsive_pages_probed = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'responsive' AND name = 'pages'), 0),
    focus_pages_checked = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'focus' AND name = 'pages'), 0),
    markup_pages_checked = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'markup' AND name = 'pages'), 0),
    motion_pages_checked = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'visual' AND name = 'pages'), 0),
    reading_order_pages_checked = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'visual' AND name = 'reading_order_pages'), 0),
    forms_pages_checked = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'forms' AND name = 'pages'), 0),
    forms_pressed = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'forms' AND name = 'pressed'), 0),
    forms_skipped = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'forms' AND name = 'skipped'), 0),
    forms_not_checked = COALESCE((SELECT value FROM scan_check_counts
        WHERE scan_id = scans.id AND check_key = 'forms' AND name = 'not_checked'), 0);
DROP TABLE scan_check_counts;

DELETE FROM page_a11y_findings WHERE pipeline NOT IN (
    'axe', 'semantic', 'keyboard', 'responsive', 'focus', 'visual',
    'alfa', 'protected_image', 'forms', 'markup'
);
DROP INDEX IF EXISTS idx_a11y_pipeline;
DROP INDEX IF EXISTS idx_a11y_rule_lookup;
ALTER TABLE page_a11y_findings ADD COLUMN _pipeline_tmp TEXT;
UPDATE page_a11y_findings SET _pipeline_tmp = pipeline;
ALTER TABLE page_a11y_findings DROP COLUMN pipeline;
ALTER TABLE page_a11y_findings
    ADD COLUMN pipeline TEXT NOT NULL DEFAULT 'axe'
    CHECK (pipeline IN (
        'axe', 'semantic', 'keyboard', 'responsive', 'focus', 'visual',
        'alfa', 'protected_image', 'forms', 'markup'
    ));
UPDATE page_a11y_findings SET pipeline = _pipeline_tmp
 WHERE _pipeline_tmp IS NOT NULL;
ALTER TABLE page_a11y_findings DROP COLUMN _pipeline_tmp;
CREATE INDEX idx_a11y_pipeline ON page_a11y_findings(scan_id, pipeline);
CREATE INDEX idx_a11y_rule_lookup
    ON page_a11y_findings(scan_id, pipeline, rule_id, page_id);
