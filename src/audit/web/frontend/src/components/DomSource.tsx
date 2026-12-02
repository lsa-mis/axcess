import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import FlaggedStepper from "./FlaggedStepper";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Check, Copy } from "lucide-react";
import { cn } from "../lib/cn";
import { copyText } from "../lib/clipboard";
import { Button, StatusMessage } from "./ui";

type TokenKind = "punct" | "tag" | "attr" | "value" | "text" | "comment" | "doctype";
type Token = { kind: TokenKind; text: string };
type Line = { depth: number; tokens: Token[]; marked: boolean };

const VOID = new Set([
  "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr",
]);
const RAW_TEXT = new Set(["script", "style", "pre", "textarea"]);
const MAX_LINES = 80_000;
const MAX_DEPTH = 400;
const INLINE_TEXT_MAX = 100;

function collapse(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

/**
 * Turn a serialized document into one line per node, indented by nesting.
 *
 * A captured DOM is one enormous line, which is unreadable as a whole and
 * useless for orientation: the reader wants to see *where* a flagged element
 * sits. So the document is re-walked and printed the way a person would write
 * it — one tag per line, attributes on the tag, short text inline, raw text
 * (`<script>`, `<style>`, `<pre>`) as it is. Nothing is executed and nothing
 * is fetched: the parse is `DOMParser`'s inert document, and every token is
 * rendered as text.
 *
 * Every line inside a flagged element (found by `locate`) is `marked`, so the
 * whole element reads as one block rather than a single highlighted run of
 * characters.
 */
export function formatDom(
  html: string,
  locate: (doc: Document) => Element[],
): { lines: Line[]; marked: number; markStarts: number[]; truncated: boolean } {
  const doc = new DOMParser().parseFromString(html, "text/html");
  const flagged = new Set(locate(doc));
  const lines: Line[] = [];
  let truncated = false;
  let firstMarkedCount = 0;
  /** The line each flagged element's block starts on, in document order. */
  const markStarts: number[] = [];

  const push = (depth: number, tokens: Token[], marked: boolean) => {
    if (lines.length >= MAX_LINES) {
      truncated = true;
      return false;
    }
    lines.push({ depth, tokens, marked });
    return true;
  };

  const openTag = (el: Element): Token[] => {
    const tokens: Token[] = [{ kind: "punct", text: "<" }, { kind: "tag", text: el.localName }];
    for (const attr of el.attributes) {
      tokens.push({ kind: "punct", text: " " }, { kind: "attr", text: attr.name });
      if (attr.value !== "") {
        tokens.push(
          { kind: "punct", text: '="' },
          { kind: "value", text: attr.value.replace(/"/g, "&quot;") },
          { kind: "punct", text: '"' },
        );
      }
    }
    tokens.push({ kind: "punct", text: ">" });
    return tokens;
  };
  const closeTag = (el: Element): Token[] => [
    { kind: "punct", text: "</" },
    { kind: "tag", text: el.localName },
    { kind: "punct", text: ">" },
  ];

  const walk = (node: Node, depth: number, inMark: boolean): boolean => {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = collapse(node.textContent ?? "");
      if (!text) return true;
      return push(depth, [{ kind: "text", text }], inMark);
    }
    if (node.nodeType === Node.COMMENT_NODE) {
      return push(depth, [{ kind: "comment", text: `<!-- ${collapse(node.textContent ?? "")} -->` }], inMark);
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return true;
    const el = node as Element;
    const marked = inMark || flagged.has(el);
    if (marked && !inMark) {
      firstMarkedCount += 1;
      markStarts.push(lines.length);
    }

    if (depth > MAX_DEPTH) {
      // Deeper than any sane document: print the rest as one line rather
      // than recurse further.
      return push(depth, [{ kind: "text", text: el.outerHTML }], marked);
    }
    const name = el.localName;
    if (VOID.has(name)) return push(depth, openTag(el), marked);

    if (RAW_TEXT.has(name)) {
      if (!push(depth, openTag(el), marked)) return false;
      const raw = el.textContent ?? "";
      if (raw.trim()) {
        for (const rawLine of raw.replace(/\r\n?/g, "\n").split("\n")) {
          if (!push(depth + 1, [{ kind: "text", text: rawLine }], marked)) return false;
        }
      }
      return push(depth, closeTag(el), marked);
    }

    const children = [...el.childNodes].filter(
      (child) => child.nodeType !== Node.TEXT_NODE || collapse(child.textContent ?? ""),
    );
    if (
      children.length === 1 &&
      children[0].nodeType === Node.TEXT_NODE &&
      collapse(children[0].textContent ?? "").length <= INLINE_TEXT_MAX
    ) {
      return push(
        depth,
        [...openTag(el), { kind: "text", text: collapse(children[0].textContent ?? "") }, ...closeTag(el)],
        marked,
      );
    }
    if (children.length === 0) {
      return push(depth, [...openTag(el), ...closeTag(el)], marked);
    }
    if (!push(depth, openTag(el), marked)) return false;
    for (const child of children) {
      if (!walk(child, depth + 1, marked)) return false;
    }
    return push(depth, closeTag(el), marked);
  };

  if (doc.doctype) {
    push(0, [{ kind: "doctype", text: `<!DOCTYPE ${doc.doctype.name}>` }], false);
  }
  walk(doc.documentElement, 0, false);
  return { lines, marked: firstMarkedCount, markStarts, truncated };
}

/** Spaces per nesting level in the text copy a screen reader reads. */
const INDENT = "  ";
/** Estimated row height in pixels, used before a row is measured. */
const ROW = 22;

/**
 * The page code as plain text, one line per row of the view, and where each
 * line starts in it. Indented with spaces, so a screen reader set to speak
 * indentation tells nesting as an editor would.
 */
function plainText(lines: Line[]): { text: string; starts: number[] } {
  const starts: number[] = [];
  const parts: string[] = [];
  let at = 0;
  for (const line of lines) {
    const text = INDENT.repeat(line.depth) + line.tokens.map((token) => token.text).join("");
    starts.push(at);
    parts.push(text);
    at += text.length + 1;
  }
  return { text: parts.join("\n"), starts };
}

/** The last index whose value is at or before `value` (values ascending). */
function lastAtOrBefore(values: number[], value: number): number {
  let low = 0;
  let high = values.length - 1;
  let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (values[middle] <= value) {
      found = middle;
      low = middle + 1;
    } else {
      high = middle - 1;
    }
  }
  return found;
}

/**
 * The Loaded DOM tab's source view: pretty-printed, coloured by token,
 * numbered, and virtualized so a two-megabyte capture scrolls like a text
 * editor instead of freezing the page. Flagged elements are whole marked
 * blocks with Previous / Next, since the point of opening the source is to
 * see the flagged markup in its context.
 *
 * Screen readers read a second, plain-text copy of the same lines, the way
 * VS Code makes its editor readable: the coloured rows are a picture, hidden
 * from screen readers (aria-hidden), and one native <textarea>, read-only,
 * holds every line. A screen reader moves through it with its usual keys:
 * the arrow keys read a line at a time, and it can search the whole page
 * code, not only the rows drawn near the scroll position. The view follows
 * the text cursor, scrolling to its line and outlining it, so a sighted
 * keyboard user sees where they are too.
 * - Why: the drawn rows are only those near the scroll position, so a
 *   screen reader reading the rows ran out of code a few dozen lines past
 *   the flagged element and could not search the rest (SC 1.3.1 Info and
 *   Relationships and SC 2.1.1 Keyboard, Level A).
 * - Rejected: drawing every row (one native <pre><code>). It was the most
 *   native option and was built (2026-12-02), but on a 10,868-line page the
 *   app crashed, so the developer had it reverted. One text field holds the
 *   same lines as a single text node, which browsers handle easily.
 * - Rejected: VS Code's paging, which puts only a window of lines in the
 *   text field. It is there for files far longer than a page's code, and it
 *   stops a screen reader's "read all" and search at the window's edge.
 * - Lost, and accepted: the <mark> around flagged code ("highlight start"
 *   in Orca and NVDA). A text field holds no markup, so the view says it
 *   instead: moving into a flagged element is announced ("Flagged element 2
 *   of 3") and moving out of one too, in a polite status, much as VS Code
 *   announces a line with an error. The field's description says so.
 *   The element Previous / Next are on, drawn in blue, adds ", the one you
 *   are on" (the Inspector's own words for it), so the blue / yellow
 *   difference is not colour alone (SC 1.4.1 Use of Color, Level A). The
 *   developer chose this (2026-12-02) over a key that says where the cursor
 *   is, which would be one more key to learn and could clash with screen
 *   reader keys.
 * - The text field is the code's one Tab stop, kept in the scrolling box at
 *   the cursor's line, so focus and magnifiers land where the outline is
 *   (SC 2.4.7 Focus Visible, Level AA; SC 2.4.11 Focus Not Obscured
 *   (Minimum), Level AA). Previous / Next put the text cursor on the
 *   element they move to and keep focus on themselves (see FlaggedStepper),
 *   so the next Tab into the code starts on that element, as the Page view
 *   does.
 * - Checked with Orca 50 and Firefox, real key presses, on a 10,868-line
 *   page (2026-12-02): Tab in says "Page code (DOM) entry", the line at the
 *   cursor, then the hint; Up and Down read each line; leaving flagged code
 *   reads the line, then "Out of flagged element 1 of 1"; Page Up and Page
 *   Down, Ctrl+Home and Ctrl+End read the line they land on. Not checked:
 *   Chromium with Orca, NVDA, JAWS, VoiceOver.
 * - Native HTML before ARIA (https://www.w3.org/TR/using-aria/#rule1): a
 *   <textarea> gives line reading, selection, search and copying
 *   with no roles or key handling of our own, apart from Page Up and Page
 *   Down, which in a one-row field would move only one line.
 */
export default function DomSource({
  html,
  locate,
  onMarked,
  className,
}: {
  html: string;
  locate: (doc: Document) => Element[];
  /** How many flagged elements were found in this capture. */
  onMarked?: (count: number) => void;
  className?: string;
}) {
  const formatted = useMemo(() => formatDom(html, locate), [html, locate]);
  const { lines, marked, markStarts, truncated } = formatted;
  const { text, starts } = useMemo(() => plainText(lines), [lines]);
  useEffect(() => onMarked?.(marked), [marked, onMarked]);
  // Which flagged element the reader is on, for Previous / Next. Starts on
  // the first and is reset when the capture changes.
  const [current, setCurrent] = useState(0);
  useEffect(() => setCurrent(0), [html]);

  const scrollRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const virtualizer = useVirtualizer({
    count: lines.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW,
    overscan: 40,
  });
  const items = virtualizer.getVirtualItems();
  const firstMarked = markStarts[0] ?? -1;
  const gutter = String(lines.length).length;

  // The text cursor's line, whether the text field has focus, and what the
  // status last said about flagged code.
  const [caretLine, setCaretLine] = useState(0);
  const [editing, setEditing] = useState(false);
  const [said, setSaid] = useState("");
  const blockRef = useRef(-1);
  const labelId = useId();
  const hintId = useId();

  /** The flagged element a line belongs to, or -1. */
  const blockOf = useCallback(
    (line: number) => (lines[line]?.marked ? lastAtOrBefore(markStarts, line) : -1),
    [lines, markStarts],
  );

  /** Put the text cursor at the start of a line's code, after its indent. */
  const placeCaret = useCallback(
    (line: number) => {
      const editor = editorRef.current;
      if (!editor || line < 0 || line >= lines.length) return;
      const at = starts[line] + INDENT.length * lines[line].depth;
      editor.setSelectionRange(at, at);
      setCaretLine(line);
    },
    [lines, starts],
  );

  /** Follow the text cursor: its line, the scroll, and the status. */
  const follow = useCallback(() => {
    const editor = editorRef.current;
    if (!editor) return;
    const offset = editor.selectionDirection === "backward" ? editor.selectionStart : editor.selectionEnd;
    const line = Math.max(0, lastAtOrBefore(starts, offset));
    setCaretLine(line);
    if (document.activeElement !== editor) return;
    virtualizer.scrollToIndex(line, { align: "auto" });
    const block = blockOf(line);
    if (block === blockRef.current) return;
    setSaid(
      block >= 0
        ? `Flagged element ${block + 1} of ${markStarts.length}${block === current ? ", the one you are on" : ""}`
        : `Out of flagged element ${blockRef.current + 1} of ${markStarts.length}`,
    );
    blockRef.current = block;
  }, [blockOf, current, markStarts.length, starts, virtualizer]);

  // Arrow keys fire selectionchange (on the field in Firefox, on the
  // document in Chromium); key and mouse events cover the rest.
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    editor.addEventListener("selectionchange", follow);
    document.addEventListener("selectionchange", follow);
    return () => {
      editor.removeEventListener("selectionchange", follow);
      document.removeEventListener("selectionchange", follow);
    };
  }, [follow]);

  const goTo = (index: number) => {
    const bounded = Math.max(0, Math.min(markStarts.length - 1, index));
    setCurrent(bounded);
    placeCaret(markStarts[bounded]);
    virtualizer.scrollToIndex(markStarts[bounded], { align: "center" });
  };
  // Land on the flagged markup as soon as the source is shown: nobody should
  // have to scroll a 40,000-line document to find one element. The text
  // cursor starts there too.
  useEffect(() => {
    if (firstMarked >= 0) {
      placeCaret(firstMarked);
      virtualizer.scrollToIndex(firstMarked, { align: "center" });
    } else {
      placeCaret(0);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [firstMarked, html]);

  // Page Up and Page Down move by the rows the box shows, keeping the
  // column, as an editor does. Left to the browser, a one-row field would
  // move one line.
  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "PageDown" && event.key !== "PageUp") return;
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const editor = event.currentTarget;
    event.preventDefault();
    const page = Math.max(1, Math.floor((scrollRef.current?.clientHeight ?? ROW) / ROW) - 1);
    const line = Math.max(0, lastAtOrBefore(starts, editor.selectionStart));
    const target = Math.max(0, Math.min(lines.length - 1, line + (event.key === "PageDown" ? page : -page)));
    const column = editor.selectionStart - starts[line];
    const end = target + 1 < starts.length ? starts[target + 1] - 1 : text.length;
    const at = Math.min(starts[target] + column, end);
    editor.setSelectionRange(at, at);
    follow();
  };

  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (await copyText(html)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } else {
      setCopied(false);
    }
  };

  return (
    <div className={cn("flex min-w-0 flex-col gap-2", className)}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-2xs text-fg-muted">
          {lines.length.toLocaleString()} lines
          {truncated ? " (only these lines are shown; the page code goes on past the last one)" : ""}
        </span>
        <span className="ml-auto flex flex-wrap gap-2">
          {markStarts.length > 0 && (
            // Previous / Next step through the flagged elements in document
            // order; the count between them says where you are. One element
            // still gets a single "Jump" so the control matches the job.
            <FlaggedStepper count={markStarts.length} index={current} onGo={goTo} />
          )}
          <Button type="button" size="sm" className="min-h-target" onClick={copy} aria-live="polite">
            {copied ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
            {copied ? "Copied" : "Copy page code"}
          </Button>
        </span>
      </div>
      <label id={labelId} htmlFor={`${labelId}-code`} className="sr-only">
        Page code (DOM)
      </label>
      <span id={hintId} hidden>
        You can read this code but not change it. Use the arrow keys to read it line by line. You hear when you move
        into or out of a flagged element.
      </span>
      <StatusMessage className="sr-only">{said}</StatusMessage>
      <div
        ref={scrollRef}
        // Out of the Tab order: Firefox otherwise makes the scrolling box a
        // Tab stop of its own, before the text field that drives it.
        tabIndex={-1}
        className="max-h-[70vh] overflow-auto rounded-2xs border border-border bg-surface-muted font-mono text-2xs leading-relaxed text-fg focus-within:shadow-focus"
      >
        <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
          <textarea
            ref={editorRef}
            id={`${labelId}-code`}
            aria-describedby={hintId}
            // Not the readonly attribute: Chromium gives a readonly field no
            // text cursor, so the arrow keys scrolled the box instead of
            // reading lines. The field is read-only by blocking every change
            // instead, and says so with aria-readonly. Firefox does not pass
            // aria-readonly on (Orca 50 says "entry", not "read only";
            // checked 2026-12-02), so the hint says it in words too; in
            // Chromium "read only" is then heard twice, which is accepted
            // over a field that silently ignores typing. inputMode="none"
            // keeps a phone's on-screen keyboard closed.
            aria-readonly="true"
            inputMode="none"
            wrap="off"
            spellCheck={false}
            autoCorrect="off"
            autoCapitalize="off"
            value={text}
            onChange={() => {}}
            onBeforeInput={(event) => event.preventDefault()}
            onPaste={(event) => event.preventDefault()}
            onCut={(event) => event.preventDefault()}
            onDrop={(event) => event.preventDefault()}
            onFocus={() => {
              blockRef.current = -1;
              setEditing(true);
              follow();
            }}
            onBlur={() => {
              setEditing(false);
              setSaid("");
              blockRef.current = -1;
            }}
            onKeyDown={onKeyDown}
            onKeyUp={follow}
            onMouseUp={follow}
            // Kept at the cursor's line, one row tall and see-through: the
            // rows below are what a sighted reader sees.
            className="absolute left-0 w-px resize-none overflow-hidden whitespace-pre border-0 bg-transparent p-0 text-transparent opacity-0"
            style={{
              top: virtualizer.measurementsCache[caretLine]?.start ?? caretLine * ROW,
              height: ROW,
            }}
          />
          {items.map((item) => {
            const line = lines[item.index];
            // The flagged element Previous / Next is on: blue, like the
            // rendered page's current element, with a thicker bar and bold
            // line numbers, so it stands apart from the other flagged
            // blocks by more than the colour of a thin edge.
            const isCurrent =
              line.marked &&
              item.index >= (markStarts[current] ?? -1) &&
              item.index < (markStarts[current + 1] ?? Number.POSITIVE_INFINITY);
            return (
              <div
                key={item.key}
                ref={virtualizer.measureElement}
                aria-hidden
                data-index={item.index}
                data-current={isCurrent || undefined}
                data-caret={(editing && item.index === caretLine) || undefined}
                className={cn(
                  "absolute left-0 flex w-full items-start",
                  line.marked &&
                    !isCurrent &&
                    "bg-umich-maize/20 shadow-[inset_3px_0_0_theme(colors.umich.maize)]",
                  isCurrent && "bg-umich-blue/15 shadow-[inset_6px_0_0_theme(colors.umich.blue)]",
                  // The text cursor's line, while the code has focus.
                  editing && item.index === caretLine && "outline outline-2 -outline-offset-2 outline-umich-blue",
                )}
                style={{ transform: `translateY(${item.start}px)` }}
              >
                <span
                  className={cn(
                    "shrink-0 select-none pr-3 text-right",
                    // A flagged line's tint would leave the pale default
                    // below the 7:1 the rest of the app keeps.
                    isCurrent ? "font-semibold text-fg" : line.marked ? "text-fg-muted" : "text-fg-subtle",
                  )}
                  style={{ width: `${gutter + 2}ch` }}
                >
                  {item.index + 1}
                </span>
                <span
                  className="min-w-0 flex-1 whitespace-pre-wrap break-all pr-3"
                  style={{ paddingLeft: `${line.depth * 1.5}ch` }}
                >
                  {line.tokens.map((token, index) => (
                    <span key={index} className={`tok-${token.kind}`}>
                      {token.text}
                    </span>
                  ))}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
