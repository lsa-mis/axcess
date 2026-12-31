/**
 * Every word the New scan page says, in one place.
 *
 * The form used to explain itself in the vocabulary of its own internals:
 * "DOM states", "static only", "VLM", "rps". Each label here names what the
 * setting *does to the scan*, and each hint says what you gain or lose, so a
 * reviewer who has never met the engine can still choose. Feature names come
 * from `lib/labels.ts` (for example `CLICK_THROUGH`), so this page and the
 * report call a feature the same thing. Positive labels
 * only: a switch that is on means the thing happens (SC 3.3.2, and the plain
 * reading of a toggle). The `skip_*` payload fields are inverted at the edge,
 * in `scanPolicy.ts`, never in the copy.
 */

import { CLICK_THROUGH } from "../../lib/labels";
import { CHECK_LABEL } from "../../lib/terms";

export const TAB_PUBLIC = "Public website";
export const TAB_LOGIN = "Site with a sign-in or two-step sign-in (2FA)";

export const URL_COPY = {
  public: {
    label: "Website address",
    help:
      "For example, example.edu/section/. Axcess adds https:// for you, or http:// for localhost and IP addresses. The scan only visits pages under this address, so an address ending in /section/ scans only that section. To scan several sites, use * in the site name, as in a file name: *.bus.umich.edu scans bus.umich.edu and every site under it.",
    placeholder: "example.edu/section/",
  },
  login: {
    label: "Website address to scan after you sign in",
    help:
      "For example, umich.instructure.com/courses/. Axcess adds https:// for you. Leave out anything after a ? or #. The scan only visits pages under this address. To scan several sites, use * in the site name, as in a file name: *.bus.umich.edu scans bus.umich.edu and every site under it.",
    placeholder: "umich.instructure.com/courses/",
  },
} as const;

/**
 * An address with wildcards (`scanPolicy.mayBePattern`; the rules are in
 * `url_policy.AddressPattern`, decided by the developer on 2026-12-10).
 * Said by the scope line under the address, and by the Start at field.
 */
export const PATTERN_COPY = {
  // The server tries www. only when the named site has no DNS address and
  // does not already start with www. (start_address.read_start_address).
  startsAt: (host: string) =>
    host.startsWith("www.")
      ? `It starts at ${host}.`
      : `It starts at ${host}, or at www.${host} if ${host} has no website.`,
  startsBelow: "It starts at the site you enter below.",
  // Not color alone: the line starts with the word "Warning" and an icon
  // (SC 1.4.1 Use of Color, Level A). The developer asked for a warning
  // rather than a refusal (2026-12-10).
  anyEnding:
    "Warning: .* at the end matches every ending, such as .com and .org, and sites with other endings may belong to other organizations. Use it only if your organization runs every site the pattern matches.",
} as const;

export const START_AT = {
  label: "Site to start at",
  missing: "Enter a site to start at. The address names more than one site.",
  // The example comes from the server, built from the pattern typed
  // (start_address._example), so it always fits: busweb.umich.edu for
  // bus*.umich.edu (W3C COGA, "Making Content Usable": concrete examples).
  hint: (pattern: string, example: string | null) =>
    `The address names more than one site, so enter the one to start at. It must match ${pattern}` +
    (example ? `, such as ${example}.` : "."),
} as const;

export const GROUPS = {
  coverage: {
    legend: "Pages to scan",
    description: "How much of the site to visit, and what to open on each page.",
  },
  checks: {
    legend: "Checks",
    description: "What Axcess tests on each web page, and in the documents the pages link to.",
  },
  localAi: {
    // "Local AI checks" (2026-11-02, the developer's name; it was "AI checks on
    // this computer"). The description below keeps the privacy fact the old
    // name carried: the AI runs on this computer only and uploads nothing.
    legend: "Local AI checks",
    description:
      "AI (artificial intelligence) runs on this computer only. Axcess uploads nothing and never downloads a model by itself.",
  },
  speed: {
    legend: "Speed and browser window",
    description:
      "How fast the scan runs, whether you can watch it, and which browser the site sees.",
  },
} as const;

/** The form error check's three answers (ChecksGroup). The group's name is
 *  SWITCHES.forms.label, so the rail and the report keep one name for it. */
export const FORMS_CHOICE = {
  off: { label: "Don’t check forms" },
  page: {
    label: "Check forms, and stop them from being sent",
    hint: "Nothing reaches the site. A form that only the site’s server checks is counted as could not judge.",
  },
  send: {
    label: "Check forms, and send empty ones to this site",
    hint: "Use only on a site you own or a test site. Axcess sends a form only when every field is empty, then checks the page the site sends back. The site may still act on it, for example by emailing a blank message to someone.",
  },
} as const;

/**
 * Switch copy, keyed by the positive setting name used in `scanPolicy.ts`.
 *
 * A check's hint names what the check finds, as its code does it, and says
 * so when it does not look for something its name suggests. A person decides
 * from these words what they still have to test by hand, so a hint that
 * promises too much is a problem nobody looks for. On 2026-12-23 each hint
 * was compared with its check: the motion hint said "Finds flashing", which
 * nothing in Axcess looks for, and the focus and vision model hints described
 * checks Axcess does not have. When a check changes, change its hint too
 * (AGENTS.md, Interface language rule 5: keep text accurate to the code;
 * WCAG 2.2 SC 3.3.2 Labels or Instructions, Level A).
 */
