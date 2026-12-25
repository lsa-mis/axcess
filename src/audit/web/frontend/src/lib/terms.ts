import type {
  AiInstallState,
  AiInstallStep,
  AiTierId,
  AltCheckAllBlocked,
  AltCheckAllEndReason,
  AltVerdict,
  AltVerdictSource,
  AxeImpact,
  CheckMethod,
  DetectionPipeline,
  ExportFormat,
  FindingStatus,
  FoundLayer,
  ImageGroup,
  LinkedFileCheck,
  LinkedFileCheckedAs,
  LinkedFileReason,
  LinkedFileRefKind,
  LinkedFileStatus,
  LinkedFileType,
  ProtectedAiOffReason,
  ProtectedPageLeftOutReason,
  ReviewCounts,
  ReviewDecision,
  ReviewLane,
  RuleCheck,
  ScanEndReason,
  ScanStatus,
  StudyCheck,
  SuggestionAudience,
  SuggestionCheckOutcome,
  SuggestionErrorCode,
  SuggestionStatus,
} from "../api/types";
import type { ScanHold } from "./scanProgress";
import { isDesktopApp } from "../hooks/useSwipeNavigation";

/**
 * The words the interface uses for shared values, in one place.
 *
 * Every screen that shows a status, a "How sure" value, or a check reads its
 * label from here, so one thing always has one name (W3C COGA: consistent
 * terms). The stored values never change; only what people see and hear.
 * See docs/plain-language.md for the full list of terms.
 */

/** An occurrence's review status (one place on a page), as a short label for chips and tables. */
export const STATUS_LABEL: Record<FindingStatus, string> = {
  new: "New",
  reviewing: "Reviewing",
  in_progress: "In progress",
  remediated: "Fixed",
  accepted_risk: "Accepted risk",
  false_positive: "Not a problem",
};

/**
 * What each status means, for the hover hint on its chip. A status is a
 * person's decision; Axcess checks none of them, so "Fixed" says so.
 */
export const STATUS_HELP: Record<FindingStatus, string> = {
  new: "No one has set a status for it in this report yet.",
  reviewing: "Someone is checking whether it is a real problem.",
  in_progress: "Someone confirmed it is a real problem, and a fix is planned or under way.",
  remediated: "Someone marked it as fixed. Axcess does not check this: scan again to see if it is still found.",
  accepted_risk: "A known problem that your team chose not to fix for now.",
  false_positive: "Someone checked it and found it is not a real problem (a false positive).",
};

/** What a good reason says, for each status that needs one (StatusReasonDialog). */
export const STATUS_REASON_HINT: Partial<Record<FindingStatus, string>> = {
  in_progress: "Say how you know it is a real problem, and what the plan is.",
  remediated: "Say what was changed, and how you checked it.",
  accepted_risk: "Say why your team chose not to fix it for now.",
  false_positive: "Say what you checked, and why it is not a real problem.",
};

/** The same statuses as choices, where the longer form helps the decision. */
export const STATUS_OPTION_LABEL: Record<FindingStatus, string> = {
  ...STATUS_LABEL,
  false_positive: "Not a problem (false positive)",
};

/**
 * The three "How sure" values, as the Issues table's "How sure" column names
 * them: how sure Axcess is that an issue type is a real problem. (They were
 * once called the three types of issue; "type" is not used for them now.)
 *
 * "Mostly sure" and "Not sure" are opposites in short, common words, so the
 * two cannot be read as the same thing (SC 3.1.5 Reading Level, Level AAA).
 * Rejected: "Barrier" and "Needs review" (a column called "Type", jargon,
 * and no "who reviews"); "Likely problem" and "Possible problem" (both mean
 * "maybe", and readers could not tell them apart); "Fairly certain" and
 * "Pretty certain" (longer words, and "fairly" and "pretty" have other
 * meanings that trip up translation). Not "Very sure" or "Sure": a fixed
 * rule can still be wrong about a page, so each one is still checked on the
 * page (docs/glossary.md, "Zero false positive goal"), and "Very sure"
 * invites skipping that check. "For information", not
 * "Not a problem": that is already the false positive status above, and one
 * phrase names one thing (W3C COGA "Making Content Usable",
 * https://www.w3.org/TR/coga-usable/: use the same word for the same thing;
 * docs/plain-language.md). The full reasoning is in docs/plain-language.md,
 * "Why Mostly sure, Not sure, and For information".
 *
 * "Measured" (2026-11-10) is the level between Mostly sure and Not sure: a
 * browser check measured the page and no AI model judged it. The word says
 * what happened, not how likely the problem is, so it cannot be confused
 * with the two "sure" words. Rejected: "Likely", which the pair "Likely
 * problem" / "Possible problem" above already showed readers cannot rank
 * against "Mostly sure"; and "Sure" for the rule checks with "Mostly sure"
 * here, which claims more than a rule check can show (the developer chose
 * to keep "Mostly sure" on top). A Measured row still says "check before
 * you report" wherever it is shown (REVIEW_LANE_HELP in labels.ts).
 */
export const REVIEW_TYPE_LABEL: Record<ReviewLane, string> = {
  likely_barrier: "Mostly sure",
  measured: "Measured",
  expert_review: "Not sure",
  informational: "For information",
};

/**
 * The Documents tab's three "How sure" values: how sure Axcess is that a
 * linked file (a PDF, Word, Excel or Google file) has accessibility
 * problems.
 *
 * The first two are the same words as the Issues table's (REVIEW_TYPE_LABEL)
 * because they mean the same thing: "Mostly sure" is a machine check that
 * proves a problem, "Not sure" needs a person. One word for one thing (W3C
 * COGA "Making Content Usable", https://www.w3.org/TR/coga-usable/,
 * paraphrased: use the same word for the same thing). The third differs on
 * purpose: Issues' "For information" is a result, and here Axcess has no
 * result at all, so the words say that. There is no "Accessible" value: a
 * machine check cannot prove a file is accessible (AGENTS.md, Interface
 * language rule 4).
 */
export const LINKED_FILE_STATUS_LABEL: Record<LinkedFileStatus, string> = {
  mostly_sure: "Mostly sure",
  not_sure: "Not sure",
  could_not_check: "Could not check",
};

/**
 * Each value finished as a sentence about the file, for the summary numbers
 * on the Documents tab, where the value stands without its column's
 * question ("Accessibility problems?"): "Mostly sure" / "it has
 * accessibility problems". Each phrase fits its value's grammar, so the
 * pair reads as one plain statement.
 */
