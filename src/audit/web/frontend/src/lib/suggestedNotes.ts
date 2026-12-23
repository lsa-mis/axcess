/**
 * Issue notes suggested from the scan, for the inspector's Manual review section.
 *
 * Both Excel files show them to whoever fixes the page, who may know neither
 * Axcess nor the rules it checks. So a note is up to four short lines of plain
 * words, one kind of fact on each:
 *
 *   Text does not stand out enough from its background.
 *   Where: “Leading Voices in Governance” (paragraph).
 *   Contrast is 4.3:1. It needs at least 4.5:1. Text #717182 on #f0f3f9.
 *   To see it, click “Menu”, then “Help”.
 *
 * - What is wrong is the issue type's own plain-language title.
 * - Where is the element's words and what it is, in everyday words: a
 *   paragraph, not "<p> element".
 * - The facts are the numbers and names the check measured (``FACTS``). A
 *   message that only says the problem again in a developer's words is left
 *   out. Axcess's own checks and the local AI model write in sentences, so
 *   theirs are kept as they are.
 * - How to see it is there only for an element found after a click.
 *
 * Why. The developer asked for it (2026-12-23): simple language, because the
 * notes go in the Excel file. Until then a note was the rule check's own
 * sentence in the order the ITS Accessibility Team writes theirs: "After
 * clicking “Menu”, “Leading Voices in Governance” <p> element has
 * insufficient color contrast of 4.3 (foreground color: #717182, background
 * color: #f0f3f9, font size: 12.0pt (16px), font weight: normal). Expected
 * contrast ratio of 4.5:1." One long sentence of terms is hard to read (SC
 * 3.1.5 Reading Level, Level AAA), and a screen reader reads a cell's lines
 * one after another, so lines let a reader find the fact they need. Rejected:
 * a label on every line ("Problem:", "Details:"), more words that say nothing
 * the lines do not.
 *
 * Pure text in, text out, so it can be read and tested on its own.
 */

/** The heading axe puts before each list of failed checks. */
const FIX_HEADING = /^fix (any|all) of the following:?$/i;
/** What Alfa puts before its own list, and all it says when it cannot tell. */
const ALFA_LEAD_IN = /^the test target fails the following requirements:\s*/i;
const ALFA_UNDECIDED = /^the rule has outstanding questions/i;
const MAX_TEXT = 60;
const MAX_DETAIL = 400;
/** The longest issue notes the server stores (``MAX_NOTES_LENGTH``). */
export const MAX_NOTES = 2000;

export type NoteParts = {
  /** The click chain to the page state, "“Menu” → “Help”"; null at page load. */
  clickChain: string | null;
  /** What the element is, as the facts say it: "Button", "<div> element". */
  kind: string;
  /** The element's text or label; null when it has none. */
  text: string | null;
  /** The issue's plain-language title. */
  title: string;
  /** The check's own sentences for the occurrences on this element. */
  details: string[];
};

/** Everyday words for an HTML element, where there are some. */
const ELEMENT_WORDS: Record<string, string> = {
  p: "paragraph",
  li: "list item",
  ul: "list",
  ol: "list",
  dl: "list",
  table: "table",
  td: "table cell",
  th: "table header",
  label: "label",
  form: "form",
  nav: "navigation",
  header: "header",
  footer: "footer",
  main: "main content",
  section: "section",
  article: "section",
  aside: "side section",
  video: "video",
  audio: "sound player",
};
/** What an element with no words of its own is missing. */
const NAMELESS: Record<string, string> = {
  button: "with no text",
  link: "with no text",
  "text field": "with no label",
  checkbox: "with no label",
  "radio button": "with no label",
  "list box": "with no label",
};

/**
 * A check's message as plain words, with what it measured. Only the first of
 * each kind is used, so an element whose size and spacing both fail says its
 * size.
 */
