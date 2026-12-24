/** The types of `<input>` that take no text, so a key pressed there types nothing. */
const TAKES_NO_TEXT = new Set(["button", "checkbox", "color", "file", "image", "radio", "range", "reset", "submit"]);

/**
 * Whether a key pressed on ``target`` types a character: a text box, or a menu
 * that finds a choice by its letters. Every keyboard shortcut that types one
 * asks first, and does nothing there: "?" and 0 to 5, and Alt+1 to 3, which
 * type characters on a Mac ("#" is Option+3 on a British keyboard). Until
 * 2026-12-23 those three left the page in the middle of a note.
 *
 * The app's own menu (`Select` in components/ui.tsx) is not one of them, though
 * it finds a choice by what is typed. No status begins with a digit, and the
 * words under the status menu say to press a number key: with focus on that
 * menu, the key has to work.
 */
export function isTyping(target: EventTarget | null): boolean {
  if (target instanceof HTMLInputElement) return !TAKES_NO_TEXT.has(target.type);
  return target instanceof HTMLElement && (target.isContentEditable || /^(TEXTAREA|SELECT)$/.test(target.tagName));
}