export const LINKED_FILE_STATUS_NOTE: Record<LinkedFileStatus, string> = {
  mostly_sure: "it has accessibility problems",
  not_sure: "if it has accessibility problems",
  could_not_check: "for accessibility problems",
};

/** What each value means, in one sentence: the hover hint and the page's key. */
export const LINKED_FILE_STATUS_HELP: Record<LinkedFileStatus, string> = {
  mostly_sure: "A machine check found a problem that makes the file hard or impossible to use with a screen reader.",
  // "found no problem that…" rather than "passed the machine checks" since
  // 2026-11-17: a Word or PowerPoint file can be Not sure and still show
  // possible problems (office_check.COUNTED), which it did not "pass".
  not_sure:
    "The machine checks found no problem that makes the file hard to use with a screen reader. A person must still check it: the reading order, the image descriptions (alt text) and the table headers.",
  could_not_check: "Axcess could not check the file. The row says why.",
};

/** The Documents tab's Type filter groups: one per program, every format of it together. */
export type LinkedFileKind = "pdf" | "word" | "excel" | "powerpoint" | "opendocument" | "rtf" | "google";

/**
 * Each Type filter group's name. The program's plain name, without the
 * extensions the table's Type column adds (a filter for "Word" takes both
 * .docx and .doc). Google's four kinds of file are one group: Axcess cannot
 * check any of them, for the same reason.
 */
export const LINKED_FILE_KIND_LABEL: Record<LinkedFileKind, string> = {
  pdf: "PDF",
  word: "Word",
  excel: "Excel",
  powerpoint: "PowerPoint",
  opendocument: "OpenDocument",
  rtf: "Rich Text Format (RTF)",
  google: "Google Docs, Sheets, Slides and Drive",
};

/** A linked file's type: the plain name first, the file extension after. */
export const LINKED_FILE_TYPE_LABEL: Record<LinkedFileType, string> = {
  pdf: "PDF",
  docx: "Word (.docx)",
  doc: "Word, old format (.doc)",
  pptx: "PowerPoint (.pptx)",
  ppt: "PowerPoint, old format (.ppt)",
  xlsx: "Excel (.xlsx)",
  xls: "Excel, old format (.xls)",
  odt: "OpenDocument text (.odt)",
  odp: "OpenDocument slides (.odp)",
  ods: "OpenDocument spreadsheet (.ods)",
  rtf: "Rich Text Format (.rtf)",
  google_doc: "Google Docs",
  google_sheet: "Google Sheets",
  google_slides: "Google Slides",
  google_drive: "Google Drive file",
};

/**
 * The type a check read a file as, in the words of LINKED_FILE_TYPE_LABEL,
 * for "Checked as the Word (.docx) file that Google exports".
 */
export const LINKED_FILE_CHECKED_AS_LABEL: Record<LinkedFileCheckedAs, string> = {
  pdf: "PDF",
  docx: "Word (.docx)",
  pptx: "PowerPoint (.pptx)",
};

/**
 * Why a file could not be checked. Two groups read differently on purpose,
 * as the developer asked: "does not check this file type yet" (a later
 * version may) and "cannot check" (no machine check can read it). A
 * reason that names a server answer gets its status code added by
 * ``linkedFileReasonText``.
 */
export const LINKED_FILE_REASON_TEXT: Record<LinkedFileReason, string> = {
  type_not_checked_yet:
    "Axcess does not check this file type yet. It checks PDF, Word (.docx) and PowerPoint (.pptx) files.",
  old_format:
    "Axcess cannot check this file type. Old Office files (.doc, .xls, .ppt) do not store the structure that a check needs.",
  // Drive files are downloaded since 2026-11-16, Docs and Slides since
  // 2026-11-17 (linked_files/google.py). Sheets are not: Google's
  // robots.txt does not allow /spreadsheets. A Doc or deck gets this reason
  // only when its address has no export (a copy published to the web);
  // linkedFileReasonText words that case.
  google_file: "Axcess does not check Google Sheets. Google asks scanners not to download them.",
  broken_link: "Broken link: the file could not be downloaded.",
  http_error: "Broken link: the site answered with an error",
  password: "The file needs a password to open.",
  too_large: "The file is larger than 10 MB, the most Axcess downloads.",
  timed_out: "Downloading or checking the file took too long.",
  // For a link to any other type, linkedFileReasonText says "a file Axcess
  // can check" (the key's name predates the Word and PowerPoint check).
  not_a_pdf: "The link did not lead to a PDF file. The site sent something else, such as a web page.",
  damaged: "Axcess could not read the file. It may be damaged.",
  // Says what to do, not only why (the developer's request, 2026-11-16):
  // Google asks scanners not to download any Drive file this way, so this
  // is the row every Drive file gets in a scan that follows robots.txt.
  robots:
    "Not checked, because the scan followed robots.txt: the file’s site asks scanners not to download it. To check it, scan again with “Ignore the site’s robots.txt rules” turned on.",
  // Two causes share this reason: an address the scan was set to skip, and
  // one on a private network, which a scan of a public site never loads.
  blocked:
    "Not downloaded: the scan's settings say not to visit this address, or the address is on a private network.",
  // The limit is New scan's "Maximum documents to download" (2026-12-18),
  // so the way to check the file is named, as robots.txt's is above. Since
  // the same day Continue scan, under "Could not check" on the Documents
  // tab, checks it in this report; a report made with a sign-in cannot be
  // continued, so scanning again is still named.
  limit:
    "Not downloaded: the scan had already downloaded as many documents as it was set to. To check it in this report, use Continue scan on the Documents tab. Or scan again with a higher “Maximum documents to download”, or with “Download every document it finds” turned on.",
  // True however the scan ended (2026-11-17): a file is left "not checked"
  // when the scan stops first, and also when its check fails, which a
  // completed scan's report had wrongly called a stop.
  not_checked: "Axcess did not finish checking this file. The scan stopped first, or the check ran into an error.",
};

/**
 * Whether Google exports the Doc or Slides deck at ``url`` as a file: the
 * same address rule as the server's ``export_address``
 * (linked_files/google.py). A copy published to the web
 * (``/document/d/e/…/pub``) has no export.
 */
function googleExportable(url: string): boolean {
  let path: string;
  try {
    path = new URL(url).pathname;
  } catch {
    return false;
  }
  return /\/(document|presentation)\/(?:u\/\d+\/)?d\/[A-Za-z0-9_-]{10,}(?:\/|$)/.test(path);
}

