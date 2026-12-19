-- Roll back 0054. Pages go back to showing only their error code, and a
-- page waiting to be tried again is taken at once.
ALTER TABLE pages DROP COLUMN bot_check;
ALTER TABLE pages DROP COLUMN load_problem;
ALTER TABLE jobs DROP COLUMN not_before;
