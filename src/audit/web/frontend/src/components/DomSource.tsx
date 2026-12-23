import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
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
  let startLineCount = 0;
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
      startLineCount += 1;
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
  return { lines, marked: startLineCount, markStarts, truncated };
}

/** Spaces per nesting level in the text copy a screen reader reads. */
const INDENT = "  ";
/** Estimated row height in pixels, used before a row is measured. */
const ROW = 22;

/**
 * Each row of the view as plain text, indented with spaces, so a screen
 * reader set to speak indentation tells nesting as an editor would.
 */
function plainLines(lines: Line[]): string[] {
  return lines.map((line) => INDENT.repeat(line.depth) + line.tokens.map((token) => token.text).join(""));
}

/** Lines the text field holds at a time, and how close to its edge the
 * cursor may come before the window moves. */
const WINDOW = 400;
const MARGIN = 60;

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
 *   app crashed, so the developer had it reverted.
 * - The field holds a window of 400 lines around the cursor, as VS Code's
 *   does, and the window moves when the cursor comes within 60 lines of an
 *   edge. Ctrl+Home, Ctrl+End, Page Up and Page Down are handled here, so
 *   they reach the whole page code. The whole code in one field was built
 *   first, and Orca 50 took 2.1 to 2.5 seconds to read each line in
 *   Chromium on a 10,868-line page (1.4 million characters): Chromium's
 *   line lookup grows with the text before the cursor (19 ms near the
 *   start, 422 ms near the end) and Orca makes several per key. Firefox
 *   stayed under 60 ms a lookup. Chosen by the developer (2026-12-02).
 *   Lost, and accepted: a screen reader's "read all" and the browser's
 *   Find stop at the window's edge; the hint says the field holds 400
 *   lines at a time.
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
 * - Previous / Next and Copy page code are drawn where the caller says
 *   (`controlsIn`), through a portal, so the page inspector can put them in
 *   its View bar, where Page view's Previous / Next are (the developer's
 *   request, 2026-12-18; Inspector's View bar comment says why). This view
 *   still owns them, and they still sit before the code in the page, so
 *   Tab goes from Copy page code into the code. Without `controlsIn` they
 *   are drawn above the code, after the line count.
 */