/**
 * The reason in words, with the server's status code where there is one.
 * ``fileType`` words the reasons that depend on what the link named, and
 * ``url`` the one that depends on the address.
 */
export function linkedFileReasonText(
  reason: LinkedFileReason,
  httpStatus: number | null,
  fileType?: LinkedFileType,
  url?: string,
): string {
  if (reason === "not_a_pdf" && fileType && fileType !== "pdf") {
    return "The link did not lead to a file Axcess can check. The site sent something else, such as a web page.";
  }
  if (reason === "google_file" && (fileType === "google_doc" || fileType === "google_slides")) {
    // Today a Doc or deck gets this reason only when it has no export. A
    // report started before 2026-11-18 gave it to every Doc and deck, so
    // for an address that does export, the true reason is the report's age
    // (report #71, 2026-11-20, said "published to the web" of 53 ordinary
    // Docs).
    if (url && googleExportable(url)) {
      return "Not checked: Axcess did not check Google Docs and Slides when this report was made. Scan again to check this file.";
    }
    return "Axcess cannot download this Google file. A copy published to the web has no file to download.";
  }
  // 401 and 403 are not broken links: the file is there, for people who
  // may open it (a Google Drive file shared only with signed-in accounts
  // redirects to Google's sign-in page, which Axcess reports as 401).
  if (reason === "http_error" && (httpStatus === 401 || httpStatus === 403)) {
    // A Google file that sent Google's sign-in page (401) is checked by a
    // run signed in to Google (2026-12-19; linked_files.count_needing_google
    // on the server), so the way to check it is named, as for the limit.
    const google = httpStatus === 401 && (fileType === "google_doc" || fileType === "google_slides" || fileType === "google_drive");
    return `The file needs a sign-in. Only people with access can open it (HTTP ${httpStatus}).${
      google
        ? " To check it, use Continue scan on the Documents tab with “Sign in to Google for Google files” turned on, or scan again with it on."
        : ""
    }`;
  }
  if (reason === "http_error") {
    return `${LINKED_FILE_REASON_TEXT.http_error}${httpStatus != null ? ` (HTTP ${httpStatus})` : ""}.`;
  }
  return LINKED_FILE_REASON_TEXT[reason];
}

/**
 * The checks a file can fail, in the server's words (FailedCheck in
 * audit/linked_files/formats.py). Which ones ran on a file is the row's
 * ``checks_run``, in the server's order (pdf_check.ALL_CHECKS for a PDF, of
 * which a PDF lists only those that applied to it,
 * office_check.WORD_CHECKS and SLIDES_CHECKS for Word and PowerPoint), so
 * the document page lists exactly the checks that apply to that file type;
 * this file only names them. "Document title", "Language" and "Alt text for
 * images" are one check for every type: the same fact gets the same words (W3C COGA, "Making
 * Content Usable", https://www.w3.org/TR/coga-usable/, paraphrased: the
 * same word for the same thing).
 */

/**
 * A failed check, as a short name for the Documents table's "What Axcess
 * found" column: a few words, so a column of hundreds of files can be
 * scanned. Why each one matters is on the document's own page
 * (LINKED_FILE_CHECK_WHY). Until 2026-11-14 the cell held name and reason
 * in one sentence ("Not tagged: a screen reader cannot tell…"), which was
 * hard to scan in a narrow column (the developer's choice).
 * "Images without alt text" is the Images tab's own group name
 * (docs/plain-language.md), so one problem has one name across the report.
 */
export const LINKED_FILE_CHECK_PROBLEM: Record<LinkedFileCheck, string> = {
  not_tagged: "Not tagged",
  no_text: "No text a screen reader can read",
  blocks_assistive_tech: "Security settings block screen readers",
  field_no_name: "Form fields without a name",
  link_no_description: "Links without link text",
  formula_no_description: "Formulas without alt text",
  table_cells_misplaced: "Table cells under the wrong heading",
  table_uneven_rows: "Tables with rows of different lengths",
  untagged_text: "Text a screen reader skips",
  no_title: "No document title",
  no_language: "No language set",
  no_alt_text: "Images without alt text",
  table_no_header: "Tables without a header row",
  slide_no_title: "Slides without a title",
  no_headings: "No headings",
  skipped_heading_level: "Heading levels skipped",
  unclear_link_text: "Links that do not say where they go",
};

/** What each check looks at, for the "Check" column on a document's page. */
export const LINKED_FILE_CHECK_NAME: Record<LinkedFileCheck, string> = {
  not_tagged: "Tags",
  no_text: "Text a screen reader can read",
  blocks_assistive_tech: "Security settings",
  field_no_name: "Form field names",
  link_no_description: "Link text",
  formula_no_description: "Alt text for formulas",
  table_cells_misplaced: "Table headings",
  table_uneven_rows: "Table rows",
  untagged_text: "Text outside the tags",
  no_title: "Document title",
  no_language: "Language",
  no_alt_text: "Alt text for images",
  table_no_header: "Table header rows",
  slide_no_title: "Slide titles",
  no_headings: "Headings",
  skipped_heading_level: "Heading levels",
  unclear_link_text: "Link text",
};

/**
 * Why each check matters to a reader, in one sentence or two, for a
 * document's page. A Word or PowerPoint check says what it looks at where
 * the name alone could mislead (which images, which headings, how long a
 * document), so a reader knows what "No problem found" covers. Each is
 * true to office_check.py; change them together. Since 2026-11-20 (the
 * developer's two tiers) "Table header rows" and "Headings" find only
 * possible problems, so their sentences end by saying what a person must
 * check, as the result beside them says "Possible problem".
 */
