import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { FindingStatus } from "../api/types";
import { STATUS_OPTIONS, STATUS_OPTION_LABEL } from "../lib/terms";
import { requestStatusRationale } from "../statusDecision";
import { Button, Select, StatusMessage } from "./ui";

/** What each kind of group holds, and the saved lists a change makes out of date. */
const KINDS = {
  image: {
    save: api.bulkSetStatus,
    noun: "images in",
    stale: ["grouped-findings", "findings", "scan"],
  },
  rule: {
    save: api.bulkSetA11yStatus,
    noun: "occurrences of",
    stale: ["a11y-by-rule", "a11y-rollup", "a11y-drill"],
  },
} as const;

/**
 * One status for every item of a group: the images of an issue type
 * (routes/GroupedFindings.tsx) and the occurrences of a rule
 * (routes/A11yByRule.tsx). Until 2026-12-08 each had its own copy.
 *
 * A status that needs a reason asks for one first, and the question names how
 * many items the change will touch and which group: more care than for one
 * item, because one press changes more (error prevention, as in SC 3.3.4).
 *
 * The button is `busy`, not `disabled`, while the server answers. Disabled, it
 * lost focus, and when the answer was "no" Orca said only the page's title,
 * never the error (heard 2026-12-08). SC 2.4.3 Focus Order (Level A).
 */
export function BulkStatusBar({
  scanId,
  findingIds,
  groupLabel,
  kind,
}: {
  scanId: number;
  findingIds: number[];
  groupLabel: string;
  kind: keyof typeof KINDS;
}) {
  const { save, noun, stale } = KINDS[kind];
  const qc = useQueryClient();
  const [target, setTarget] = useState<FindingStatus>("reviewing");
  const mutation = useMutation({
    mutationFn: ({ next, rationale }: { next: FindingStatus; rationale: string }) =>
      save(findingIds, next, rationale || undefined),
    onSuccess: () => {
      for (const list of stale) void qc.invalidateQueries({ queryKey: [list, scanId] });
    },
  });
  const onApply = () => {
    // A new change takes away what the last one said: after a cancelled
    // reason, "Status changed for 10" from the change before stayed beside
    // the button, as if this one had worked (heard 2026-12-08; the
    // developer's choice, 2026-12-09). SC 4.1.3 Status Messages (Level AA):
    // a message must be true of now.
    mutation.reset();
    const rationale = requestStatusRationale(
      target,
      `all ${findingIds.length} ${noun} "${groupLabel}"`,
    );
    if (rationale === null) return;
    mutation.mutate({ next: target, rationale });
  };

  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 rounded-xs border border-border bg-surface-muted/40 px-3 py-2 text-sm">
      <Select
        id={`bulk-status-${kind}-${findingIds[0] ?? "empty"}`}
        label="New status for all:"
        // At 320 px the longest status ran out of its box and was cut off by
        // the card. Above the menu, the label leaves it room (SC 1.4.10
        // Reflow, Level AA).
        stacked="when-narrow"
        value={target}
        onChange={(next) => setTarget(next as FindingStatus)}
        disabled={mutation.isPending || findingIds.length === 0}
        options={STATUS_OPTIONS.map((s) => ({ value: s, label: STATUS_OPTION_LABEL[s] }))}
      />
      <Button
        type="button"
        variant="primary"
        onClick={onApply}
        busy={mutation.isPending}
        disabled={findingIds.length === 0}
      >
        {mutation.isPending ? "Changing…" : `Change status of all ${findingIds.length}`}
      </Button>
      {mutation.isSuccess && (
        <StatusMessage as="span" className="text-xs text-fg-subtle">
          Status changed for {mutation.data?.updated ?? 0}
        </StatusMessage>
      )}
      {/* What happened and what to do, then the server's own words, as
          Delete says it ("The report was not deleted. Try again. Details:
          …"). It was the server's words alone, such as "Made-up failure.",
          which do not say that nothing changed (the developer's choice,
          2026-12-09). Plain language: lead with the main point. */}
      {mutation.isError && (
        <span className="text-xs text-sev-critical" role="alert">
          The status was not changed. Try again.
          {mutation.error instanceof Error && mutation.error.message
            ? ` Details: ${mutation.error.message}`
            : ""}
        </span>
      )}
    </div>
  );
}