export const SWITCHES = {
  whole_host: {
    label: "Scan the whole website",
    hint: "Ignores the path in the address above. Every page on this host (for example, lsa.umich.edu) is included.",
  },
  whole_host_login: {
    label: "Scan the whole signed-in website",
    hint: "Ignores the path in the address above. Every signed-in page on this host is included.",
  },
  include_subdomain: {
    label: "Follow links to subdomains",
    hint: "A subdomain is an address that ends in this site’s name. For example, events.lsa.umich.edu is a subdomain of lsa.umich.edu.",
  },
  ignore_robots: {
    label: "Ignore the site’s robots.txt rules",
    hint:
      "A site’s robots.txt file lists pages it asks scanners to skip. This setting visits those pages anyway. Use it only when you have permission to test. Axcess records this choice in the scan settings and the activity log (audit log).",
  },
  click_through: {
    label: `Open menus, tabs, and pop-up windows (${CLICK_THROUGH})`,
    // It finds pages as well as page states, and the hint says so since it
    // moved to Pages to scan (2026-12-25).
    hint:
      "Axcess opens controls on each page, then checks the content they show. It also visits the pages they lead to, if the scan covers them. This makes the scan take longer. It never submits forms, pays, or subscribes.",
    /** In place of the hint above while `let_buttons_send` is on. */
    hintSends:
      "Axcess opens controls on each page, then checks the content they show. It also visits the pages they lead to, if the scan covers them. This makes the scan take longer. It never presses buttons named Submit, Save, Pay, or Subscribe.",
  },
  let_buttons_send: {
    label: "Let the buttons it presses send anything",
    hint:
      "Reaches what opens only after a button sends something, such as an online homework after “Launch” and “Continue”. Axcess then blocks nothing a button sends, to this site or another, except signing out: it can start, change, or delete things. Use only on a site you own or a test site.",
  },
  keyboard: {
    label: "Check for keyboard traps",
    hint: "A keyboard trap is a control you can Tab into but not back out of. Adds 1–3 seconds per page.",
  },
  focus: {
    label: "Check that keyboard focus is never hidden",
    hint:
      "Finds links, buttons and fields that a sticky header or footer hides completely when the keyboard reaches them. This is WCAG 2.4.11, which is new in WCAG 2.2. A WCAG 2.1 scan reports it as Best practice. Also finds elements that change the Tab order (positive tabindex). It does not check for a focus outline, the box that shows where the keyboard is.",
  },
  markup: {
    label: "Check the page code for problems the rule check misses",
    hint: "Reads each page’s code (HTML) for problems the rule check (axe) does not look for, such as a field named only by its placeholder text. It only reads the page and changes nothing.",
  },
  documents: {
    label: "Check the documents the pages link to",
    // Word and PowerPoint files, Google Docs and Slides are checked since
    // 2026-11-17 (linked_files/office_check.py); the picture is a PDF's only.
    // The endings are part of the promise: the older .doc and .ppt files are
    // listed, not checked. Google files are checked behind a sign-in too.
    hint: "Lists the PDF, Word, Excel and other files the pages link to, in the report’s list of documents. Checks each PDF, Word (.docx) and PowerPoint (.pptx) file, Google Doc and Google Slides file during the scan. Axcess downloads each of them once to this computer (each up to 10 MB, and as many as you choose below), also from other sites. It keeps the result and a picture of a PDF’s first page, not the file.",
    // A sign-in scan's own hint, in place of the one above, not added to
    // it: the public hint says files on other sites are downloaded, which
    // is not true behind a sign-in (AGENTS.md, Interface language rule 5).
    // Added to the public hint while robots.txt is followed (the
    // developer's request, 2026-11-16): Google's robots.txt asks scanners
    // not to download Drive files, so none is downloaded then.
    driveRobotsNote:
      "While Axcess follows robots.txt, it does not download files kept in Google Drive: Google asks scanners not to.",
    hintSignedIn:
      "Lists the PDF, Word, Excel and other files the pages link to, in the report’s list of documents. Checks each PDF, Word (.docx) and PowerPoint (.pptx) file, Google Doc and Google Slides file during the scan. Axcess downloads each of them once through your signed-in browser, as you, also from other sites (each up to 10 MB, and as many as you choose below). Another site you are also signed in to sees the download as you. It keeps the result and a picture of a PDF’s first page, not the file.",
  },
  // Under the document check, shown while it is on (the developer's
  // request, 2026-11-26). Every privacy fact stays in the hint (AGENTS.md,
  // Interface language rule 4): a window opens, what Axcess opens and how
  // fast, that it changes nothing, and that the sign-in is ended and
  // deleted. "as Google's robots.txt allows" keeps it true to the code:
  // each page and download is asked of robots.txt (rule 5).
  google_sign_in: {
    label: "Sign in to Google for Google files",
    hint: "Off by default. When on, a browser window opens before the scan for you to sign in to Google. Axcess then checks Google Docs and Slides that need a sign-in, and reads when each Google Doc, Sheet and Slides file was created and last changed (File, Details). Files kept in Google Drive download with this sign-in too, when robots.txt allows. It opens only the Google files the pages link to, as Google’s robots.txt allows, one each second, and changes nothing. When the scan ends, Axcess signs out and deletes that browser’s data.",
    // The sign-in scan's own hint (2026-11-26): the same facts, plus the
    // two windows, which one is for what, and that both browsers' data
    // goes when the scan ends.
    // Continue scan's own hint (2026-12-19): the same facts for one run,
    // plus the Google files already waiting for a sign-in (said before it,
    // by the dialog), and that the report then counts as made with a
    // sign-in, which decides whether programs may use it (Settings).
    hintContinue:
      "Off by default. When on, a browser window opens before this run for you to sign in to Google. Axcess then checks the Google Docs, Slides and Drive files that need a sign-in, in this report and on the pages this run adds, and reads when each Google file was created and last changed. It opens only the Google files the pages link to, as Google’s robots.txt allows, and changes nothing. When the run ends, Axcess signs out and deletes that browser’s data. From then on the report counts as made with a sign-in (Settings, “Reports made with a sign-in”).",
    hintSignInScan:
      "Off by default. When on, after you sign in to the site, a second, separate browser window opens for you to sign in to Google. Axcess then checks Google Docs and Slides that need a sign-in, and reads when each Google Doc, Sheet and Slides file was created and last changed (File, Details). Files kept in Google Drive download with this sign-in too, when robots.txt allows. It opens only the Google files the pages link to, as Google’s robots.txt allows, one each second, and changes nothing. Axcess uses the Google window only for these Google files. It checks the site’s pages in the site’s own browser, without your Google sign-in. When the scan ends, Axcess signs out of Google and deletes both browsers’ data.",
  },
  forms: {
    label: "Check that forms describe their errors",
    hint:
      "Presses each form’s submit button once, with nothing typed. Finds forms that mark a field in error without saying in words what is wrong (WCAG 3.3.1). Never presses sign-in, payment, delete or search forms. Adds about 1–2 seconds per form.",
  },
  responsive: {
    label: "Check narrow screens and zoom",
    hint: "Finds sideways scrolling at 320 pixels wide, and text cut off at 200% zoom or with wider text spacing (WCAG 1.4.4, 1.4.10, 1.4.12). Adds 1–2 seconds per page.",
  },
  // The page states are said too (2026-11-30): with this on, Click-Through
  // still runs and finds occurrences after clicks, but no state is kept, so
  // the Page inspector cannot show them and they mostly get no screenshot
  // (report 96: 25 of 888 after-click occurrences had one). The old hint
  // named only the live page load, and the setting looked harmless.
  skip_rendered_storage: {
    label: "Don’t keep a saved copy of each page",
    hint:
      "Keeps the stored report smaller. Page states that clicking opens are not kept either. The Page inspector then loads the live page when you open it, and cannot show an occurrence found after a click, which usually has no screenshot. Occurrences and their evidence are saved as usual.",
  },
  ocr: {
    label: "Read text inside images (OCR)",
    hint:
      "Finds words drawn into pictures and compares them with the alt text. Alt text is the text a screen reader reads for an image. Uses optical character recognition (OCR) on this computer. No AI model needed.",
  },
  // The switch's name says "compare", and the comparison is not the model's
  // work: Axcess matches the words OCR read against the alt text, with this
  // off too (synthesizer/alt_compare.py). The model says what kind of image
  // it is (vlm/prompts/classify_v1.txt), which moves its priority. The hint
  // says both, so nobody waits for the slow model to get the comparison, or
  // believes it was skipped (SC 3.3.2 Labels or Instructions, Level A).
  // Rejected: a new name here, which the report, the command and the guides
  // use too; that is the developer's decision.
  vision: {
    label: "Compare image text with alt text (vision model)",
    hint:
      "An AI model that looks at images (vision model) sorts them by what their text is for. It separates text people need from logos and decoration, which helps show what to fix first. Axcess compares the text with the alt text even when this is off. Slower. It only looks at images where text was found.",
  },
  semantic: {
    label: "AI review of wording",
    hint:
      "An AI language model on this computer reads links, headings and form labels for their meaning, not just their code. It also looks for a transcript near each audio player. An expert must confirm each result.",
  },
  // What it does not look for is said as plainly as what it finds, and
  // flashing has a sentence of its own: content that flashes more than three
  // times in a second can cause a seizure (WCAG 2.2 SC 2.3.1 Three Flashes or
  // Below Threshold, Level A). Rejected: only taking the old "Finds flashing"
  // away, because the switch's name still suggests it and a wrong guess can
  // hurt someone (AGENTS.md, Interface language rule 4: never drop a safety
  // fact); and a list of every movement it misses, too long to be read. The
  // two examples are the ones many sites have. Video that starts only when you
  // scroll to it is named because it looks as if it is covered: the check looks
  // at the page from its top. Most silent video further down a page is like
  // that, because the browser holds it until it is in view.
  // Rejected: "(autoplay)" after "plays by itself", the words until 2026-12-24.
  // The check also finds a video that a script starts, and its page code does
  // not say autoplay.
  // "That the keyboard can reach" is the button the check looks for
  // (analyzer/visual/pause_control.py). One that only a mouse can press does
  // not count, because WCAG 2.2 SC 2.1.1 Keyboard, Level A, asks for more. The
  // check never presses a button, since that would change the page for the
  // checks after it, so it cannot tell a broken one from a good one. The hint
  // says so. Rejected: "without controls that Axcess can recognize", the words
  // until 2026-12-24, which left people to guess what Axcess recognizes.
  // Sound that starts by itself is not named: the check measures it, but the
  // scan's browser blocks sound until a page gets a key press or a click, so
  // most of it is missed.
  // The last sentence names what it depends on, in the words of the switch
  // above, "(vision model)": the scan gives this check a vision model only
  // while that one is on (crawler/orchestrator.py). Rejected: that switch's
  // whole name in quotation marks, which made the sentence hard to read
  // ("With “Compare … with …” on, it also compares … with …").
  motion: {
    label: "Check motion and animation",
    hint:
      "Finds video that plays by itself with no pause button that the keyboard can reach, and scrolling text (marquee). It does not press the button, so check that it works. It does not look for flashing, which can cause seizures. It also misses other movement, such as a carousel or an embedded YouTube video, and video that starts only when you scroll to it. Check those yourself. With the vision model on, it also compares the reading order on screen with the page code.",
  },
  static_only: {
    label: "Fast scan",
    hint:
      "Reads each page’s code (HTML) without opening it in the browser, 5–10 times faster. A page that needs scripts to show its content still opens in the browser, and only those pages get the checks that need one, such as the rule check and the keyboard, zoom, and focus checks. Click-Through and site search are off.",
  },
} as const;