export const LINKED_FILE_CHECK_WHY: Record<LinkedFileCheck, string> = {
  not_tagged: "Tags mark the headings, lists and tables, so a screen reader can tell them apart.",
  no_text:
    "A file whose pages are only pictures, as in a scan, has no text a screen reader can read. Axcess looks at the first 50 pages.",
  blocks_assistive_tech: "Some security settings stop screen readers from reading the file.",
  field_no_name:
    'A screen reader says each form field\'s name, so people know what to fill in. A name a script left behind, such as "undefined", counts as no name.',
  link_no_description:
    'With no text inside a link, a screen reader can only say "link", not where it goes.',
  formula_no_description:
    "A screen reader cannot read math drawn on the page. Alt text says the formula in words. Axcess does not judge whether it says the formula correctly.",
  table_cells_misplaced:
    "A cell sits under one column on the page but is tagged in another, often a heading that covers several columns but is tagged as one cell. A screen reader reads it, and often the cells after it, under the wrong heading.",
  table_uneven_rows:
    "Some rows have fewer or more cells than the others, such as a label across the table tagged as one cell. It breaks the rules for tables, but Axcess did not see any cell sit under the wrong heading.",
  untagged_text:
    "A screen reader that follows the tags skips text that is not tagged. Axcess does not count text at the very top or bottom of a page, where headers and footers go.",
  no_title: "A title tells people which file they have open.",
  no_language: "The language tells a screen reader which voice to read the file in.",
  no_alt_text:
    'Alt text is the text a screen reader reads aloud for an image. Every picture, chart and diagram needs it, unless it is marked as decorative; without it, people hear only "graphic". Axcess does not judge whether alt text is good, or whether an image not marked as decorative is only decoration. In a Word or PowerPoint file, alt text of only spaces or marks, such as quote marks, counts as none.',
  table_no_header:
    "A header row lets a screen reader say which column each cell is in. Axcess lists tables that are a plain grid of at least 2 rows and 2 columns. A person must check whether the table holds data: a table that only lays out a form or a page needs no header row. A person must also check tables with merged cells.",
  slide_no_title: "Slide titles let a screen reader user find a slide and know where they are.",
  no_headings:
    "Headings let a screen reader user jump between the parts of a document. In a Word document that uses no heading style, Axcess lists a bold line that is a paragraph of its own and one sentence or less. A person must check whether it is a heading.",
  skipped_heading_level:
    "Headings that skip a level, such as Heading 1 then Heading 3, make the outline harder to follow.",
  unclear_link_text:
    "Screen reader users often list a file's links. Words such as “click here”, or a whole web address, do not say where a link goes.",
};

/** How a page shows a file other than by a plain link. A plain link needs no note. */
export const LINKED_FILE_REF_LABEL: Record<Exclude<LinkedFileRefKind, "link" | "revealed_link">, string> = {
  iframe: "Shown inside the page (in a frame)",
  object: "Shown inside the page (as an object)",
  embed: "Shown inside the page (embedded)",
};

/**
 * An issue type's impact rating, in the glossary's words ("Impact"), not axe's
 * raw lower-case values.
 */
export const IMPACT_LABEL: Record<AxeImpact, string> = {
  critical: "Critical",
  serious: "Serious",
  moderate: "Moderate",
  minor: "Minor",
};

/** Each check by its interface name, with the tool in parentheses where it helps. */
export const CHECK_LABEL: Record<DetectionPipeline, string> = {
  axe: "Rule check (axe)",
  alfa: "Rule check (Alfa)",
  keyboard: "Keyboard check",
  responsive: "Zoom and layout check",
  focus: "Focus check",
  visual: "Motion and reading-order check",
  forms: "Form error check",
  markup: "Page code check",
  semantic: "AI review",
  image: "Image text check",
  protected_image: "Image text check",
};

/** The heading over what a hosted sign-in scan could not check (`leftOutLines` in labels.ts). */
export const LEFT_OUT_TITLE = "What this scan could not check";

/**
 * Why a hosted sign-in scan could not check a page. Each reads the same after
 * a count and on its own, for one page and for many: "1 too large", "3 pages
 * could not be checked: too large."
 */
export const PAGE_LEFT_OUT_REASON: Record<ProtectedPageLeftOutReason, string> = {
  rendered_content_too_large: "too large",
  page_stopped_answering: "crashed or stopped answering",
  error_status: "answered with an error",
  not_html: "opened a file instead of a web page",
};

/** Why the image text check of a hosted sign-in scan had no AI help. */
export const AI_OFF_REASON: Record<ProtectedAiOffReason, string> = {
  socket_unavailable: "the helper app found no private AI service on its computer",
  loopback_required: "the helper app uses only an AI service on its own computer",
};

/**
 * What the page inspector can open above the page, by its key there
 * (routes/Inspector.tsx): the words on its buttons, and in Settings on the
 * choice of the one that is open first.
 */
export const INSPECTOR_DRAWER_LABEL = {
  guidance: "Issue guidance",
  evidence: "Scan evidence",
  ai: "AI analysis assistant",
  review: "Manual review",
  element: "Element information",
} as const;

/**
 * What a person can answer to "Is this a real problem?", about an element in
 * the page inspector (ElementReview). With no answer it is "not checked yet".
 * Which elements are repeats is the person's call.
 *
 * Each starts with yes or no, the answer to the question, so its first word is
 * enough to choose by: the developer asked for this to be clear to any user
 * (2026-12-23). "Confirm" is the developer's word, chosen from three
 * (2026-12-22): the app already says that a person must confirm a Not sure
 * result (PRIORITY_HELP). "Not a problem" is the status's own name
 * (STATUS_LABEL), because the two are one fact: each sets the other
 * (`src/audit/occurrence_reviews.py`). One thing keeps one name (W3C COGA,
 * "Making Content Usable", paraphrased: use the same words for the same thing,
 * https://www.w3.org/TR/coga-usable/). Rejected: "a problem to report", which
 * could be read as still to do.
 */
export const REVIEW_ANSWER_LABEL: Record<ReviewDecision, string> = {
  report: "Yes, confirm it",
  repeat: "Yes, but a repeat",
  not_a_problem: "No, not a problem",
};

/** The "repeat" answer with the confirmed problem it is the same as: "Yes, but
 *  a repeat of “Partners”" (ProblemMenu). Until 2026-12-23 a repeat did not
 *  say of what, and such an old one still reads as the label above. */
export const REVIEW_REPEAT_OF = `${REVIEW_ANSWER_LABEL.repeat} of`;

/** What an element was answered as, in "Saved element 3 as confirmed." The
 *  `axcess` command says it with the same words (REVIEW_DECISION_LABEL in
 *  src/audit/labels.py). */
export const REVIEW_SAVED_AS: Record<ReviewDecision, string> = {
  report: "confirmed",
  repeat: "a repeat",
  not_a_problem: "not a problem",
};

/** What each answer means for the Excel files, as its button's hint. */
export const REVIEW_ANSWER_HELP: Record<ReviewDecision, string> = {
  report: "You looked at it, and it is a real problem. The Excel files list only these, with their issue notes.",
  repeat:
    "A real problem, but the same as one already confirmed, such as the same menu on another page. The Excel files do not list it. The LSA audit report counts it with the problem that it repeats.",
  not_a_problem: "You looked at it, and it is fine. The Excel files leave it out.",
};

