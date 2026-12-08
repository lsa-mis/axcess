import { Fragment } from "react";

/** Offer a line break after each dot and slash, so a long host wraps
 *  between its labels instead of mid-word. Inside a button or a link, hide
 *  this from screen readers and give the whole address in hidden text (as
 *  Reports' site rows do): each break becomes a space in the control's name. */
export default function BreakableUrl({ text }: { text: string }) {
  const parts = text.split(/(?<=[./])/);
  return (
    <>
      {parts.map((part, index) => (
        <Fragment key={index}>
          {part}
          {index < parts.length - 1 && <wbr />}
        </Fragment>
      ))}
    </>
  );
}