/** What a public scan's one window costs, beside both choices that open it. */
const SHARED_SESSION =
  "Pages share cookies, so a choice made on one page, such as closing a cookie banner, can change the next. In a hidden scan each page starts fresh.";

/**
 * "Scanning browser window" (SpeedGroup): where the browser that loads each
 * page is. Each choice's hint keeps its limit, never to be dropped for
 * length: closing a window stops the browser checks, a sign-in is copied to
 * the hidden browser, a public scan's pages share cookies and stored data
 * in its one window (a Hidden scan's do not), and a bot check makes the scan
 * wait for the person, in a minimized window too, which then comes up.
 */
export const BROWSER_WINDOW = {
  label: "Scanning browser window",
  hidden: {
    label: "Hidden (headless)",
    hint: "Scans in the background, with no window, while you use other apps.",
    loginNote: "Axcess copies your sign-in to this hidden browser, in memory only.",
  },
  shown: {
    label: "Shown",
    hint: "Opens one window, with a tab for each page being checked, so you can watch. If a site’s bot check stops a page, the scan waits for you to pass it there. If you close the window, the scan stops.",
    publicNote: SHARED_SESSION,
  },
  minimized: {
    label: "Open but minimized",
    hint:
      "Opens a real window and keeps it minimized while Axcess scans. Choose this if a site acts differently when no window is open. If a site’s bot check stops a page, the window comes up and the scan waits for you to pass it. If you close the window, the scan stops.",
    publicNote: SHARED_SESSION,
    loginNote: "The scan stays in the window you signed in to, so your sign-in is not copied.",
  },
} as const;

