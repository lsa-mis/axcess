-- 0055 — the sitemaps a scan's pages pointed to, and whether each was read.
--
-- A crawl looks for sitemaps where its pages point (a sitemap a page links
-- to, the folder a page names as its site's home), and reads them while it
-- crawls. Until now that list lived only in memory, so a run that ended
-- before reading them all (stopped, its sitemap caps or time limit reached,
-- Axcess closed) lost the rest, and Continue scan, which reads only the
-- sitemaps at the start, never came back to them (the developer, 2026-12-19:
-- "when doing continue scans, if sitemap is not scanned you need to scan
-- it"). Now each place is kept, and a continued run reads the ones not read.
--
--   kind     sitemap: a sitemap file a page links to;
--            home: a folder a page names as its site's home, where the
--            usual sitemap names are tried
--   read_at  when a run read it; NULL: not read yet
--
-- scans.sitemap_places_kept: 1 once the scan keeps this list. A report made
-- before kept none; its first continued run finds the places again in the
-- page code it saved (``orchestrator._recall_sitemap_places``).
CREATE TABLE crawl_sitemap_places (
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('sitemap', 'home')),
    read_at TIMESTAMP,
    PRIMARY KEY (scan_id, url)
);
ALTER TABLE scans ADD COLUMN sitemap_places_kept INTEGER NOT NULL DEFAULT 0;
