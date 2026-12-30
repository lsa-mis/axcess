-- 0059 — an index that holds all that the Issues list reads of an occurrence.
--
-- Reports and Issues read every occurrence of a report. The rows lie between
-- the saved copies of the pages, so a large report was read from all over the
-- file: 869,672 occurrences on 30,447 pages took 19 to 28 s, 1 to 2 of them
-- work (2026-12-29, 7.1 GB database, 8 GB Mac). From this index, 0.8 s.
--
-- `target_hash`, `target_selector` and `html_snippet` are what says that two
-- occurrences are one element (`_element_identity` in audit/web/issues.py), so
-- all three are here. That costs disk: 350 MB of those 7.1 GB.
CREATE INDEX idx_a11y_issue_list ON page_a11y_findings(
    scan_id, pipeline, rule_id, page_id, engine_outcome, status,
    target_hash, target_selector, html_snippet, revealed_by
);