/**
 * The browser name (user agent) a public scan sends (SpeedGroup). The hint
 * keeps both limits, never to be dropped for length: only the name changes,
 * not the browser, and robots.txt is still read for Axcess.
 */
export const USER_AGENT = {
  label: "Browser the site sees (user agent)",
  hint:
    "Some sites show a different page, or block scans, depending on which browser they think is visiting. This changes only the browser name Axcess sends. Every page still opens in Chromium, so a site that checks what the browser can do may still tell. The site’s robots.txt rules for Axcess still apply.",
  chromeOption: "Chrome on this computer (default)",
  axcessOption: "Axcess (names itself)",
  customOption: "Type your own…",
  sendsChrome:
    "Sends Chrome’s name, with the Chrome version Axcess runs and this computer’s system, so the site serves the page a visitor in Chrome gets.",
  sendsAxcess: "Sends Axcess’s own name, so the site can see that a scanner is visiting.",
  sends: "Sends:",
  phone:
    "The scanning window stays computer-sized. The site may send its phone layout to that wide window.",
  customLabel: "Browser name to send (user agent)",
  customHint:
    "Paste the exact text a browser sends. For example, copy it from your browser’s developer tools. One line, up to 512 characters. Axcess does not keep this text for a later scan.",
} as const;

/** New scan's no-limit switch, beside Maximum pages (public scans only). */
export const ALL_PAGES = {
  label: "Scan every page it finds",
  hint: "No page limit. The scan ends when it has visited every page it can reach within the link depth. A large site can take many hours and use gigabytes of disk space.",
  maxPagesOff: "Off while the scan visits every page it finds.",
} as const;

/**
 * How many documents the document check downloads (2026-12-18, the
 * developer's request): a number, or no limit. The same two controls as the
 * page limit above (ALL_PAGES, "Maximum pages"), worded the same way, so one
 * kind of choice looks and reads alike (SC 3.2.4 Consistent Identification,
 * Level AA). Every document found is listed whatever the limit; only the
 * download and check stop, and the report says why for each one left.
 */
export const ALL_DOCUMENTS = {
  label: "Download every document it finds",
  hint: "No document limit. The scan downloads and checks every document the pages link to. A site with a large document library can take many hours.",
  maxDocumentsOff: "Off while the scan downloads every document it finds.",
} as const;

export const NUMBERS = {
  max_pages: {
    label: "Maximum pages",
    hint: (max: number) =>
      `The scan stops after this many pages, or sooner when it finds no more pages to visit. Enter a whole number from 1 to ${max.toLocaleString()}.`,
  },
  max_documents: {
    label: "Maximum documents to download",
    hint: (max: number) =>
      `The scan stops downloading documents after this many. It still lists every document it finds, and the report says which ones it did not check. Enter a whole number from 1 to ${max.toLocaleString()}.`,
  },
  max_depth: {
    label: "Maximum link depth",
    hint: (max: number) =>
      `How many clicks from the start page the scan follows. 1 means the start page and the pages it links to. 10 reaches almost every page on most sites. Enter a whole number from 1 to ${max}.`,
  },
  rps: {
    label: "Page requests per second",
    hint:
      "How quickly Axcess asks the site for pages. Higher is faster but puts more load on the site. Raise it only if the site owner agrees.",
  },
  workers: {
    label: "Pages at once (workers)",
    hint: "How many pages this computer works on at the same time. Every check except the local AI ones also runs this many at once. On a fast computer, such as an M4 Pro, start at 8 and go up to 32.",
  },
  // Added to either Workers hint while Alfa is a chosen rule check tool
  // (2026-11-30). Alfa runs one process per worker, and each takes up to
  // about 0.9 GB: 8 workers peaked at 5.4 GB on rossweb.bus.umich.edu
  // (report 96's settings), and the computer's free memory fell to 1.3 GB.
  // The developer chose to keep Alfa on Workers and warn here rather than
  // cap it. A memory limit is never left out to keep the hint short
  // (Interface language rule 4).
  workers_alfa: {
    note: "With Alfa, each worker also runs its own Alfa, which can use up to about 0.9 GB of memory. In testing, 8 workers used about 5.4 GB. On a computer with less free memory, choose fewer workers.",
  },
  // A sign-in scan's own hint for the same "Pages at once (workers)"
  // field: its numbers differ, and it has one limit the public scan does
  // not (the site can sign out part of the scan).
  workers_login: {
    hint:
      "How many pages this computer works on at the same time. Higher is faster but puts more load on the site. Axcess recommends 4. The maximum is 8. If the site signs out part of the scan, Axcess goes back to one page at a time and says so in the report.",
  },
} as const;