export default function DomSource({
  html,
  locate,
  onMarked,
  controlsIn,
  start,
  onMove,
  across,
  className,
}: {
  html: string;
  locate: (doc: Document) => Element[];
  /** How many flagged elements were found in this capture. */
  onMarked?: (count: number) => void;
  /** Where to draw Previous / Next and Copy page code, through a portal.
   *  Left out or not yet mounted, they are drawn above the code. */
  controlsIn?: HTMLElement | null;
  /**
   * The flagged element to start on, counted in this code: the one the
   * caller's other view is on, or the one the stepper was going to in a page
   * state it came to (Previous lands on the last one). When it changes, this
   * view goes to it.
   */
  start?: number;
  /** Told the element Previous / Next went to in this code, so the caller's
   *  other view can follow (the page inspector's one element, in both views). */
  onMove?: (index: number) => void;
  /**
   * The page's other page states, when the stepper goes through those too, as
   * in Page view (FlaggedStepper says why). Left out, it stays in this code.
   */
  across?: {
    /** The page state this code is of: a new one starts at ``start``. */
    state: string;
    /** Flagged elements in the page states before this one, and after it. */
    before: number;
    after: number;
    /** Go to element ``index`` of the page, counted across its page states. */
    onLeave: (index: number) => void;
    busy: boolean;
    more: boolean;
  };
  className?: string;
}) {
  const formatted = useMemo(() => formatDom(html, locate), [html, locate]);
  const { lines, marked, markStarts, truncated } = formatted;
  const lineTexts = useMemo(() => plainLines(lines), [lines]);
  // The first line of the window the text field holds. The ref is ahead of
  // the state while a move waits for its render.
  const [windowStart, setWindowStart] = useState(0);
  const windowRef = useRef(0);
  const { text, starts } = useMemo(() => {
    const end = Math.min(lineTexts.length, windowStart + WINDOW);
    const lineStarts: number[] = [];
    let at = 0;
    for (let index = windowStart; index < end; index += 1) {
      lineStarts.push(at);
      at += lineTexts[index].length + 1;
    }
    return { text: lineTexts.slice(windowStart, end).join("\n"), starts: lineStarts };
  }, [lineTexts, windowStart]);
  // Where to put the cursor once a moved window has rendered.
  const pendingRef = useRef<{ line: number; column: number } | null>(null);
  // Where the cursor goes when the field next takes focus. Chromium does not
  // keep a cursor set while the field is unfocused once it has had focus
  // (reading it back gives 0, and focus brings back an older place), so
  // Previous / Next record it here and focus applies it.
  const desiredRef = useRef<{ line: number; column: number } | null>(null);
  const followRef = useRef<() => void>(() => {});
  useEffect(() => onMarked?.(marked), [marked, onMarked]);
  // Which flagged element the reader is on, for Previous / Next. Starts on
  // ``start`` (the first when there is none) and goes back to it when the
  // capture or ``start`` changes. A page state the stepper came to starts
  // where it was going: Previous lands on the last one.
  // It is reset while rendering, not in an effect: an effect runs after the
  // new code is on screen, and that one render would number the old place
  // against the new page state's start. Stepping into a page state from its
  // left side then read as the page's last element, Next was disabled for
  // that render, and a disabled button loses focus to the page (SC 2.4.3
  // Focus Order, Level A). React's pattern for this: "Adjusting some state
  // when a prop changes", https://react.dev/learn/you-might-not-need-an-effect.
  const stateShown = across?.state;
  const startAt = Math.max(0, Math.min(start ?? 0, markStarts.length - 1));
  const [current, setCurrent] = useState(startAt);
  const [placedFor, setPlacedFor] = useState({ html, stateShown, startAt });
  if (placedFor.html !== html || placedFor.stateShown !== stateShown || placedFor.startAt !== startAt) {
    setPlacedFor({ html, stateShown, startAt });
    setCurrent(startAt);
  }
  // This code's elements, as counted across the page's page states.
  const before = across?.before ?? 0;
  const total = before + markStarts.length + (across?.after ?? 0);

  const scrollRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const virtualizer = useVirtualizer({
    count: lines.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW,
    overscan: 40,
  });
  const items = virtualizer.getVirtualItems();
  const startLine = markStarts[startAt] ?? -1;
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

  /**
   * Put the text cursor on a line of the whole page code (not of the
   * window), at a column, moving the window first when the line is outside
   * it or near an edge that has more code beyond it.
   */
  const moveCaret = useCallback(
    (wanted: number, column: number) => {
      const editor = editorRef.current;
      if (!editor || lines.length === 0) return;
      const line = Math.max(0, Math.min(lines.length - 1, wanted));
      desiredRef.current = document.activeElement === editor ? null : { line, column };
      const start = windowRef.current;
      const tooHigh = line < start || (start > 0 && line < start + MARGIN);
      const tooLow =
        line >= start + WINDOW || (start + WINDOW < lines.length && line >= start + WINDOW - MARGIN);
      if (tooHigh || tooLow) {
        const next = Math.max(0, Math.min(Math.max(0, lines.length - WINDOW), line - WINDOW / 2));
        if (next !== start) {
          windowRef.current = next;
          pendingRef.current = { line, column };
          setWindowStart(next);
          setCaretLine(line);
          return;
        }
      }
      const at = starts[line - start] + Math.min(column, lineTexts[line].length);
      editor.setSelectionRange(at, at);
      setCaretLine(line);
    },
    [lineTexts, lines.length, starts],
  );

  /** Put the text cursor at the start of a line's code, after its indent. */
  const placeCaret = useCallback(
    (line: number) => moveCaret(line, INDENT.length * (lines[line]?.depth ?? 0)),
    [lines, moveCaret],
  );

  // A moved window has rendered: put the cursor back where it was asked to
  // be, then follow it.
  useLayoutEffect(() => {
    const pending = pendingRef.current;
    const editor = editorRef.current;
    if (!pending || !editor) return;
    pendingRef.current = null;
    const at = starts[pending.line - windowStart] + Math.min(pending.column, lineTexts[pending.line].length);
    editor.setSelectionRange(at, at);
    followRef.current();
  }, [lineTexts, starts, windowStart]);

  /** Follow the text cursor: its line, the scroll, and the status. */
  const follow = useCallback(() => {
    const editor = editorRef.current;
    if (!editor) return;
    if (pendingRef.current) return;
    const offset = editor.selectionDirection === "backward" ? editor.selectionStart : editor.selectionEnd;
    const local = Math.max(0, lastAtOrBefore(starts, offset));
    const line = windowRef.current + local;
    setCaretLine(line);
    if (document.activeElement !== editor) return;
    // Near an edge of the window with more code beyond it: move the window
    // (only with no text selected, which a move would drop).
    const start = windowRef.current;
    if (
      editor.selectionStart === editor.selectionEnd &&
      ((start > 0 && line < start + MARGIN) || (start + WINDOW < lines.length && line >= start + WINDOW - MARGIN))
    ) {
      moveCaret(line, offset - starts[local]);
      return;
    }
    virtualizer.scrollToIndex(line, { align: "auto" });
    const block = blockOf(line);
    if (block === blockRef.current) return;
    setSaid(
      block >= 0
        ? `Flagged element ${before + block + 1} of ${total}${block === current ? ", the one you are on" : ""}`
        : `Out of flagged element ${before + blockRef.current + 1} of ${total}`,
    );
    blockRef.current = block;
  }, [before, blockOf, current, lines.length, moveCaret, starts, total, virtualizer]);
  followRef.current = follow;

  // Every change to the text is cancelled at the browser's own beforeinput
  // event, which covers typing, Enter, Backspace, Delete, cut, paste and
  // drop. React's onBeforeInput is not that event and misses Enter and
  // Backspace; React then put the text back and threw the cursor to the end.
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    const block = (event: Event) => event.preventDefault();
    editor.addEventListener("beforeinput", block);
    return () => editor.removeEventListener("beforeinput", block);
  }, []);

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

  /** Go to element ``index`` of the page; one in another page state is the caller's. */
  const goTo = (index: number) => {
    const here = index - before;
    if (across && (here < 0 || here >= markStarts.length)) {
      across.onLeave(index);
      return;
    }
    const bounded = Math.max(0, Math.min(markStarts.length - 1, here));
    setCurrent(bounded);
    placeCaret(markStarts[bounded]);
    virtualizer.scrollToIndex(markStarts[bounded], { align: "center" });
    onMove?.(bounded);
  };
  // Land on the flagged markup as soon as the source is shown: nobody should
  // have to scroll a 40,000-line document to find one element. The text
  // cursor starts there too.
  useEffect(() => {
    if (startLine >= 0) {
      placeCaret(startLine);
      virtualizer.scrollToIndex(startLine, { align: "center" });
    } else {
      placeCaret(0);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startLine, html, stateShown]);

  // Page Up and Page Down move by the rows the box shows, keeping the
  // column, as an editor does; left to the browser, a one-row field would
  // move one line. Ctrl+Home and Ctrl+End go to the start and end of the
  // whole page code, not of the window the field holds.
  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.altKey || event.metaKey || event.shiftKey) return;
    const editor = event.currentTarget;
    const local = Math.max(0, lastAtOrBefore(starts, editor.selectionStart));
    const line = windowRef.current + local;
    const column = editor.selectionStart - starts[local];
    if (event.ctrlKey && (event.key === "Home" || event.key === "End")) {
      event.preventDefault();
      const last = lines.length - 1;
      if (event.key === "Home") moveCaret(0, 0);
      else moveCaret(last, lineTexts[last]?.length ?? 0);
      if (!pendingRef.current) follow();
      return;
    }
    if (event.ctrlKey || (event.key !== "PageDown" && event.key !== "PageUp")) return;
    event.preventDefault();
    const page = Math.max(1, Math.floor((scrollRef.current?.clientHeight ?? ROW) / ROW) - 1);
    moveCaret(line + (event.key === "PageDown" ? page : -page), column);
    if (!pendingRef.current) follow();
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

  const controls = (
    <>
      {markStarts.length > 0 && (
        // Previous / Next step through the flagged elements in document
        // order; the count between them says where you are. One element
        // still gets a single "Jump" so the control matches the job.
        <FlaggedStepper
          count={total}
          index={before + current}
          onGo={goTo}
          busy={across?.busy}
          more={across?.more}
        />
      )}
      <Button type="button" size="sm" className="min-h-target" onClick={copy} aria-live="polite">
        {copied ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
        {copied ? "Copied" : "Copy page code"}
      </Button>
    </>
  );

  return (
    <div className={cn("flex min-w-0 flex-col gap-2", className)}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-2xs text-fg-muted">
          {lines.length.toLocaleString()} lines
          {truncated ? " (only these lines are shown; the page code goes on past the last one)" : ""}
        </span>
        {!controlsIn && <span className="ml-auto flex flex-wrap gap-2">{controls}</span>}
      </div>
      {controlsIn && createPortal(controls, controlsIn)}
      <label id={labelId} htmlFor={`${labelId}-code`} className="sr-only">
        Page code (DOM)
      </label>
      <span id={hintId} hidden>
        You can read this code but not change it. Use the arrow keys to read it line by line. You hear when you move
        into or out of a flagged element. The field holds {WINDOW} lines at a time, and they change as you move.
      </span>
      <StatusMessage className="sr-only">{said}</StatusMessage>
      <div
        ref={scrollRef}
        // Out of the Tab order: Firefox otherwise makes the scrolling box a
        // Tab stop of its own, before the text field that drives it.
        tabIndex={-1}
        className="max-h-[70vh] overflow-auto rounded-2xs border border-edge bg-surface-muted font-mono text-2xs leading-relaxed text-fg focus-within:shadow-focus"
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
            onFocus={() => {
              blockRef.current = -1;
              setEditing(true);
              const desired = desiredRef.current;
              if (desired) moveCaret(desired.line, desired.column);
              if (!pendingRef.current) follow();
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
