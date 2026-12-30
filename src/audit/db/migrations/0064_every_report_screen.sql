-- 0064: what the other screens of a large report read, close together.
--
-- 0029 saved SQLite's statistics once, on the database of that day. One had
-- 3,038 occurrences then, all of one report, and 1,070,947 now. SQLite still
-- took a report for a small thing, so for the occurrences of ONE page it read
-- those of the whole report: 21 to 55 s to open a page (2026-12-30, 8.1 GB
-- database, 8 GB Mac). Without statistics it plans as in a new database, which
-- is what tests/unit/test_hot_path_indexes.py checks.
DELETE FROM sqlite_stat1;

-- How the pages of a report loaded. The report's summary and Pages visited
-- count and list them, and read each page's row for it, with the saved copy.
CREATE INDEX idx_pages_loading ON pages(
    scan_id, status_code, load_problem, bot_check, render_mode, url_normalized, title
);

-- "Rule check issues by WCAG criterion" and "by rule" count every occurrence.
-- In the order by_sc() groups them (audit/web/a11y_queries.py).
CREATE INDEX idx_a11y_rollup ON page_a11y_findings(
    scan_id, pipeline, wcag_sc, wcag_level, rule_id, impact, help, help_url,
    page_id, status, engine_outcome
);
