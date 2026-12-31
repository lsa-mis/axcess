-- 0065 — a new browser check needs no migration.
--
-- Until now each one needed two changes here: its name in the list of names that
-- page_a11y_findings.pipeline accepts, and columns on scans for its counts. The
-- list of checks is now one place in the code (audit.browser_checks), which
-- refuses a name it does not have (audit.db.repo). So:
--
-- 1. pipeline takes any name. The CHECK is taken out of the table's own text, the
--    way SQLite documents for a change that no row depends on
--    (https://www.sqlite.org/lang_altertable.html, section 7). Building the column
--    anew, as 0038 did, would write every occurrence again, which is minutes for a
--    large database, and drop the triggers and indexes of 0059 to 0064 first.
--
-- 2. scan_check_counts holds what each browser check counted in a scan: "pages",
--    the pages it gave an answer on, and what else it counts (the form error
--    check's pressed, skipped and not_checked forms, the visual check's
--    reading_order_pages). No row means zero. What the scans table held is copied.
--
-- The old columns of scans stay, unread from here on, so that an older Axcess can
-- still open this database. It shows a zero for a scan made after this.

PRAGMA writable_schema = ON;
UPDATE sqlite_schema
   SET sql = rtrim(substr(sql, 1, instr(sql, 'CHECK (pipeline IN (') - 1), ' ' || char(10))
             || substr(sql, instr(sql, 'CHECK (pipeline IN (')
                + instr(substr(sql, instr(sql, 'CHECK (pipeline IN (')), '))') + 1)
 WHERE type = 'table' AND name = 'page_a11y_findings'
   AND instr(sql, 'CHECK (pipeline IN (') > 0;
PRAGMA writable_schema = RESET;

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
