import type { KeyboardEvent } from "react";

/**
 * For a button whose press saves something: holding Enter presses a button
 * again and again, and one hold is one press.
 */
export const ONE_PRESS = {
  type: "button",
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Enter" && event.repeat) event.preventDefault();
  },
} as const;
