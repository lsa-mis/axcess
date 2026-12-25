-- Roll back 0055. A continued run reads only the sitemaps at the start again.
ALTER TABLE scans DROP COLUMN sitemap_places_kept;
DROP TABLE crawl_sitemap_places;
