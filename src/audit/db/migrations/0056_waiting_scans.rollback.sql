-- Roll back 0056. Waiting scans are kept in memory only again, and
-- quitting Axcess forgets them.
DROP INDEX idx_waiting_scans_continues_report;
DROP TABLE waiting_scans;