/**
 * How many elements a person has answered for, and how many are left: "3
 * checked, 16 to check". It stands beside the question in the inspector's
 * "Manual review" drawer, and ends the message after a save. "Checked" is the
 * word an issue's pages table uses for the same count ("Checked by a person").
 * A count of nothing is left out, so it never says "0 to check": "All 19
 * checked" says the same and that the page is done. Not with ``more``: page
 * states that are still being read, or that are not counted.
 */
export function reviewCountText(checked: number, total: number, more = false): string {
  const left = total - checked;
  const all = left === 0 && total > 1 && !more ? "All " : "";
  return [
    checked > 0 && `${all}${checked.toLocaleString()} checked`,
    left > 0 && `${left.toLocaleString()} to check`,
  ]
    .filter(Boolean)
    .join(", ");
}

/**
 * A rule check by its tool's name alone, for a column already headed "Rule
 * check" (Reports), where "Rule check (axe)" would say "rule check" twice.
 * Elsewhere the full name in CHECK_LABEL is used.
 */
export const RULE_CHECK_TOOL: Record<RuleCheck, string> = {
  axe: "axe",
  alfa: "Alfa",
};

/** The rule checks a scan ran, in words: "axe", "axe and Alfa", "None". */
export function ruleChecksText(checks: readonly RuleCheck[]): string {
  return checks.length === 0 ? "None" : checks.map((check) => RULE_CHECK_TOOL[check]).join(" and ");
}

/**
 * The Export panel's files, by name. Each name says whose form it is, so the
 * two Excel files are told apart by the team each is for, and, in
 * parentheses, its format.
 *
 * The LSA audit report (format key `xlsx`) replaced the "Issue types with
 * fixes" workbook on 2026-12-21, at the developer's request. The
 * `exports/lsa_report.py` module and `audit.labels.LSA_REPORT` hold the
 * same name.
 */
export const EXPORT_FORMAT_LABEL: Record<ExportFormat, string> = {
  xlsx: "LSA audit report (Excel)",
  its: "ITS technical review (Excel)",
};

/** One line under each Export panel file: what it is for. */
export const EXPORT_FORMAT_HINT: Record<ExportFormat, string> = {
  // LSA is spelled out, as ITS is below (SC 3.1.4 Abbreviations, Level
  // AAA). The file has a sheet for an AI agent and follows the Remove
  // private details box, so the hint says to turn the box on before the
  // file goes to one: an agent sends what it reads to the service that runs
  // it (AGENTS.md, Interface language rule 4: never drop a privacy fact).
  // "Turn on" is the verb the New scan form uses for its settings.
  // "With only the problems a person confirmed": each file's own line says
  // it, because a reader who expects every issue would take a short form for
  // a broken export (rule 4 again).
  xlsx: "The University of Michigan College of Literature, Science, and the Arts (LSA) audit report form, with only the problems a person confirmed. It has one row for each issue type, with how to fix it, and a sheet for an AI agent. Turn on Remove private details (redact) before you give it to an AI agent.",
  its: "The University of Michigan Information and Technology Services (ITS) Accessibility Team's form, with only the problems a person confirmed",
};

/**
 * What the Export panel's files will hold, said under the report's name
 * before anyone downloads one. They list only the occurrences a person
 * confirmed as problems (the developer's decision, 2026-12-21), so
 * the sentence counts those, then what is left out: a review half done must
 * not pass for a finished one (AGENTS.md, Interface language rule 4). An
 * occurrence that is not a problem is not counted here, as it is not in the
 * files (the developer's rule, 2026-12-23).
 *
 * The number is what a person confirmed, not what each file lists (AGENTS.md,
 * Interface language rule 5: accurate to the code). Rejected: "Both files
 * list only the 1 occurrence…". Once that one is Fixed, the LSA audit report
 * lists none (EXPORT_SCOPE_NOTE). "Nothing else" is true of both files.
 *
 * With nothing to report, it says the files will be empty, what is left out
 * all the same, and how to confirm a problem, in the names the screens use
 * (docs/plain-language.md rule 9: messages say what happened and what to do).
 * Once every occurrence is checked, nothing is left to do, so it says only
 * what the files will hold.
 * Without the counts (a server started before they existed), it still says
 * what the files hold.
 */
export function exportReviewText(review: ReviewCounts | undefined): string {
  if (!review) return "Both files list only the problems a person confirmed.";
  const { to_report, repeats, not_checked } = review;
  const counts = [
    repeats > 0 && `${repeats.toLocaleString()} ${repeats === 1 ? "repeat" : "repeats"}`,
    not_checked > 0 && `${not_checked.toLocaleString()} not checked yet`,
  ].filter(Boolean);
  const leftOut = counts.length > 0 ? ` Left out: ${counts.join(" and ")}.` : "";
  if (to_report === 0) {
    return not_checked > 0
      ? `No problem is confirmed yet, so both files will list no issues.${leftOut} To confirm one, open an issue type, open one of its pages, then choose “Yes, confirm it” under Manual review.`
      : `No problem was confirmed, so both files will list no issues.${leftOut}`;
  }
  return (
    (to_report === 1
      ? "A person confirmed 1 occurrence as a problem."
      : `A person confirmed ${to_report.toLocaleString()} occurrences as problems.`) +
    ` Both files list nothing else.${leftOut}`
  );
}

/**
 * What the panel's own counts do not say: the table's filters change nothing,
 * and the two files differ on closed occurrences. The LSA audit report leaves
 * an issue type out once everything to report in it is Fixed or Accepted risk;
 * its "About this file" sheet gives the exact counts. The ITS technical review
 * lists every element to report, whatever its status.
 */
export const EXPORT_SCOPE_NOTE =
  "The table's filters do not change the files. The LSA audit report lists open issue types only. Its About this file sheet says what it left out.";

/**
 * The limits when "Remove private details" is ticked, for both files. It
 * keeps each fact of the notice written into the files (AGENTS.md, Interface
 * language rule 4), including one added in PR #58 review: the files keep
 * element locators whole, so a locator that quotes a value from the page
 * still shows it. "Pictures", not "screenshots": the LSA audit report shows
 * small copies of the site's images, and a redacted copy has none.
 */