/**
 * The three parts of the Checks group, each a heading
 * (SettingsGroup's `section`). "Standard" is the word the summary beside
 * the form uses for the same settings, and "Documents" the report's tab
 * for what that part checks (W3C COGA, paraphrased: the same word for the
 * same thing). "Checks on each web page" is the developer's wording
 * (2026-12-18).
 */
export const CHECK_SECTIONS = {
  standard: "Standard",
  pages: "Checks on each web page",
  documents: "Documents",
} as const;

export const STANDARD = {
  label: "Standard to check against",
  hint: (version: string) =>
    `Web Content Accessibility Guidelines (WCAG) ${version}. Most policies require Level AA. Level AAA adds the strictest rules, such as stronger color contrast (7:1).`,
} as const;

export const WCAG_VERSION = {
  label: "WCAG version",
  hint: "2.1 is the current University of Michigan (U-M) standard. 2.2 adds newer WCAG criteria, for example that keyboard focus is never hidden and that buttons and links are big enough to tap (target size).",
} as const;

export const ENGINE = {
  label: "Rule check tool",
  axe: {
    label: "axe",
    hint: "The standard rule check (axe-core). It runs in the browser Axcess already opened.",
  },
  alfa: {
    label: "Alfa",
    hint:
      "A second, separate rule check (Siteimprove Alfa). It uses ACT rules (Accessibility Conformance Testing): standard tests published by the W3C (World Wide Web Consortium). Each test checks one thing. Slower.",
    // The server's reason is whole sentences: what is missing, then what the
    // person can do about it where they are, in the app or from source
    // (`availability` in src/audit/analyzer/alfa.py). So nothing follows it:
    // the form used to add a full stop of its own, and it ended in two.
    unavailable: (reason?: string | null) =>
      `${CHECK_LABEL.alfa} is not available. ${reason ?? "It is not installed."}`,
  },
  both: {
    label: "Both",
    hint: "The most thorough choice. Axcess keeps the results of each tool separate.",
  },
} as const;

/**
 * What a setting means in addition behind a sign-in, added to its hint in
 * the sign-in form. The sign-in form offers every setting the public form
 * does (2026-11-16); these keep the extra risk or limit in words (AGENTS.md,
 * Interface language rule 4: never drop a safety fact).
 */
export const SIGN_IN_NOTES = {
  forms: "In a sign-in scan, Axcess presses each form as you, the person signed in.",
  sendForms:
    "In a sign-in scan, the site receives each empty form from your account and may act on it as if you sent it.",
  letButtonsSend:
    "In a sign-in scan, the site acts on each press as if you pressed the button. Use a test account.",
  staticOnly:
    "In a sign-in scan, Axcess loads each page with your sign-in cookies. A site that keeps your sign-in only inside the page (session storage) shows its signed-out pages instead.",
  userAgent: "In a sign-in scan, the sign-in window sends this name too, so the site sees one browser throughout.",
} as const;

/**
 * The Google sign-in card (GoogleSignInCard): before a public scan with
 * "Sign in to Google for Google files" starts. Wording from the developer's
 * request, 2026-11-26.
 */
export const GOOGLE_SIGN_IN = {
  eyebrow: "Google sign-in",
  opening: {
    title: "Opening the Google window",
    detail: "A Chromium browser window should open on this computer, on Google’s sign-in page.",
  },
  open: {
    title: "Sign in to Google",
    detail:
      "A browser window opened. Sign in to Google there, with the account that can open the site’s Google files. Then come back and start the scan.",
  },
  // A closed Google window works like a closed site sign-in window
  // (SIGN_IN.closed, the developer's request, 2026-11-26): the same words,
  // for Google, so the same situation reads the same way.
  closed: {
    title: "The Google window is closed",
    detail: "Axcess has kept your Google sign-in, so you can start the scan or reopen the window.",
  },
  forget: (minutes: number) =>
    `If you do nothing, Axcess signs out of Google and deletes that browser’s data after ${minutes} minutes.`,
  whatHappens: "What happens when you start",
  steps: [
    "Axcess checks that Google says you are signed in.",
    "It closes the Google window and uses your sign-in in a hidden browser, only for the Google files the pages link to.",
    "When the scan ends, Axcess signs out of Google and deletes that browser’s data.",
  ],
  alreadyWaiting:
    "Axcess keeps one Google sign-in at a time, so it shows the one in progress instead of opening another window.",
  start: "I’m signed in to Google, start scan",
  starting: "Starting the scan…",
  reopen: "Reopen Google window",
  reopening: "Reopening the Google window…",
  cancel: "Cancel Google sign-in",
  cancelling: "Cancelling…",
  ended: {
    cancelled:
      "You cancelled the Google sign-in. Axcess signed out of Google, closed the window and deleted that browser’s data. Your settings are still filled in.",
    expired: (minutes: number) =>
      `The Google window was closed for ${minutes} minutes, so Axcess signed out of Google and deleted that browser’s data. Your settings are still filled in.`,
    failed:
      "Axcess could not open the Google window. Check that Chromium for Playwright is installed, then try again.",
    gone:
      "This Google sign-in has ended. Axcess keeps it only while Axcess runs. Start the scan again to sign in again.",
  },
} as const;

