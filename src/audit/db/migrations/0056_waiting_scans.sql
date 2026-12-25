-- 0056 — scans waiting to start, kept when Axcess quits.
--
-- Since 2026-12-19 a scan started while another runs waits in line
-- (audit.web.scan_queue). The line lived in memory, so quitting Axcess
-- forgot it. The developer asked on 2026-12-22 for Axcess to keep it and
-- start the waiting scans when it opens again. The scan running when Axcess
-- quits is added too, first in line, and carries on when it opens (the
-- developer's choice, the same day), unless it needs a person to sign in.
--
-- A row is the person's choices, not the crawl's settings: those are built
-- from the choices when the scan's turn comes, with the server's settings
-- of that moment, as a scan started at once is. Never a password: a start
-- address's user:password@ is kept in memory only (review M5), and a row
-- that needs one (start_address_sign_in) is deleted when Axcess quits or
-- opens, because it cannot start without it.
--
--   added_at               when it was added, in UTC (ISO 8601)
--   address                the start page, without any user name or password
--   continues_report       the report Continue scan adds to; NULL for a new
--                          report. Deleting the report deletes the row.
--   start_address_sign_in  1 when the start address had a user name and
--                          password (in memory only)
--   carries_on             1 for the scan that was running when Axcess quit:
--                          it starts before every other waiting scan
--   choices_json           a new scan: {"form": ..., "start": ...}, New
--                          scan's choices (scan_settings.new_scan_form) and
--                          a wildcard address's start (start_address);
--                          Continue scan: {"request": ...}, its choices
--                          (continuing.ContinueScanRequest), without a user
--                          name or password
--
-- AUTOINCREMENT: a waiting scan's number is never used again, so cancelling
-- by a number read before a restart cannot reach another scan.
CREATE TABLE waiting_scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    added_at TEXT NOT NULL,
    address TEXT NOT NULL,
    continues_report INTEGER REFERENCES scans(id) ON DELETE CASCADE,
    start_address_sign_in INTEGER NOT NULL DEFAULT 0 CHECK (start_address_sign_in IN (0, 1)),
    carries_on INTEGER NOT NULL DEFAULT 0 CHECK (carries_on IN (0, 1)),
    choices_json TEXT NOT NULL CHECK (json_valid(choices_json))
);
CREATE UNIQUE INDEX idx_waiting_scans_continues_report
    ON waiting_scans(continues_report) WHERE continues_report IS NOT NULL;
