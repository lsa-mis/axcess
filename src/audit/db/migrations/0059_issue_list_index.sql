-- 0059 — two indexes that hold all that Reports and Issues read of a report.
--
-- They read every occurrence of a report, and the address of every page. Both
-- lie between the saved copies of the pages, so a large report was read from
-- all over the file: 869,672 occurrences on 30,447 pages took 19 to 28 s, 1 to
-- 2 of them work (2026-12-29, 7.1 GB database, 8 GB Mac). From here, about 1 s.
--
-- `target_hash`, `target_selector` and `html_snippet` are what says that two
-- occurrences are one element (`_element_identity` in audit/web/issues.py), so
-- all three are here. That costs disk: about 370 MB beside those 7.1 GB.
CREATE INDEX idx_a11y_issue_list ON page_a11y_findings(
    scan_id, pipeline, rule_id, page_id, engine_outcome, status,
    target_hash, target_selector, html_snippet, revealed_by,
    screenshot_hash, before_screenshot_hash
);

-- 30,447 addresses took 5.3 s from the table, whose rows hold the page's saved
-- code, and 0.02 s from here (21 MB).
CREATE INDEX idx_pages_names ON pages(scan_id, url_normalized, title);