/**
 * The same card in Continue scan's dialog (2026-12-19, the developer's
 * choice): the words that differ because the run adds to a report instead
 * of starting one. Everything else is the card's own words, so one sign-in
 * reads the same way in both places (SC 3.2.4 Consistent Identification,
 * Level AA).
 */
export const GOOGLE_SIGN_IN_CONTINUE = {
  ...GOOGLE_SIGN_IN,
  open: {
    title: GOOGLE_SIGN_IN.open.title,
    detail:
      "A browser window opened. Sign in to Google there, with the account that can open the site’s Google files. Then come back and continue the scan.",
  },
  closed: {
    title: GOOGLE_SIGN_IN.closed.title,
    detail: "Axcess has kept your Google sign-in, so you can continue the scan or reopen the window.",
  },
  whatHappens: "What happens when you continue",
  steps: [
    "Axcess checks that Google says you are signed in.",
    "It closes the Google window and uses your sign-in in a hidden browser, only for the Google files the pages link to.",
    "When the run ends, Axcess signs out of Google and deletes that browser’s data.",
  ],
  start: "I’m signed in to Google, continue scan",
  starting: "Continuing the scan…",
  ended: {
    cancelled:
      "You cancelled the Google sign-in. Axcess signed out of Google, closed the window and deleted that browser’s data. Your choices are still filled in.",
    expired: (minutes: number) =>
      `The Google window was closed for ${minutes} minutes, so Axcess signed out of Google and deleted that browser’s data. Your choices are still filled in.`,
    failed: GOOGLE_SIGN_IN.ended.failed,
    gone: "This Google sign-in has ended. Axcess keeps it only while Axcess runs. Continue the scan again to sign in again.",
  },
} as const;

export const AUTHORIZATION = {
  label:
    "The site owner allows this scan, and I will sign in with a test account that has only the access it needs (least privilege).",
  hint:
    "Required. You sign in yourself, in a browser window on this computer. You type your password into the website, never into Axcess. Axcess keeps the session in memory only and deletes it when the scan ends.",
} as const;

export const IMAGE_ACK = {
  label: "Save images from signed-in pages, and their text, on this computer",
  hintOcr:
    "Axcess saves the images and the text it reads from them (OCR) in its folder and database on this computer.",
  hintVision:
    "Axcess saves the images, the text it reads from them, and the vision model’s explanations on this computer. It sends image data only to the AI service on this same computer, through a checked private connection or local address (loopback).",
} as const;

export const SUBMIT = {
  public: { label: "Start scan", pending: "Starting scan…", note: "Watch the progress, or come back later. Axcess saves the report as it goes." },
  login: {
    label: "Open browser to sign in",
    pending: "Opening browser…",
    note: "A window opens for you to sign in. The scan starts when you press “I’m signed in”.",
  },
} as const;

export const ERRORS = {
  title: "The scan could not start",
  lead: "Fix these problems, then start the scan:",
  urlEmpty: "Enter a website address to start from.",
  urlNotHttp: "Use a web address, such as example.edu. Axcess only scans web pages.",
  urlNotHttps: "Start the address with https://. Sign-in scans only run over a secure connection.",
  urlHasExtras: "Remove anything after a ? or #, and any user name or password, from the address.",
  notAuthorized: "Confirm that the site owner allows this accessibility scan.",
  imageAck:
    "Before you turn on reading text inside images, confirm where Axcess saves the images and their text.",
  userAgentEmpty: "Type the browser name (user agent) to send, or choose one from the list.",
  userAgentLong: (max: number) => `The browser name (user agent) can be at most ${max} characters.`,
  userAgentCharacters:
    "The browser name (user agent) can use only English letters, numbers, spaces and keyboard symbols, on one line.",
  limitEmpty: (label: string, min: number, max: number) =>
    `${label} is empty. Enter a whole number from ${min} to ${max.toLocaleString()}.`,
  limitWhole: (label: string) => `${label} must be a whole number.`,
  limitMin: (label: string, min: number) => `${label} must be at least ${min}.`,
  limitMax: (label: string, max: number, mode: "public" | "login") =>
    `${label} can be at most ${max.toLocaleString()} for a ${mode === "login" ? "sign-in" : "public website"} scan.`,
} as const;

const PROGRESS_HERE = "Keep Axcess running. Progress appears on this page.";

/**
 * The sign-in card: what New scan says while someone signs in, before any
 * scan exists. It never says "Sign-in scan #N": there is no scan, and so no
 * number, until "I'm signed in, start scan" creates one. The limit of a kept
 * sign-in and the 30 minutes are stated, never dropped for length (rule 12
 * in docs/plain-language.md).
 */
