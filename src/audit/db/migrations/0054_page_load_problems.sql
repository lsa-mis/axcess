-- 0054 — why a page was not scanned, and when a page is tried again.
--
-- Until now a page that did not load was saved at once, as "Could not be
-- loaded" or with its error code, and never tried again: not in the scan,
-- not by Continue scan. A bot check (Cloudflare's "Just a moment...") was
-- saved as "HTTP 403", with nothing to say what stopped it.
--
--   jobs.not_before    a page waiting to be tried again is not taken
--                      before this time (``queue.try_later``); NULL: at once
--   pages.load_problem why the page was not scanned, when its error code
--                      alone cannot say: bot_check | sign_in | timed_out |
--                      connection_failed; NULL otherwise
--                      (``audit.crawler.load_problems``)
--   pages.bot_check    the service whose bot check stopped the page, when
--                      known: cloudflare | aws_waf | datadome | other
ALTER TABLE jobs ADD COLUMN not_before TIMESTAMP;
ALTER TABLE pages ADD COLUMN load_problem TEXT CHECK (
    load_problem IS NULL
    OR load_problem IN ('bot_check', 'sign_in', 'timed_out', 'connection_failed')
);
ALTER TABLE pages ADD COLUMN bot_check TEXT CHECK (
    bot_check IS NULL OR bot_check IN ('cloudflare', 'aws_waf', 'datadome', 'other')
);
