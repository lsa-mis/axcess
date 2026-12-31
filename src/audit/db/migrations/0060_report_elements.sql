-- 0060: each element of a report once, and each issue type's pages.
--
-- A site's header fails on every page: 869,672 occurrences were 56,825
-- elements. Issues and Reports count elements, so they had to read every
-- occurrence to find them. These tables hold what they count. The triggers in
-- 0062 keep them right whoever writes an occurrence; 0061 fills them for the
-- reports there are.
--
-- An issue type here is one group of `a11y_queries.outcome_group`: `outcome` is
-- '' where that gives none.
CREATE TABLE report_issues (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    pipeline TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    -- The first occurrence by page address: a row's texts are what it says.
    first_url TEXT NOT NULL,
    first_finding_id INTEGER NOT NULL,
    -- 1 once an occurrence was deleted, or became another element. That is
    -- rare, and this issue type is then counted from its occurrences.
    recount INTEGER NOT NULL DEFAULT 0,
    UNIQUE (scan_id, pipeline, rule_id, outcome)
);

-- `finding_id` is the element's first occurrence (`_first_instances` in
-- audit/web/issues.py), and `status` and `revealed` are that one's.
CREATE TABLE report_elements (
    id INTEGER PRIMARY KEY,
    issue_id INTEGER NOT NULL REFERENCES report_issues(id) ON DELETE CASCADE,
    -- NULL for what never merges: a result about the whole page.
    target_hash TEXT,
    finding_id INTEGER NOT NULL UNIQUE,
    page_id INTEGER NOT NULL,
    page_url TEXT NOT NULL,
    status TEXT NOT NULL,
    revealed INTEGER NOT NULL
);
CREATE INDEX idx_report_elements_hash ON report_elements(issue_id, target_hash);
CREATE INDEX idx_report_elements_list
    ON report_elements(issue_id, page_url, finding_id, status, revealed);

-- On each page of an issue type: the elements first found there, and the
-- repeats of elements first found on another page.
CREATE TABLE report_issue_pages (
    issue_id INTEGER NOT NULL REFERENCES report_issues(id) ON DELETE CASCADE,
    page_id INTEGER NOT NULL,
    elements INTEGER NOT NULL,
    repeats INTEGER NOT NULL,
    PRIMARY KEY (issue_id, page_id)
) WITHOUT ROWID;
