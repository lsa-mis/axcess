-- 0062: keep the tables of 0060 right, whoever writes an occurrence.
--
-- Triggers, not code beside each write: five functions write occurrences or
-- their statuses, a deleted page takes its own along, and one write that forgot
-- the tables would leave a wrong number on Reports for good.
--
-- What is about the whole page never merges: the same words as in 0061, and as
-- `_is_page_level_target` in audit/web/issues.py. `iif` and not CASE where yoyo
-- would take the END for the trigger's own.

CREATE TRIGGER report_elements_found AFTER INSERT ON page_a11y_findings
BEGIN
    INSERT INTO report_issues (scan_id, pipeline, rule_id, outcome, first_url, first_finding_id)
    SELECT NEW.scan_id, NEW.pipeline, NEW.rule_id,
           iif(NEW.pipeline = 'alfa' OR NEW.engine_outcome = 'cant_tell', NEW.engine_outcome, ''),
           url_normalized, NEW.id
      FROM pages WHERE id = NEW.page_id
    ON CONFLICT (scan_id, pipeline, rule_id, outcome) DO UPDATE
       SET first_url = excluded.first_url, first_finding_id = excluded.first_finding_id
     WHERE (excluded.first_url, excluded.first_finding_id) < (first_url, first_finding_id);

    -- Pages are saved out of order: an earlier page can bring a known element.
    UPDATE report_elements
       SET finding_id = NEW.id, page_id = NEW.page_id, status = NEW.status,
           page_url = (SELECT url_normalized FROM pages WHERE id = NEW.page_id),
           revealed = COALESCE(NEW.revealed_by, '') <> ''
     WHERE id = (SELECT e.id FROM report_elements e JOIN page_a11y_findings f ON f.id = e.finding_id
         WHERE e.issue_id = (SELECT id FROM report_issues
         WHERE scan_id = NEW.scan_id AND pipeline = NEW.pipeline AND rule_id = NEW.rule_id
           AND outcome = iif(NEW.pipeline = 'alfa' OR NEW.engine_outcome = 'cant_tell',
                             NEW.engine_outcome, ''))
           AND e.target_hash = NEW.target_hash
           AND f.target_selector = NEW.target_selector
           AND COALESCE(f.html_snippet, '') = COALESCE(NEW.html_snippet, ''))
       AND (NEW.page_id, NEW.id) < (page_id, finding_id);

    INSERT INTO report_issue_pages (issue_id, page_id, elements, repeats)
    SELECT issue_id, NEW.page_id, 0, 1 FROM report_elements
     WHERE id = (SELECT e.id FROM report_elements e JOIN page_a11y_findings f ON f.id = e.finding_id
         WHERE e.issue_id = (SELECT id FROM report_issues
         WHERE scan_id = NEW.scan_id AND pipeline = NEW.pipeline AND rule_id = NEW.rule_id
           AND outcome = iif(NEW.pipeline = 'alfa' OR NEW.engine_outcome = 'cant_tell',
                             NEW.engine_outcome, ''))
           AND e.target_hash = NEW.target_hash
           AND f.target_selector = NEW.target_selector
           AND COALESCE(f.html_snippet, '') = COALESCE(NEW.html_snippet, ''))
       AND finding_id <> NEW.id
    ON CONFLICT (issue_id, page_id) DO UPDATE SET repeats = repeats + 1;

    INSERT INTO report_elements
        (issue_id, target_hash, finding_id, page_id, page_url, status, revealed)
    SELECT (SELECT id FROM report_issues
         WHERE scan_id = NEW.scan_id AND pipeline = NEW.pipeline AND rule_id = NEW.rule_id
           AND outcome = iif(NEW.pipeline = 'alfa' OR NEW.engine_outcome = 'cant_tell',
                             NEW.engine_outcome, '')),
           iif(NEW.target_hash = ''
               OR lower(trim(NEW.target_selector, char(9, 10, 11, 12, 13, 32)))
                  IN ('', 'html', 'body', 'head', ':root', '(unknown)')
               OR iif(NEW.target_selector GLOB '{*' AND json_valid(NEW.target_selector),
                      COALESCE(json_extract(NEW.target_selector, '$.type') = 'document', 0)
                      OR COALESCE(json_extract(NEW.target_selector, '$.path')
                                  IN ('/html[1]', '/html[1]/body[1]', '/html[1]/head[1]'), 0),
                      0),
               NULL, NEW.target_hash),
           NEW.id, NEW.page_id, url_normalized, NEW.status, COALESCE(NEW.revealed_by, '') <> ''
      FROM pages
     WHERE id = NEW.page_id
       AND (SELECT e.id FROM report_elements e JOIN page_a11y_findings f ON f.id = e.finding_id
         WHERE e.issue_id = (SELECT id FROM report_issues
         WHERE scan_id = NEW.scan_id AND pipeline = NEW.pipeline AND rule_id = NEW.rule_id
           AND outcome = iif(NEW.pipeline = 'alfa' OR NEW.engine_outcome = 'cant_tell',
                             NEW.engine_outcome, ''))
           AND e.target_hash = NEW.target_hash
           AND f.target_selector = NEW.target_selector
           AND COALESCE(f.html_snippet, '') = COALESCE(NEW.html_snippet, '')) IS NULL;
