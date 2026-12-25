-- 0053 — every run of a scan: when it ran, its limits, and how it ended.
--
-- Continue scan adds pages and documents to a report it already holds, and
-- since 2026-12-18 it can do so for any report that missed some (over its
-- limits, not reached before it was stopped), with limits the person
-- chooses for that run. The page and document limits already counted one
-- run, not the report (``CrawlSummary.pages_fetched`` starts at 0), so a
-- report continued once had two limits and showed only the last. This
-- table keeps each run, so "How this scan ran" can say what each one did.
--
-- One row per run, numbered from 1. The latest run's end is the scan's own
-- (``scans.status``, ``finished_at``, ``page_count``); an earlier run's end
-- is copied here when the next run starts, because the scan's row then
-- reads "running" again.
--
--   pages_at_start  pages the report held when the run began
--   max_pages       the run's page limit; NULL means no limit; 0 means the
--                   run visited no pages (documents only)
--   max_depth       the link depth limit the run used
--   max_documents   the run's document download limit; NULL means none
--   finished_at, ended, pages_at_end
--                   NULL while the run is the latest; then how it ended:
--                   all_found | page_limit | stopped | failed
CREATE TABLE scan_runs (
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    run INTEGER NOT NULL CHECK (run >= 1),
    started_at TIMESTAMP NOT NULL,
    pages_at_start INTEGER NOT NULL DEFAULT 0,
    max_pages INTEGER,
    max_depth INTEGER,
    max_documents INTEGER,
    finished_at TIMESTAMP,
    ended TEXT CHECK (
        ended IS NULL OR ended IN ('all_found', 'page_limit', 'stopped', 'failed')
    ),
    pages_at_end INTEGER,
    PRIMARY KEY (scan_id, run)
);

-- Every report so far had one run, or several recorded as one: its first.
INSERT INTO scan_runs (scan_id, run, started_at, pages_at_start, max_pages, max_depth, max_documents)
SELECT id,
       1,
       started_at,
       0,
       CASE WHEN json_valid(config_json) THEN json_extract(config_json, '$.max_pages') END,
       CASE WHEN json_valid(config_json) THEN json_extract(config_json, '$.max_depth') END,
       CASE WHEN json_valid(config_json) THEN json_extract(config_json, '$.max_documents') END
  FROM scans;
