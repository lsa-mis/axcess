-- 0056: a repeat says which confirmed problem it repeats, and a confirmed
-- problem can have a title.
--
-- Until now an answer of "Yes, but a repeat" said only that. When two
-- different problems of one issue type were confirmed, nobody could tell
-- which of them a repeat went with, so the LSA audit report could only give
-- one number for all of them. Four columns:
--
-- * repeat_of: for a decision of 'repeat', the review of the confirmed
--   problem it is the same as. NULL when a person did not say: every repeat
--   marked before this migration, and one saved without it (the axcess
--   command). Those still count as repeats, of no problem in particular.
--   It has a meaning with 'repeat' only. If the confirmed problem's review
--   goes, with its page or its occurrence, the repeats stay and name none.
-- * title: what a person calls a confirmed problem, for the drop-down and the
--   LSA audit report. '' means they gave it none: the element's own words
--   stand in for it, worked out when it is shown
--   (audit.element_words.element_title), so page text is never stored as a
--   person's.
-- * answer_id: which answer this is. Every answer gets a new one, also when it
--   says the same as the one before, and notes or a title change nothing here.
--   "Undo answer" takes back the answer it is for, and no newer one. '' for an
--   answer from before this migration.
-- * notes_with_answer: 1 when the notes were last saved with an answer, 0 when
--   on their own. "Undo answer" takes back only notes that came with it. Those
--   saved on their own since are newer, also when they say the same.
--
-- Number 0055 is left for a branch that is not merged yet.
ALTER TABLE occurrence_reviews
    ADD COLUMN title TEXT NOT NULL DEFAULT '' CHECK (length(title) <= 60);
ALTER TABLE occurrence_reviews
    ADD COLUMN repeat_of INTEGER REFERENCES occurrence_reviews(id) ON DELETE SET NULL;
ALTER TABLE occurrence_reviews ADD COLUMN answer_id TEXT NOT NULL DEFAULT '';
ALTER TABLE occurrence_reviews ADD COLUMN notes_with_answer INTEGER NOT NULL DEFAULT 0;

CREATE INDEX idx_occurrence_reviews_repeat_of
    ON occurrence_reviews(repeat_of) WHERE repeat_of IS NOT NULL;
