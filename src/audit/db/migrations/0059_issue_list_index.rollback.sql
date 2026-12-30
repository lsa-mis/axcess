-- Rollback for 0059. It is only an index: nothing stored is lost, and the
-- Issues list of a large report is slow again.
DROP INDEX IF EXISTS idx_a11y_issue_list;