END;

CREATE TRIGGER report_elements_added AFTER INSERT ON report_elements
BEGIN
    INSERT INTO report_issue_pages (issue_id, page_id, elements, repeats)
    VALUES (NEW.issue_id, NEW.page_id, 1, 0)
    ON CONFLICT (issue_id, page_id) DO UPDATE SET elements = elements + 1;
END;

CREATE TRIGGER report_elements_moved AFTER UPDATE OF page_id ON report_elements
WHEN OLD.page_id <> NEW.page_id
BEGIN
    UPDATE report_issue_pages SET elements = elements - 1, repeats = repeats + 1
     WHERE issue_id = OLD.issue_id AND page_id = OLD.page_id;
    INSERT INTO report_issue_pages (issue_id, page_id, elements, repeats)
    VALUES (NEW.issue_id, NEW.page_id, 1, 0)
    ON CONFLICT (issue_id, page_id) DO UPDATE SET elements = elements + 1;
END;

CREATE TRIGGER report_elements_status AFTER UPDATE OF status ON page_a11y_findings
WHEN OLD.status <> NEW.status
BEGIN
    UPDATE report_elements SET status = NEW.status WHERE finding_id = NEW.id;
END;

-- Neither happens in a scan: `target_hash` is made of the other two. A markup
-- one has only the start of the code, so there it can.
CREATE TRIGGER report_elements_changed
AFTER UPDATE OF scan_id, rule_id, pipeline, engine_outcome, target_hash, target_selector,
                html_snippet, revealed_by ON page_a11y_findings
WHEN (OLD.scan_id, OLD.rule_id, OLD.pipeline, OLD.engine_outcome, OLD.target_hash,
      OLD.target_selector, COALESCE(OLD.html_snippet, ''), COALESCE(OLD.revealed_by, ''))
  <> (NEW.scan_id, NEW.rule_id, NEW.pipeline, NEW.engine_outcome, NEW.target_hash,
      NEW.target_selector, COALESCE(NEW.html_snippet, ''), COALESCE(NEW.revealed_by, ''))
BEGIN
    INSERT INTO report_issues
        (scan_id, pipeline, rule_id, outcome, first_url, first_finding_id, recount)
    VALUES (NEW.scan_id, NEW.pipeline, NEW.rule_id,
            iif(NEW.pipeline = 'alfa' OR NEW.engine_outcome = 'cant_tell', NEW.engine_outcome, ''),
            '', NEW.id, 1)
    ON CONFLICT (scan_id, pipeline, rule_id, outcome) DO UPDATE SET recount = 1;
    UPDATE report_issues SET recount = 1
     WHERE scan_id = OLD.scan_id AND pipeline = OLD.pipeline AND rule_id = OLD.rule_id;
END;

-- Not when the whole report goes: its rows here go with it.
CREATE TRIGGER report_elements_deleted AFTER DELETE ON page_a11y_findings
WHEN EXISTS (SELECT 1 FROM scans WHERE id = OLD.scan_id)
BEGIN
    UPDATE report_issues SET recount = 1
     WHERE scan_id = OLD.scan_id AND pipeline = OLD.pipeline AND rule_id = OLD.rule_id;
END;
