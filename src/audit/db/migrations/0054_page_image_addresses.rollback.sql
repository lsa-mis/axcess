-- Rollback for 0054: every report shows the address in ``images`` again.
ALTER TABLE page_images DROP COLUMN src_url;