export const REDACTION_LIMITS =
  "Removing private details is best effort. It can miss names and other private text, and it does not change text inside images, so pictures are left out. The files keep element locators (CSS selectors) whole, so they still find the element, even when one quotes a value from the page. The links back to Axcess open the full report. Check each file before you share it.";

/**
 * How a scan ended, said as what happened to its coverage, for the report's
 * "Pages visited" line and "How this scan ran". This replaces calling a
 * stopped scan a "partial report": a scan stopped after 100 pages covers more
 * than one that completed at a 10-page limit, so the words say what the scan
 * did, and the numbers beside them say how far it got.
 *
 * "Stopped" cannot say who stopped it: the status is the same when someone
 * pressed Stop and when Axcess closed while the scan ran, so the words do not
 * claim either.
 */
export const SCAN_END_LABEL: Record<ScanEndReason, string> = {
  running: "Still scanning",
  // Not "Visited every page it found" (merged 2026-11-30): pages found
  // now include pages past the link depth and blocked pages, which a scan
  // that finished still did not visit (Interface language rule 5).
  all_found: "Visited every page it was allowed to",
  page_limit: "Stopped at its page limit",
  stopped: "Stopped before the scan finished",
  failed: "Failed before the scan finished",
};

/**
 * Whether a scan has a report to open: it completed, or it ended with pages
 * saved, however it ended (a running scan's stored page count stays 0 until
 * it ends). The server uses the same rule (sites.py, comparison.py).
 */
export function isReport(scan: { status: ScanStatus; page_count: number }): boolean {
  return scan.status === "completed" || scan.page_count > 0;
}

/** A scan's progress, for status badges. */
export const SCAN_STATUS_LABEL: Record<ScanStatus, string> = {
  running: "Scanning",
  completed: "Complete",
  failed: "Failed",
  interrupted: "Stopped",
};

/**
 * An interrupted scan that can be continued: Axcess closed mid-scan and
 * the addresses still to visit are waiting (audit/web/continuing.py). A
 * scan a person stopped has none waiting and stays "Stopped". Two labels
 * because the two mean different things to the reader: one can be carried
 * on with Continue scan, the other is over (the developer's decision,
 * 2026-11-20).
 */
export const SCAN_NOT_FINISHED_LABEL = "Not finished";

/**
 * A running scan held because its site stopped answering, which usually
 * means the internet connection was lost (audit/crawler/connection.py). It
 * goes on by itself when the site answers again, so it is still running,
 * but "Scanning" would say it is moving when nothing is. "Connection", not
 * "internet": the scan checks that the site answers, and a site that is
 * down looks the same from here. Mirrors `SCAN_WAITING_LABEL` in
 * src/audit/labels.py (the `axcess` command's words).
 */
export const SCAN_WAITING_LABEL = "Waiting for connection";

/**
 * The status of a running scan held at a bot check until a person passes it
 * in the scan's browser window (audit/crawler/bot_check_pause.py). "For you",
 * because this one wait does not end by itself: the badge says someone has to
 * act, and the scan's page says what to do. Rejected: "Bot check", which
 * names the cause and not that anything is asked. Mirrors
 * `SCAN_BOT_CHECK_LABEL` in src/audit/labels.py.
 */
export const SCAN_BOT_CHECK_LABEL = "Waiting for you";

/**
 * A scan's status in words, telling "Not finished" from "Stopped", and
 * the two waits from "Scanning".
 */
export function scanStatusLabel(status: ScanStatus, canContinue?: boolean, hold?: ScanHold): string {
  if (status === "interrupted" && canContinue) return SCAN_NOT_FINISHED_LABEL;
  if (status === "running" && hold) return hold === "bot_check" ? SCAN_BOT_CHECK_LABEL : SCAN_WAITING_LABEL;
  return SCAN_STATUS_LABEL[status] ?? status;
}

/**
 * The Images tab's groups (routes/Images.tsx). Each is a question asked of
 * the report's images, so an image can be in two: "Images with text" and
 * one of the other two.
 */
export const IMAGE_GROUP_LABEL: Record<ImageGroup, string> = {
  with_text: "Images with text",
  missing_alt: "Images without alt text",
  with_alt: "Images with alt text",
};

/**
 * One verdict on an image's alt text (the text a screen reader reads for
 * an image). "Needs alt text" and "Needs better alt text" are two verdicts,
 * not one (the developer's call, 2026-11-13): an image with no alt text has
 * nothing to improve, it needs alt text written. "Needs a person to check",
 * not "Adequate": the text match cannot judge an image with no text in it, and
 * a word that sounds like a pass would claim a check that did not run. It
 * was "Not checked yet" until 2026-11-16, when the developer renamed it to
 * say who acts: most of a report's images land here, and "not checked yet"
 * read as Axcess still working on them. The new words also part it from "Not
 * checked yet" in an issue's pages table (CheckedChip), which is about an
 * occurrence, not an image.
 * Rejected: "Bad alt text", which blames, and says less than "needs better".
 */
export const ALT_VERDICT_LABEL: Record<AltVerdict, string> = {
  needs_alt: "Needs alt text",
  needs_better: "Needs better alt text",
  not_checked: "Needs a person to check",
  good: "Good alt text",
};

/**
 * The same verdicts under a count of more than one image, as the Images
 * tab's numbers show them ("41 / Need alt text"): the verb agrees with the
 * number. One image takes ``ALT_VERDICT_LABEL``.
 */
export const ALT_VERDICT_COUNT_LABEL: Record<AltVerdict, string> = {
  needs_alt: "Need alt text",
  needs_better: "Need better alt text",
  not_checked: "Need a person to check",
  good: "Good alt text",
};

/** What decided a verdict, said plainly, for the line under the verdict. */
export const ALT_VERDICT_SOURCE_LABEL: Record<AltVerdictSource, string> = {
  page_code: "From the page code",
  text_match: "Compared with the text in the image",
  local_model: "Local AI model: check before you rely on it",
};

/**
 * Why "Suggest alt text for all images" (the Images tab's card) cannot start
 * now, as a sentence of its own. "check_off", "protected" and "not_a_report"
 * are the one-image check's reasons too, in the server's words
 * (alt_check_all.py), so a row's button and the card say the same thing.
 * For "busy" the card names the report and links to it; this sentence is
 * for when it cannot.
 *
 * "service_stopped" does not use the server's words ("is not running. Start
 * it in Settings"). The card shows the shared AI state right under this
 * sentence (components/AiStatus.tsx): "AI is starting" while the service
 * loads when the app opens, or "Start AI again" when it has stopped. Seen
 * with the server in the desktop app's mode on 2026-12-08: "is not running.
 * Start it in Settings" stood directly above "AI is starting". "Not ready
 * yet" is true in both cases, and sends nobody to Settings for a button
 * that is already under it. The words are the fix suggestion note's for the
 * same state (FixSuggestion.tsx, which dropped "start it in Settings" on
 * 2026-11-17), so the state reads the same in both places (WCAG 2.2 SC 3.2.4
 * Consistent Identification, Level AA).
 */
