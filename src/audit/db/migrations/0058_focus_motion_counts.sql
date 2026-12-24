-- 0058 — on how many pages the focus check and the motion check gave a result.
--
-- "What was checked" has a row for each of the two, so "nothing found" never
-- stands for "never ran". Before this the scan kept only what they found. A
-- page counts when the check finished on it, not when it was tried: a check
-- that failed on every page reads 0. The Motion and reading-order check has
-- two parts, and each has its count, because the reading order needs a local
-- model that can be off, or fail while the motion part works.
--
-- Older reports get zeros here. Their settings have no
-- "focus_visual_coverage_version", so they say "Not recorded", never 0.
ALTER TABLE scans ADD COLUMN focus_pages_checked INTEGER NOT NULL DEFAULT 0;
ALTER TABLE scans ADD COLUMN motion_pages_checked INTEGER NOT NULL DEFAULT 0;
ALTER TABLE scans ADD COLUMN reading_order_pages_checked INTEGER NOT NULL DEFAULT 0;
