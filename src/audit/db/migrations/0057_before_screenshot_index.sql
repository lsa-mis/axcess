-- 0057 — an index on the second picture of an occurrence.
--
-- The app asks for each screenshot by its hash, and `serve_blob` looks for an
-- occurrence that has it, as its screenshot or as its before picture. 0029
-- indexed the first column. 0035 added the second one without an index, and
-- SQLite can answer an OR from indexes only when each side has one. So every
-- screenshot read the occurrences of all saved reports again: 0.1 s each in a
-- database with 395,361 of them, and 1.2 s for a page with 24 (2026-12-23).
--
-- Partial, like 0029's: only the form error check saves a before picture, so
-- the index stays small and the other occurrences cost nothing to write.
CREATE INDEX idx_a11y_before_screenshot
    ON page_a11y_findings(before_screenshot_hash)
    WHERE before_screenshot_hash IS NOT NULL;
