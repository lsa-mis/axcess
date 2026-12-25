-- 0060 — the checks already done on a page that a scan has not finished yet.
--
-- A page is saved in the report when its whole visit is over. Until now a scan
-- that stopped before that, or a tab that crashed, threw away every check that was
-- done, and one that stopped later (while the AI model read the page) lost the
-- rest: "Continue scan" did not know that the page was not finished.
--
-- One row for each thing that is known of such a page (audit.crawler.page_progress):
-- a check's result, or a mark. The rows go when the page is finished, so a scan
-- that visited all its pages to the end has none.

CREATE TABLE page_progress (
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    url_normalized TEXT NOT NULL,
    part TEXT NOT NULL,
    payload BLOB NOT NULL,
    PRIMARY KEY (scan_id, url_normalized, part)
);