export const ALT_CHECK_ALL_BLOCKED_LABEL: Record<AltCheckAllBlocked, string> = {
  check_off: "The local AI check is off, so no alt text can be suggested here.",
  protected: "Images in a protected report are not sent to a model.",
  not_a_report: "This works once the scan has ended and saved pages.",
  service_stopped:
    "The private AI service on this computer is not ready yet, so no alt text can be suggested now. Starting it never downloads anything.",
  busy: "The local AI model is suggesting alt text for another report. You can start here when that ends.",
  nothing_left: "Every image the model can look at has suggested alt text.",
};

/**
 * Why a run of "Suggest alt text for all images" ended before its last
 * image, as a sentence after the count ("Stopped at 34 of 114 images.").
 * Empty where the count says it all: the person stopped it, or it finished.
 * "Three images in a row" is the server's limit (FAILURES_IN_A_ROW in
 * alt_check_all.py): a timeout, no answer, or an answer it could not use.
 */
export const ALT_CHECK_ALL_END_LABEL: Record<AltCheckAllEndReason, string> = {
  finished: "",
  stopped: "",
  model_stopped:
    "The local AI model could not answer three images in a row. Check that it is running, then carry on.",
  report_gone: "This report was deleted.",
  error: "Something went wrong in Axcess. You can carry on from here.",
};

/**
 * How Axcess checks a WCAG criterion (Coverage page), said as what it means
 * for the person testing. The technical name follows in CHECK_METHOD_TECH, in
 * smaller text, for developers (docs/plain-language.md rule 3).
 */
export const CHECK_METHOD_LABEL: Record<CheckMethod, string> = {
  automated: "Axcess checks",
  partial: "Axcess partly checks",
  "ai-assisted": "AI gives hints",
  manual: "You check",
  not_needed: "No longer needed",
};

export const CHECK_METHOD_TECH: Record<CheckMethod, string> = {
  automated: "Automated",
  partial: "Partly automated",
  "ai-assisted": "AI-assisted",
  manual: "Manual only",
  not_needed: "4.1.1 Parsing",
};

export const CHECK_METHOD_BLURB: Record<CheckMethod, string> = {
  // Not "a full test": each of these still has a part only a person can
  // judge (a title's meaning, nothing lost at 200% zoom), shown in the
  // criterion's "You check" line (AGENTS.md, Interface language rule 4).
  automated: "Tests it on every page. You still confirm the result.",
  partial: "Finds some problems. You test the rest.",
  "ai-assisted": "Points to possible problems. You decide.",
  // "No proven check", not "can't test": a trial check may run but not count
  // yet (3.3.1's form error check).
  manual: "No proven check yet. You test these.",
  not_needed: "Removed in WCAG 2.2. Today's HTML always meets it.",
};

/** Where an occurrence came from, for the Coverage page's count by check. */
export const FOUND_LAYER_LABEL: Record<FoundLayer, string> = {
  axe_loaded: "Rule check (axe), page as loaded",
  axe_click_through: "Rule check (axe), after Click-Through",
  alfa: "Rule check (Alfa)",
  probes: "Browser checks: keyboard, zoom, focus, motion, forms and page code",
  image: "Image text check",
  semantic: "AI review",
};

/** The checks a study row credits beyond the rule check (Coverage page). */
export const STUDY_CHECK_LABEL: Record<StudyCheck, string> = {
  click_through: "Click-Through",
  image: CHECK_LABEL.image,
  focus: CHECK_LABEL.focus,
  keyboard: CHECK_LABEL.keyboard,
  visual: CHECK_LABEL.visual,
  semantic: CHECK_LABEL.semantic,
  responsive: CHECK_LABEL.responsive,
};

/**
 * axe-core's own kinds of problem (its ``cat.*`` rule tags), in plain words.
 * An unknown kind falls back to "Other" where it is read.
 */
export const AXE_CATEGORY_LABEL: Record<string, string> = {
  color: "Colour and contrast",
  "name-role-value": "Names, roles and values",
  aria: "ARIA attributes and roles",
  forms: "Forms",
  "text-alternatives": "Text alternatives",
  structure: "Page structure",
  semantics: "Headings and landmarks",
  keyboard: "Keyboard",
  language: "Language",
  tables: "Tables",
  parsing: "Page code errors",
  "time-and-media": "Time and media",
  "sensory-and-visual-cues": "Size, zoom and visual cues",
  other: "Other",
};
/** The feature's one name, on its button and in its heading. */
export const AI_SUGGESTION = "AI suggestion";

/** Where an AI suggestion is in its queue, for its status line. */
export const SUGGESTION_STATUS_LABEL: Record<SuggestionStatus, string> = {
  queued: "Waiting to start",
  running: "Writing the fix",
  ready: "Ready",
  failed: "Could not write a suggestion",
  cancelled: "Stopped",
};

/** Who an AI suggestion is written for. */
export const SUGGESTION_AUDIENCE_LABEL: Record<SuggestionAudience, string> = {
  developer: "For developers",
  editor: "For content editors",
};

/**
 * What Axcess saw when it re-ran the one rule check on the suggested code.
 * A pass checks one rule only, so it never says the page now passes.
 */
export const SUGGESTION_CHECK_LABEL: Record<SuggestionCheckOutcome, string> = {
  passed: "The rule check passed on the suggested code",
  still_fails: "The rule check still fails on the suggested code",
  not_checked: "Axcess could not check this suggestion",
};

/** Two code choices: the smaller change is always first. */
export const SUGGESTION_OPTION_LABEL = {
  minimal: "Option 1: Smallest change",
  matches_pattern: "Option 2: Matches nearby code",
};

/** Desktop AI setup: what the download is doing now. */
export const AI_INSTALL_STEP_LABEL: Record<AiInstallStep, string> = {
  program: "Downloading the AI program",
  starting: "Starting the private AI service",
  model: "Downloading the AI model",
  text_model: "Downloading the text model",
  vision_model: "Downloading the image model",
  finishing: "Finishing setup",
};

