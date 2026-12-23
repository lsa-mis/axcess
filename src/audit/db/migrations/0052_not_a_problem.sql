-- 0052: a review can say "not a problem".
--
-- A person's choice about an element in the page inspector was one of three
-- (0033): not checked yet, 'report' and 'repeat'. A false alarm had no
-- answer, so it stayed "not checked yet" for good. The fourth:
--
-- * 'not_a_problem': checked, and it is fine. The Excel files leave it out.
--
-- The occurrence's status already had the same fact, 'false_positive', which
-- the interface calls "Not a problem". The two are kept as one
-- (audit.occurrence_reviews), so an occurrence that has that status today
-- gets the answer here, whatever it said before: the status needed a written
-- reason, and nothing marked "Not a problem" goes in those files. An image
-- has one status for all the pages it is on, so each place it is in gets it.
-- Protected reports keep no reviews, so theirs stay as they are.
--
-- SQLite cannot change a column's constraint in place, so the table is
-- rebuilt and every review kept. Its keys, cascades and indexes are as 0032
-- made them.
CREATE TABLE occurrence_reviews_0052 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    a11y_finding_id INTEGER REFERENCES page_a11y_findings(id) ON DELETE CASCADE,
    page_image_id INTEGER REFERENCES page_images(id) ON DELETE CASCADE,
    decision TEXT CHECK (decision IN ('report', 'repeat', 'not_a_problem')),
    notes TEXT NOT NULL DEFAULT '' CHECK (length(notes) <= 2000),
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((a11y_finding_id IS NULL) != (page_image_id IS NULL))
);

INSERT INTO occurrence_reviews_0052
    (id, scan_id, page_id, a11y_finding_id, page_image_id, decision, notes, updated_at)
SELECT id, scan_id, page_id, a11y_finding_id, page_image_id, decision, notes, updated_at
  FROM occurrence_reviews;

DROP TABLE occurrence_reviews;
ALTER TABLE occurrence_reviews_0052 RENAME TO occurrence_reviews;

CREATE UNIQUE INDEX idx_occurrence_reviews_a11y
    ON occurrence_reviews(a11y_finding_id) WHERE a11y_finding_id IS NOT NULL;
CREATE UNIQUE INDEX idx_occurrence_reviews_image
    ON occurrence_reviews(page_image_id) WHERE page_image_id IS NOT NULL;
CREATE INDEX idx_occurrence_reviews_page ON occurrence_reviews(scan_id, page_id);

INSERT INTO occurrence_reviews (scan_id, page_id, a11y_finding_id, decision)
SELECT a.scan_id, a.page_id, a.id, 'not_a_problem'
  FROM page_a11y_findings a
 WHERE a.status = 'false_positive'
   AND a.scan_id NOT IN (SELECT scan_id FROM protected_scans)
ON CONFLICT (a11y_finding_id) WHERE a11y_finding_id IS NOT NULL
DO UPDATE SET decision = excluded.decision;

INSERT INTO occurrence_reviews (scan_id, page_id, page_image_id, decision)
SELECT f.scan_id, pi.page_id, pi.id, 'not_a_problem'
  FROM findings f
  JOIN page_images pi ON pi.image_id = f.image_id
  JOIN pages p ON p.id = pi.page_id AND p.scan_id = f.scan_id
 WHERE f.status = 'false_positive'
   AND f.scan_id NOT IN (SELECT scan_id FROM protected_scans)
ON CONFLICT (page_image_id) WHERE page_image_id IS NOT NULL
DO UPDATE SET decision = excluded.decision;
