-- Rollback for 0059. They are only indexes: nothing stored is lost, and
-- Reports and the Issues list of a large report are slow again.
DROP INDEX IF EXISTS idx_pages_names;
DROP INDEX IF EXISTS idx_a11y_issue_list;