/** Desktop AI setup: where the download stands. */
export const AI_INSTALL_STATE_LABEL: Record<AiInstallState, string> = {
  idle: "Not set up",
  running: "Downloading",
  paused: "Paused",
  failed: "Stopped with a problem",
  done: "Ready",
};

/**
 * Desktop AI: the one state a person sees. It combines three facts that
 * used to be shown one by one (the on/off choice, whether the models are
 * downloaded, whether the AI service runs), which made people work out for
 * themselves which button could do anything (developer, 2026-11-18).
 */
export type AiStateKind = "not_set_up" | "off" | "starting" | "on" | "stopped";
export const AI_STATE_LABEL: Record<AiStateKind, string> = {
  not_set_up: "AI is not set up",
  off: "AI is off",
  starting: "AI is starting",
  on: "AI is on",
  stopped: "AI has stopped",
};

/** Desktop AI setup: the size of the AI models. */
export const AI_TIER_LABEL: Record<AiTierId, string> = {
  small: "Small",
  standard: "Standard",
  large: "Large",
  // No longer offered (2026-11-18); kept so a setup saved under it is named.
  extra_large: "Extra large",
};
/**
 * What each size is like, said the same way for each: speed first, then
 * answers. From the real-page trials in docs/internal/model-trials-2026-11.md
 * on this project's 16 GB test computer, without a graphics card: Small
 * (Bonsai 2 4B) took 26 to 95 s an answer, Standard (Bonsai 2 9B) 40 to 163 s,
 * and Standard wrote more usable fixes (5 of 10 against 3). Large (27B) was
 * not timed, so its line says only what is certain: it is the biggest model
 * (three times Standard) and the slowest. Update these with the trials.
 */
export const AI_TIER_DESCRIPTION: Record<AiTierId, string> = {
  small: "Fastest, but fewer usable answers than Standard.",
  standard: "Better answers than Small in our tests. Takes about 1.5 times as long to answer.",
  large: "The biggest model, three times the size of Standard, and the slowest.",
  extra_large: "",
};
/** Desktop AI setup: a GGUF file the person chose instead of a size. */
export const AI_MY_MODEL_LABEL = "Your own model";

/** Why a suggestion failed, in words that say what to do next. */
export const SUGGESTION_ERROR_LABEL: Record<SuggestionErrorCode, string> = {
  model_unavailable: "The AI service on this computer was not running. Start it, then try again.",
  model_missing: "The AI model was not installed. Install it, then try again.",
  // A cloud model, or one Ollama's model list cannot confirm is on this
  // computer. Says nothing was sent, because that is the privacy fact.
  model_not_local:
    "The AI model may run off this computer, so Axcess sent nothing. Choose a model installed on this computer in Settings.",
  timeout: "The AI model took too long to answer. Try again when the computer is less busy.",
  no_change: "The AI did not suggest a real change to the code, even when asked twice, so nothing is shown. A bigger AI model in Settings may do better. You can also fix it by hand with the rule guidance.",
  bad_answer: "The AI wrote an answer Axcess could not show safely, even when asked twice, so nothing is shown. A bigger AI model in Settings may do better. You can also fix it by hand with the rule guidance.",
  restarted: "Axcess restarted before the suggestion was finished. Try again.",
  occurrence_gone: "This occurrence is no longer in the report.",
  internal: "Something went wrong in Axcess. Try again.",
};

export const AI_RUNTIME_START_LABEL: Record<import("../api/types").AiRuntimeStartState, string> = {
  started: "AI service started. It is isolated and stays on this computer.",
  already_running: "AI service is running. It is isolated and stays on this computer.",
  model_missing: "The private AI program or models are missing. Choose a size and confirm its download below.",
  not_isolated: "AI was not started because Axcess could not keep it isolated.",
  system_ollama_not_managed: "This is your own Ollama. Axcess does not start, stop or isolate it. Choose a private download for isolated AI.",
  ai_off: "AI features are off. Turn them on before starting the service.",
  not_desktop: "Starting AI is available only in the Axcess desktop app.",
  busy: "Finish or stop current work before starting the AI service.",
};
export const AI_ISOLATION_REASON_LABEL: Record<string, string> = {
  sandbox_unavailable: "This computer cannot isolate the AI service. AI was not started. Saved results still work.",
  network_test_failed: "The isolation check could not prove that outside connections are blocked. AI was not started.",
  namespace_unreachable: "Axcess cannot reach the AI service inside its private network on this computer. AI was not started.",
  runtime_failed: "The isolated AI service could not start. Check the application log.",
  // The one memory refusal left (2026-11-18): a size on a computer with
  // less memory than the size is for. Low free memory only warns.
  not_enough_memory: "This computer has 8 GB of memory or less, and this size is for 16 GB or more, so AI was not started. Choose Small in Change the AI models.",
  system_ollama_not_managed: "Your own Ollama is not isolated by Axcess. Axcess never starts or stops it.",
  // "Run AI on the graphics card only" is on and a model did not load on
  // the graphics card; there is no fallback to the processor (2026-11-19).
  gpu_only_failed: "AI could not start on the graphics card alone. The models may not fit in its memory. Turn off “Run AI on the graphics card only” to use the computer’s memory too.",
};

/**
 * The setting that keeps every model layer on the graphics card
 * (AIPreferences.gpu_only). On a Mac the graphics are part of the Apple
 * chip, so "graphics card" would name something the Mac does not have.
 */
export function aiGpuOnlyLabel(accelerator: string): string {
  return accelerator === "apple"
    ? "Run AI on the Apple chip’s graphics only"
    : "Run AI on the graphics card only";
}

/**
 * What happens when someone opens a link to another website, for the
 * screen-reader note and visible text on every external link.
 *
 * In a browser the link opens a new tab. In the desktop app, the app
 * (desktop/src/main.cjs) blocks the new window and opens the address in
 * the person's default web browser, so "new tab" would be wrong there.
 * Rejected: keeping one wording everywhere, because it would describe
 * something that does not happen in the app. People need to hear where
 * a link takes them before they use it (WCAG 2.2 SC 3.2.5 Change on
 * Request, Level AAA). Text must also match what the code does (repo
 * plain-language rules), and one shared phrase keeps every link the same
 * (SC 3.2.4 Consistent Identification, Level AA).
 */
export const OPENS_NEW_WINDOW = isDesktopApp()
  ? "opens in your web browser"
  : "opens in a new tab";