export const SIGN_IN = {
  scanEyebrow: (scanId: number) => `Sign-in scan #${scanId}`,
  site: (host: string) => `You have a sign-in in progress for ${host}.`,
  alreadyWaiting:
    "Axcess keeps one sign-in at a time, so it shows the one in progress instead of opening another window.",
  opening: {
    title: "Opening the sign-in window",
    detail: "A Chromium browser window should open on this computer.",
  },
  open: {
    title: "Sign in using the Chromium window",
    detail: "Finish every sign-in step, including two-step sign-in (2FA). Then come back here.",
  },
  closed: {
    title: "The sign-in window is closed",
    detail: "Axcess has kept your sign-in, so you can start the scan or reopen the window.",
  },
  limit:
    "Some sites tie a sign-in to the exact browser window, or end it quickly. If yours does, the site may ask you to sign in again after you reopen the window.",
  keep: (minutes: number) =>
    `Axcess keeps your sign-in in memory only. If you do not start the scan or reopen the window within ${minutes} minutes, Axcess forgets it.`,
  keepOpen: (minutes: number) =>
    `If you close the sign-in window before you start, Axcess keeps your sign-in for ${minutes} minutes, in memory only.`,
  start: "I’m signed in, start scan",
  starting: "Starting the scan…",
  reopen: "Reopen sign-in window",
  reopening: "Reopening the window…",
  cancel: "Cancel sign-in",
  cancelling: "Cancelling…",
  // With "Sign in to Google for Google files" (2026-11-26): one card, two
  // steps, two separate windows. Each step says which window it is about,
  // so the two are never confused.
  steps: {
    site: "Step 1 of 2: sign in to the site",
    google: "Step 2 of 2: sign in to Google",
  },
  nextGoogle: "I’m signed in to the site, next: sign in to Google",
  openingGoogle: "Opening the Google window…",
  whatHappensNext: "What happens next",
  nextSteps: [
    "A second, separate Chromium window opens on Google’s sign-in page. It does not share your sign-in with the site’s window.",
    "Leave the site’s window as it is. You start the scan after you sign in to Google.",
  ],
  google: {
    opening: {
      title: "Opening the Google window",
      detail: "A second, separate Chromium window should open on this computer, on Google’s sign-in page.",
    },
    open: {
      title: "Now sign in to Google",
      detail: GOOGLE_SIGN_IN.open.detail,
    },
    closed: GOOGLE_SIGN_IN.closed,
    forget: (minutes: number) =>
      `No sign-in window is open. If you do nothing for ${minutes} minutes, Axcess ends this sign-in: it signs out of Google and deletes both browsers’ data.`,
    steps: [
      "Axcess checks that Google says you are signed in.",
      "It closes the Google window and uses your Google sign-in in a hidden browser, only for the Google files the pages link to.",
      "It checks the site’s pages with your sign-in to the site, never with your Google sign-in.",
      "If “Show the scanning browser window” is off, Axcess moves your sign-in to the site to a hidden browser and closes the site’s window.",
      "If it is on, the scan runs in the site’s window. Leave it open. Closing it ends the scan.",
      PROGRESS_HERE,
      "When the scan ends, Axcess signs out of Google and deletes both browsers’ data.",
    ],
    start: GOOGLE_SIGN_IN.start,
    reopen: GOOGLE_SIGN_IN.reopen,
    reopening: GOOGLE_SIGN_IN.reopening,
  },
  // Added to the ended notice when the sign-in had a Google window: rule 12
  // in docs/plain-language.md, never drop a privacy fact.
  endedGoogle: "Axcess also signed out of Google and deleted the Google browser’s data.",
  ended: {
    expired: (minutes: number) =>
      `Your sign-in was kept for ${minutes} minutes without use, so Axcess forgot it. Select “${SUBMIT.login.label}” to sign in again.`,
    cancelled:
      "You cancelled the sign-in. Axcess closed the sign-in window and forgot your sign-in. Your settings are still filled in.",
    failed:
      "Axcess could not open the sign-in window. Check the website address and that Chromium for Playwright is installed, then try again.",
    gone:
      "This sign-in has ended. Axcess keeps a sign-in only in memory, so it ends when Axcess quits. Sign in again to start a scan.",
  },
} as const;

// Continue scan's dialog closes when the scan goes on, and the report's page opens.
const PROGRESS_ON_REPORT = "Keep Axcess running. The report’s page opens and shows the progress.";

/** The same card in Continue scan's dialog: "continue" for "start". */
export const SIGN_IN_CONTINUE = {
  ...SIGN_IN,
  closed: {
    title: SIGN_IN.closed.title,
    detail: "Axcess has kept your sign-in, so you can continue the scan or reopen the window.",
  },
  keep: (minutes: number) =>
    `Axcess keeps your sign-in in memory only. If you do not continue the scan or reopen the window within ${minutes} minutes, Axcess forgets it.`,
  keepOpen: (minutes: number) =>
    `If you close the sign-in window before you continue, Axcess keeps your sign-in for ${minutes} minutes, in memory only.`,
  start: "I’m signed in, continue scan",
  starting: GOOGLE_SIGN_IN_CONTINUE.starting,
  nextSteps: [
    SIGN_IN.nextSteps[0],
    "Leave the site’s window as it is. You continue the scan after you sign in to Google.",
  ],
  google: {
    ...SIGN_IN.google,
    steps: SIGN_IN.google.steps.map((line) => (line === PROGRESS_HERE ? PROGRESS_ON_REPORT : line)),
    open: { title: SIGN_IN.google.open.title, detail: GOOGLE_SIGN_IN_CONTINUE.open.detail },
    closed: GOOGLE_SIGN_IN_CONTINUE.closed,
    start: GOOGLE_SIGN_IN_CONTINUE.start,
  },
  ended: {
    expired: (minutes: number) =>
      `Your sign-in was kept for ${minutes} minutes without use, so Axcess forgot it. Your choices are still filled in. Continue the scan to sign in again.`,
    cancelled:
      "You cancelled the sign-in. Axcess closed the sign-in window and forgot your sign-in. Your choices are still filled in.",
    failed: "Axcess could not open the sign-in window. Check that Chromium for Playwright is installed, then try again.",
    gone: "This sign-in has ended. Axcess keeps a sign-in only in memory, so it ends when Axcess quits. Continue the scan to sign in again.",
  },
} as const;

/**
 * Starting again after a scan failed or was stopped. Settings come back;
 * sign-in and the confirmations never do, and the notice says so.
 */
