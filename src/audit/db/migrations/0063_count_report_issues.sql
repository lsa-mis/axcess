-- 0063: each issue type's numbers, ready to read.
--
-- Issues and Reports counted the elements of 0060 each time they opened. These
-- columns are those counts, and the triggers change them with the elements, in
-- the same transaction. So opening a screen reads one row for each issue type,
-- however many occurrences it has.
ALTER TABLE report_issues ADD COLUMN elements INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN revealed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN pages INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN repeat_pages INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN status_new INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN status_reviewing INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN status_in_progress INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN status_remediated INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN status_accepted_risk INTEGER NOT NULL DEFAULT 0;
ALTER TABLE report_issues ADD COLUMN status_false_positive INTEGER NOT NULL DEFAULT 0;

UPDATE report_issues
   SET (elements, revealed, status_new, status_reviewing, status_in_progress, status_remediated, status_accepted_risk, status_false_positive) = (
           SELECT COUNT(*), COALESCE(SUM(revealed), 0),
                  COALESCE(SUM(status = 'new'), 0),
                  COALESCE(SUM(status = 'reviewing'), 0),
                  COALESCE(SUM(status = 'in_progress'), 0),
                  COALESCE(SUM(status = 'remediated'), 0),
                  COALESCE(SUM(status = 'accepted_risk'), 0),
                  COALESCE(SUM(status = 'false_positive'), 0)
             FROM report_elements WHERE issue_id = report_issues.id),
       (pages, repeat_pages) = (
           SELECT COALESCE(SUM(elements > 0), 0), COALESCE(SUM(elements = 0), 0)
             FROM report_issue_pages WHERE issue_id = report_issues.id);

CREATE TRIGGER report_issues_element_added AFTER INSERT ON report_elements
BEGIN
    UPDATE report_issues
       SET elements = elements + 1,
           revealed = revealed + NEW.revealed,
           status_new = status_new + (NEW.status = 'new'),
           status_reviewing = status_reviewing + (NEW.status = 'reviewing'),
           status_in_progress = status_in_progress + (NEW.status = 'in_progress'),
           status_remediated = status_remediated + (NEW.status = 'remediated'),
           status_accepted_risk = status_accepted_risk + (NEW.status = 'accepted_risk'),
           status_false_positive = status_false_positive + (NEW.status = 'false_positive')
     WHERE id = NEW.issue_id;
END;

CREATE TRIGGER report_issues_element_changed
AFTER UPDATE OF status, revealed ON report_elements
WHEN OLD.status <> NEW.status OR OLD.revealed <> NEW.revealed
BEGIN
    UPDATE report_issues
       SET revealed = revealed + NEW.revealed - OLD.revealed,
           status_new = status_new + (NEW.status = 'new') - (OLD.status = 'new'),
           status_reviewing = status_reviewing + (NEW.status = 'reviewing') - (OLD.status = 'reviewing'),
           status_in_progress = status_in_progress + (NEW.status = 'in_progress') - (OLD.status = 'in_progress'),
           status_remediated = status_remediated + (NEW.status = 'remediated') - (OLD.status = 'remediated'),
           status_accepted_risk = status_accepted_risk + (NEW.status = 'accepted_risk') - (OLD.status = 'accepted_risk'),
           status_false_positive = status_false_positive + (NEW.status = 'false_positive') - (OLD.status = 'false_positive')
     WHERE id = NEW.issue_id;
END;

CREATE TRIGGER report_issues_page_added AFTER INSERT ON report_issue_pages
BEGIN
    UPDATE report_issues
       SET pages = pages + (NEW.elements > 0), repeat_pages = repeat_pages + (NEW.elements = 0)
     WHERE id = NEW.issue_id;
END;

CREATE TRIGGER report_issues_page_changed AFTER UPDATE OF elements ON report_issue_pages
WHEN (OLD.elements > 0) <> (NEW.elements > 0)
BEGIN
    UPDATE report_issues
       SET pages = pages + (NEW.elements > 0) - (OLD.elements > 0),
           repeat_pages = repeat_pages + (NEW.elements = 0) - (OLD.elements = 0)
     WHERE id = NEW.issue_id;
END;
