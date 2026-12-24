-- Rollback for 0057. It is only an index: nothing stored is lost, and each
-- screenshot is slow to find again.
DROP INDEX IF EXISTS idx_a11y_before_screenshot;