export const RECOVERY = {
  loading: (id: number) => `Loading the settings from scan ${id}…`,
  loaded: (id: number) => `Axcess copied the settings from scan ${id}. Check them, then start the scan again.`,
  loadedLogin:
    "Axcess never saves your sign-in. Sign in again in the browser window, and confirm again below that the site owner allows this scan.",
  failed: (id: number) =>
    `Axcess could not load the settings from scan ${id}. The form shows the default settings instead.`,
  typedUserAgent: `Axcess does not keep a browser name you typed. Type it again under ${GROUPS.speed.legend}.`,
} as const;

/**
 * The two ways back from a failed or stopped scan. "Scan again with faster
 * settings" is `quickRetrySettings`: the defaults (vision model, AI review
 * and the motion check off) with Click-Through off too.
 */
export const RETRY = {
  edit: "Change settings first",
  editHint:
    "Opens New scan with this scan’s settings filled in. Change what went wrong, then start the scan again. Axcess never saves your sign-in.",
  quick: "Scan again with faster settings",
  quickPending: "Starting the scan again…",
  quickHint:
    `Scans the same address again right away, with the default settings. It does not open menus or pop-up windows (${CLICK_THROUGH}) or press form buttons, so it finishes sooner. That shows quickly whether Axcess can scan the site. It keeps only this scan’s address and its Web Content Accessibility Guidelines (WCAG) version.`,
} as const;

export const SUMMARY = {
  title: "What this scan will do",
  site: "Website",
  siteEmpty: "Enter a website address to see what will be scanned.",
  coverage: "Pages to scan",
  standard: "Standard",
  checks: "Checks that run",
  notIncluded: "Not included",
  nothingLeftOut: "Nothing: every option is on.",
  /** Listed under Not included when the saved page copies are skipped. */
  noRenderedCopies: "Saved copy of each page",
  /** With Click-Through on: it still runs, but keeps none of the states it opens. */
  noSavedStates: "Saved copies of page states opened by clicking",
  /** With the motion check on but the vision model off: half of it cannot run. */
  noReadingOrder: "Reading-order check (needs the vision model review)",
  /**
   * Also listed for a sign-in scan: its screenshots are cut from the same
   * signed-in pages, so the one switch drops both (server.py, the
   * capture_screenshots / store_rendered_html pair).
   */
  noScreenshots: "Screenshots of occurrences",
  /** For a public scan: it never signs in. */
  noSignIn: "Pages behind a sign-in",
  /** For a sign-in scan: it never leaves the approved website. */
  noOtherSites: "Pages on any other website",
  /** The same, for an address with wildcards: it visits every site that matches. */
  noOtherSitesPattern: (pattern: string) => `Sites that do not match ${pattern}`,
  /** A Pages to scan line when the scan sends a browser's name. */
  userAgent: (browser: string) => `Tells the site it is ${browser}`,
  /** The same line for a name the person typed. */
  userAgentCustom: "Tells the site it is the browser you typed",
  /** A Pages to scan line when the scan sends Axcess's own name, not the default Chrome. */
  userAgentAxcess: "Tells the site it is Axcess, a scanner",
  /** A Pages to scan line during a Fast scan. */
  htmlOnly: "Fast scan: the browser opens only pages that need scripts",
  // The document check's limit (2026-12-18), as the page limit's line says
  // its own: what the scan will do, in the form's words.
  documentsAll: "Downloads every document it finds",
  documentsUpTo: (count: string) => `Downloads up to ${count} documents`,
  loginPrivacy: "Axcess uploads nothing. It deletes the sign-in cookie (session cookie) when the scan ends.",
  localModels:
    "Uses only AI models already on this computer. Axcess downloads nothing, and no image leaves this computer. The AI service may use several gigabytes (GB) of memory while it runs.",
  defaultState: "Default settings",
  customized: "Customized",
  reset: "Reset to default settings",
  footnote:
    "Automated checks find only about a third of accessibility problems. The report shows what a person still needs to check.",
} as const;

/**
 * Short names for the summary rail's two lists, one per switch. The rail
 * is read at a glance, so each is a few words in plain language; the
 * switch it stands for carries the full explanation.
 */
export const RAIL_LABELS = {
  whole_host: "Whole website",
  whole_host_login: "Whole signed-in website",
  include_subdomain: "Subdomains",
  click_through: `Opens menus and pop-up windows (${CLICK_THROUGH})`,
  click_through_sends: `Opens menus and pop-up windows, and lets buttons send anything (${CLICK_THROUGH})`,
  keyboard: CHECK_LABEL.keyboard,
  focus: CHECK_LABEL.focus,
  markup: CHECK_LABEL.markup,
  forms: CHECK_LABEL.forms,
  responsive: CHECK_LABEL.responsive,
  // The glossary's name for it ("Document check", docs/glossary.md), as the
  // other checks use their report names here.
  documents: "Document check",
  ocr: CHECK_LABEL.image,
  vision: "Vision model review",
  semantic: CHECK_LABEL.semantic,
  motion: CHECK_LABEL.visual,
} as const;

/**
 * Click-Through wording outside its switch: why the switch can be
 * unavailable.
 */
export const CLICK_THROUGH_COPY = {
  /** Replaces the switch hint while the switch is disabled. */
  unavailableStatic: "Not available with Fast scan. Turn off Fast scan to use it.",
} as const;

/**
 * Search box wording: what it needs, and why it can be unavailable. Search
 * results are checked with whichever rule check tool the scan runs (axe,
 * Alfa or both), in public and sign-in scans alike (2026-11-23).
 */
export const SEARCH_COPY = {
  needs: "Needs a browser.",
  unavailableStatic: "To use search, turn off Fast scan.",
} as const;