const FACTS: { kind: string; found: RegExp; say: (...parts: string[]) => string }[] = [
  {
    kind: "contrast",
    found:
      /insufficient color contrast of ([\d.]+) \(foreground color: (#\w+), background color: (#\w+).*?contrast ratio of ([\d.]+:1)/i,
    say: (ratio, text, behind, needed) =>
      `Contrast is ${ratio}:1. It needs at least ${needed}. Text ${text} on ${behind}.`,
  },
  {
    kind: "contrast",
    found: /contrast of the text is ([\d.]+:1) which is below the required contrast of ([\d.]+:1)/i,
    say: (ratio, needed) => `Contrast is ${ratio}. It needs at least ${needed}.`,
  },
  {
    kind: "contrast",
    found: /insufficient color contrast of ([\d.]+:1) with the surrounding text.*?minimum contrast is ([\d.]+:1)/i,
    say: (ratio, needed) =>
      `The link's color is ${ratio} against the text around it. It needs ${needed}, or an underline.`,
  },
  {
    kind: "contrast",
    found: /background color could not be determined|unable to determine contrast|could not calculate text contrast/i,
    say: () => "Axcess could not measure the contrast here. Check it with a contrast checker.",
  },
  {
    kind: "size",
    found: /insufficient size \(([\d.]+)px by ([\d.]+)px, should be at least ([\d.]+)px by ([\d.]+)px\)/i,
    say: (width, height, needsWidth, needsHeight) =>
      `It is ${width} by ${height} pixels. It needs at least ${needsWidth} by ${needsHeight}.`,
  },
  {
    kind: "size",
    found: /diameter of ([\d.]+)px instead of at least ([\d.]+)px/i,
    say: (across, needed) => `The space to press it safely is ${across} pixels across. It needs at least ${needed}.`,
  },
  {
    kind: "reflow",
    found: /at a (\d+)px viewport this element is (\d+)px wide/i,
    say: (screen, width) =>
      `On a screen ${screen} pixels wide, it is ${width} pixels wide, so people have to scroll sideways.`,
  },
  {
    kind: "clipped",
    found: /at ~?(\d+)% zoom .*?text is clipped/i,
    say: (zoom) => `Zoomed to ${zoom}%, part of the text is cut off.`,
  },
  {
    kind: "clipped",
    found: /text-spacing override applied .*?text is clipped/i,
    say: () => "With more space between letters and lines, part of the text is cut off.",
  },
  {
    kind: "tabindex",
    found: /has tabindex=["“]?(\d+)["”]?, forcing/i,
    say: (value) => `Its tabindex is ${value}.`,
  },
  {
    kind: "covered",
    found: /(?:covered by a sticky\/fixed|when it gets keyboard focus\..*?fixed or sticky) <(\w+)>/i,
    say: (tag) =>
      `With keyboard focus on it, a fixed ${ELEMENT_WORDS[tag.toLowerCase()] ?? "part of the page"} covers it.`,
  },
  {
    kind: "trap",
    found: /remained on this same element after (\d+) tab attempts? and (\d+) shift\+tab attempts?/i,
    say: (forward, back) => `Pressing Tab ${forward} times and Shift+Tab ${back} times did not move away from it.`,
  },
  {
    kind: "inside",
    found: /children (?:which|that) are not allowed: (.+)$/i,
    say: (what) => `Not allowed inside it: ${what.replace(/#text/g, "plain text")}.`,
  },
  {
    kind: "inside",
    found: /required aria child(?:ren)? roles? not present: (.+)$/i,
    say: (what) => `Missing inside it: ${what}.`,
  },
  {
    kind: "parent",
    found: /required aria parents? roles? not present: (.+)$/i,
    say: (what) => `It has to be inside one of these roles: ${what}.`,
  },
  {
    kind: "attribute",
    found: /^(aria-[\w-]+) attribute (?:cannot be used|is not well supported) on an? (\S+) with no valid role/i,
    say: (name, tag) => `${name} does not work on a ${tag} that has no role.`,
  },
  { kind: "attribute", found: /aria attribute is not allowed: (.+)$/i, say: (what) => `Not allowed here: ${what}.` },
  { kind: "attribute", found: /invalid aria attribute value: (.+)$/i, say: (what) => `Wrong value: ${what}.` },
  { kind: "attribute", found: /required aria attribute not present: (.+)$/i, say: (what) => `Missing: ${what}.` },
  { kind: "role", found: /one of the valid aria roles: (.+)$/i, say: (what) => `Not a real role: ${what}.` },
  {
    kind: "role",
    found: /aria role (\S+) (?:is not allowed|must be removed)/i,
    say: (what) => `The role ${what} is not allowed on this element.`,
  },
  { kind: "id", found: /with the same id attribute: (.+)$/i, say: (what) => `More than one element has the id ${what}.` },
  {
    kind: "name",
    found: /^the (.+?) does not have an accessible name/i,
    say: (what) => `The ${what} has no name for screen readers.`,
  },
];

function shorten(text: string, max: number): string {
  const flat = text.replace(/\s+/g, " ").trim();
  if (flat.length <= max) return flat;
  const cut = flat.slice(0, max);
  const space = cut.lastIndexOf(" ");
  return `${(space > max / 2 ? cut.slice(0, space) : cut).replace(/[\s·,.;:–-]+$/, "")}…`;
}

function sentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?…]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/** The facts in one check's summary, each with its kind. */
function factsOf(summary: string): { kind: string; text: string }[] {
  const lines = summary.split("\n").map((line) => line.trim()).filter(Boolean);
  // axe's own messages say the problem again, or other ways to fix it (every
  // way a link can get a name), so only what they measured is a fact.
  const fromAxe = lines.some((line) => FIX_HEADING.test(line));
  const messages = lines
    .filter((line) => !FIX_HEADING.test(line) && !ALFA_UNDECIDED.test(line))
    .flatMap((line) => (ALFA_LEAD_IN.test(line) ? line.replace(ALFA_LEAD_IN, "").split(/(?:^|\s)- /) : [line]))
    .map((message) => message.trim())
    .filter(Boolean);
  return messages.flatMap((message) => {
    for (const { kind, found, say } of FACTS) {
      const match = found.exec(message);
      if (match) return [{ kind, text: say(...match.slice(1)) }];
    }
    return fromAxe ? [] : [{ kind: message, text: sentence(shorten(message, MAX_DETAIL)) }];
  });
}

function whereLine(kind: string, text: string | null): string {
  if (/^the whole page/i.test(kind)) return "Where: the whole page.";
  const tag = /^<(\w+)> element$/.exec(kind)?.[1].toLowerCase();
  const words = tag
    ? (ELEMENT_WORDS[tag] ?? (text ? "text" : "part of the page"))
    : kind.charAt(0).toLowerCase() + kind.slice(1);
  if (text) return `Where: “${shorten(text, MAX_TEXT)}” (${words}).`;
  const article = /^[aeiou]/.test(words) ? "an" : "a";
  const missing = NAMELESS[words] ?? (words.startsWith("heading") ? "with no text" : "");
  return sentence(`Where: ${article} ${words} ${missing}`);
}

export function suggestIssueNotes({ clickChain, kind, text, title, details }: NoteParts): string {
  if (!title.trim()) return "";
  const kinds = new Set<string>();
  const facts = details
    .flatMap(factsOf)
    .filter((fact) => !kinds.has(fact.kind) && kinds.add(fact.kind))
    .map((fact) => fact.text);
  const lines = [
    sentence(title),
    whereLine(kind, text),
    facts.join(" "),
    clickChain ? `To see it, click ${clickChain.split(" → ").join(", then ")}.` : "",
  ];
  const note = lines.filter(Boolean).join("\n");
  // Cut to what can be stored: one press saves a suggestion as it stands, and
  // an element with many occurrences can have many facts.
  return note.length <= MAX_NOTES ? note : `${note.slice(0, MAX_NOTES - 1).trimEnd()}…`;
}
