import AlfaEvidenceNote from "../components/AlfaEvidenceNote";
import ImpactChip from "../components/ImpactChip";
import { Link, useParams, useSearchParams } from "react-router";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronRight,
  ExternalLink,
  Info,
  Lightbulb,
} from "lucide-react";
import { useMemo, useState } from "react";
import { api } from "../api/client";
import {
  Button,
  Card,
  ElementCode,
  EmptyState,
  GroupToggle,
  LinkButton,
  PageHeader,
  PageLink,
  pageEvidencePath,
  Select,
  StatCard, StatusMessage } from "../components/ui";
import StatusChangeMessage from "../components/StatusChangeMessage";
import { withoutUserinfo } from "../components/ReportCrumb";
import type {
  A11yRuleGroup,
  A11yRuleGroupFinding,
  FindingStatus,
} from "../api/types";
import { PagedTable, usePagedRows } from "../components/TablePagination";
import {
  Cell,
  ColumnHeader,
  Row,
  Table,
  TableBar,
  TableHead,
  TableRegion,
  TableStatus,
} from "../components/table/Table";
import { ActiveFilters, FilterMenu, activeFilterItems, type FilterGroup } from "../components/table/FilterMenu";
import { decisionsChanged, requestStatusRationale } from "../statusDecision";
import { useScanQuery } from "../hooks/useScanQuery";
import { CHECK_LABEL, OPENS_NEW_WINDOW, REVIEW_TYPE_LABEL, STATUS_LABEL, STATUS_OPTION_LABEL } from "../lib/terms";

const STATUS_OPTIONS: FindingStatus[] = [
  "new",
  "reviewing",
  "in_progress",
  "remediated",
  "accepted_risk",
  "false_positive",
];

/**
 * WCAG DOM-engine findings, grouped by rule, the actionable cut.
 *
 * The existing /a11y route groups by WCAG SC (the *reporting* axis: "we
 * fail 1.4.3 on 47 pages"). This one groups by axe `rule_id` (the
 * *fixing* axis: "color-contrast fails 800 times, one CSS class").
 * Bulk-status lives per group: one decision touches every violation
 * of one rule.
 */
export default function A11yByRuleRoute() {
  const { scanId } = useParams<{ scanId: string }>();
  const id = Number(scanId);
  const [params, setParams] = useSearchParams();
  const rawStatus = params.get("status") ?? "";
  const status = (
    STATUS_OPTIONS.includes(rawStatus as FindingStatus) ? rawStatus : ""
  ) as FindingStatus | "";

  const { data: scan, error: scanError } = useScanQuery(id);
  const { data, isLoading } = useQuery({
    queryKey: ["a11y-by-rule", id, status],
    queryFn: () => api.getA11yByRule(id, status || undefined),
    // A new status keeps this scan's groups on screen while it loads, so
    // the Filter menu, and the focus in it, stay where they were.
    placeholderData: (previous, query) => query?.queryKey[1] === id ? keepPreviousData(previous) : undefined,
    enabled: Number.isFinite(id),
  });

  const setStatusParam = (value: FindingStatus | "") => {
    const next = new URLSearchParams(params);
    if (value) next.set("status", value);
    else next.delete("status");
    setParams(next);
  };

  if (scanError) {
    return (
      <Card className="p-4 text-sm text-sev-critical">
        {scanError instanceof Error ? scanError.message : String(scanError)}
      </Card>
    );
  }
  if (!scan || !data || isLoading) {
    return <div className="text-fg-muted">Loading…</div>;
  }

  const { coverage, groups } = data;
  const filters: FilterGroup[] = [
    {
      key: "status",
      label: "Status",
      value: status,
      options: [
        { value: "", label: "All" },
        ...STATUS_OPTIONS.map((s) => ({ value: s, label: STATUS_OPTION_LABEL[s] })),
      ],
    },
  ];

  return (
    <>
      <PageHeader
        title="Rule check issues by rule"
        subtitle={withoutUserinfo(scan.seed_url)}
        actions={
          <LinkButton to={`/scans/${scan.id}/a11y`} variant="secondary">
            Group by WCAG criterion
            <ChevronRight className="h-4 w-4" aria-hidden />
          </LinkButton>
        }
      />

      <Card
        className="mb-4 bg-umich-blue/10 p-4"
        role="note"
      >
        <div className="flex items-start gap-3">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-umich-blue" aria-hidden />
          <p className="max-w-measure text-sm text-fg">
            <strong>How this page groups issues.</strong> Each issue type is
            one rule from one check. This view helps you <em>plan fixes</em>. For
            example, the <code>color-contrast</code> rule may fail 800 times.
            Often one style (CSS class) in one page template causes all of
            them, so one fix solves all 800. To report by requirement,{" "}
            <Link
              to={`/scans/${scan.id}/a11y`}
              className="text-umich-blue underline underline-offset-2"
            >
              group by WCAG criterion
            </Link>{" "}
            instead. That view answers &ldquo;which WCAG criteria have
            problems?&rdquo;
          </p>
        </div>
      </Card>

      <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-3">
        {/* Issue types first, then issue occurrences: the order and the
            words the developer set on 2026-10-30 for every screen that shows
            both counts (it was occurrences first from 2026-10-26). Why the
            words changed: docs/plain-language.md, "Why "occurrence" and
            "issue type"". */}
        <StatCard label="Issue types" value={groups.length} />
        <StatCard label="Issue occurrences (axe)" value={coverage.axe_violations_total} />
        <StatCard label="Failed (Alfa)" value={coverage.alfa_failed_total} />
        <StatCard label={`${REVIEW_TYPE_LABEL.expert_review} (Alfa)`} value={coverage.alfa_cant_tell_total} />
        <StatCard
          label="Pages checked (axe)"
          value={coverage.axe_pages_scanned}
          hint={`of ${coverage.pages_total}`}
        />
      </div>

      {/* One Filter menu for every rule table below: the status narrows
          them all. */}
      <Card className="mb-4">
        <TableBar
          footer={<ActiveFilters items={activeFilterItems(filters)} onClear={() => setStatusParam("")} />}
        >
          <FilterMenu
          label="Filter issues"
            groups={filters}
            onChange={(_key, value) => setStatusParam(value as FindingStatus | "")}
            onReset={() => setStatusParam("")}
          />
        </TableBar>
        <TableStatus className="border-b-0">
          {groups.length.toLocaleString()} {groups.length === 1 ? "issue type" : "issue types"}.
        </TableStatus>
      </Card>

      {groups.length === 0 ? (
        <EmptyState
          title={
            status
              ? "No issues have this status"
              : "The rule checks found no issues to review"
          }
          message={
            status
              ? "Clear the filters to see issues with other statuses."
              : coverage.axe_pages_scanned === 0 && coverage.alfa_pages_scanned === 0
                ? "No rule check ran in this scan. Start a new scan and choose Rule check (axe), Rule check (Alfa), or both."
                : "The rule checks you chose found nothing to keep. A person still needs to test the site by hand. Automated checks alone cannot show that a site meets WCAG."
          }
        />
      ) : (
        <div className="space-y-3">
          {groups.map((g, i) => (
            <RuleGroupCard
              key={`${g.pipeline}:${g.rule_id}:${g.outcome_group ?? "all"}`}
              group={g}
              defaultOpen={i < 2}
              scanId={id}
            />
          ))}
        </div>
      )}
    </>
  );
}

function RuleGroupCard({
  group,
  defaultOpen,
  scanId,
}: {
  group: A11yRuleGroup;
  defaultOpen: boolean;
  scanId: number;
}) {
  const [open, setOpen] = useState(defaultOpen);
  // One table per rule, so the page is kept per card rather than in the URL.
  // A new row set (a status filter, a bulk update) starts it over.
  const resetKey = useMemo(() => group.finding_ids.join(","), [group.finding_ids]);
  const paged = usePagedRows(group.finding_ids, { local: true, resetKey });
  // Loads only the rows on screen. With every row of every rule, a report of
  // 145,258 occurrences was 193 MB, and the screen could be used after 3.6
  // seconds, not 0.9 (measured 2026-12-24). Every id is here from the start,
  // so the pager counts them all and "Change status of all" changes exactly
  // those. Rejected: every row of a rule when its card opens, because one
  // rule can have 50,005.
  const rows = useQuery({
    queryKey: ["a11y-by-rule", scanId, "rows", paged.pageRows],
    queryFn: () => api.getA11yByRuleFindings(scanId, paged.pageRows),
    // The old rows stay while the next page loads, and the pager waits, as on
    // Pages visited (routes/PagesVisited.tsx): the table does not jump.
    placeholderData: (previous, query) => query?.queryKey[1] === scanId ? keepPreviousData(previous) : undefined,
    enabled: open,
  });

  return (
    <Card className="overflow-hidden">
      <GroupToggle
        open={open}
        onToggle={() => setOpen((v) => !v)}
        facts={
          <>
            <strong className="text-fg">{group.violation_count}</strong>{" "}
            occurrence{group.violation_count !== 1 ? "s" : ""} on{" "}
            <strong className="text-fg">{group.page_count}</strong> page
            {group.page_count !== 1 ? "s" : ""}
          </>
        }
      >
        {group.impact && <ImpactChip value={group.impact} />}
        <span className="rounded-full bg-surface-muted px-2 py-0.5 text-xs font-semibold text-fg-muted">
          {CHECK_LABEL[group.pipeline] ?? group.pipeline}
        </span>
        {group.pipeline === "alfa" && group.outcome_group && (
          <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${group.outcome_group === "failed" ? "bg-sev-critical-bg text-sev-critical" : "bg-sev-minor-bg text-sev-minor"}`}>
            {group.outcome_group === "failed" ? "Failed a standard test (ACT)" : `${REVIEW_TYPE_LABEL.expert_review} (Alfa cannot tell)`}
          </span>
        )}
        {/* Breaks inside the name only when one word is wider than the card. */}
        <code className="min-w-0 font-mono text-base font-semibold text-fg [overflow-wrap:anywhere]">
          {group.rule_id}
        </code>
        {group.wcag_sc && (
          <span className="text-sm text-fg-muted">
            WCAG {group.wcag_sc}
            {group.wcag_level && ` · Level ${group.wcag_level}`}
          </span>
        )}
      </GroupToggle>

      {open && (
        <div className="border-t border-border px-4 py-3">
          {group.help && (
            <div className="mb-3 rounded-xs border border-edge bg-umich-blue/[0.08] px-4 py-3">
              <div className="flex items-start gap-2">
                <Lightbulb
                  className="mt-0.5 h-4 w-4 shrink-0 text-umich-blue"
                  aria-hidden
                />
                <p className="text-sm text-fg">
                  <strong>{group.pipeline === "alfa" ? "What the Alfa rule says:" : "What the rule says:"}</strong> {group.help}
                  {group.help_url && (
                    <>
                      {" "}
                      <a
                        href={group.help_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-umich-blue underline underline-offset-2"
                      >
                        About this rule <ExternalLink className="h-3 w-3" aria-hidden />
                        {/* Which rule, so the link names its destination by
                            itself (SC 2.4.9 Link Purpose (Link Only), Level
                            AAA; WCAG technique C7). */}
                        <span className="sr-only">, {group.rule_id} ({OPENS_NEW_WINDOW})</span>
                      </a>
                    </>
                  )}
                </p>
              </div>
            </div>
          )}

          <div className="mb-2 text-xs text-fg-muted">
            <strong className="text-fg">Status:</strong>{" "}
            {Object.entries(group.status_breakdown)
              .filter(([, v]) => v > 0)
              .map(([k, v]) => `${STATUS_LABEL[k as FindingStatus] ?? k} (${v})`)
              .join(" · ") || "None"}
          </div>
          {group.engine_outcomes.cant_tell > 0 && (
            <p className="mb-2 text-xs text-fg-muted">
              <strong className="text-fg">{REVIEW_TYPE_LABEL.expert_review}:</strong> For{" "}
              {group.engine_outcomes.cant_tell} occurrence
              {group.engine_outcomes.cant_tell === 1 ? "" : "s"},{" "}
              {group.pipeline === "alfa" ? (
                <>
                  Alfa could not tell (<code>cantTell</code>)
                </>
              ) : (
                <>axe could not tell (axe calls it &ldquo;needs review&rdquo;)</>
              )}{" "}
              if the rule passed. A person needs to
              check {group.engine_outcomes.cant_tell === 1 ? "it" : "them"}.{" "}
              {group.engine_outcomes.cant_tell === 1 ? "It does" : "They do"} not
              show that the page fails WCAG.
            </p>
          )}

          <RuleBulkBar
            findingIds={group.finding_ids}
            ruleId={group.rule_id}
          />

          <PagedTable
            pagination={{
              label: `${group.rule_id} occurrences`,
              noun: "occurrences",
              ...paged,
              disabled: rows.isPlaceholderData,
            }}
          >
            {rows.isError ? (
              <p className="px-4 py-6 text-sm text-sev-critical" role="alert">
                These occurrences could not load. Nothing in the saved report has changed. Reload the
                page to try again.
              </p>
            ) : !rows.data ? (
              <StatusMessage className="px-4 py-6 text-sm text-fg-muted">Loading occurrences…</StatusMessage>
            ) : (
              <TableRegion label={`${group.rule_id} occurrences table`} busy={rows.isPlaceholderData}>
                <Table caption={`${group.rule_id} occurrences`}>
                  <TableHead>
                    <tr>
                      <ColumnHeader>Page</ColumnHeader>
                      <ColumnHeader>Element code (HTML)</ColumnHeader>
                      <ColumnHeader>Status</ColumnHeader>
                    </tr>
                  </TableHead>
                  <tbody>
                    {rows.data.findings.map((f, index) => (
                      <FindingRow
                        key={f.id}
                        finding={f}
                        index={(paged.page - 1) * paged.pageSize + index}
                        scanId={scanId}
                        ruleId={group.rule_id}
                      />
                    ))}
                  </tbody>
                </Table>
              </TableRegion>
            )}
          </PagedTable>
        </div>
      )}
    </Card>
  );
}

function FindingRow({
  finding,
  index,
  scanId,
  ruleId,
}: {
  finding: A11yRuleGroupFinding;
  /** Position across pages, for the row stripe. */
  index: number;
  scanId: number;
  ruleId: string;
}) {
  return (
    <Row index={index}>
      <Cell className="max-w-xs">
        <PageLink
          pageId={finding.page_id}
          scanId={scanId}
          pageUrl={finding.page_url}
          pageTitle={finding.page_title}
          selector={finding.target_selector}
          occurrenceId={finding.id}
          snippet={finding.html_snippet}
          origin="Rule check issues by rule"
          context={ruleId}
          backTo={`/scans/${scanId}/a11y/by-rule`}
        />
      </Cell>
      <Cell>
        {/* The code, not the locator: why, ElementCode in components/ui.tsx. */}
        <ElementCode snippet={finding.html_snippet} />
        <AlfaEvidenceNote evidence={finding} />
        <Link className="report-link inline-flex min-h-target items-center text-xs" to={pageEvidencePath({ scanId, pageId: finding.page_id, origin: "Rule check issues by rule", backTo: `/scans/${scanId}/a11y/by-rule`, hash: `#finding-${finding.id}` })}>
          Open the evidence for this occurrence
          {/* Which occurrence, by page and ID, for the same reason as
              PageLink's context (SC 2.4.9 Link Purpose (Link Only), Level
              AAA; WCAG technique C7). The ID makes it unique. It named the
              element by its locator too, until locators left the screens
              (see ElementCode in components/ui.tsx). */}
          <span className="sr-only">
            {" "}on {finding.page_title?.trim() || finding.page_url}, occurrence {finding.id}
          </span>
        </Link>
        {finding.failure_summary && (
          <div className="mt-1 text-2xs text-fg-muted">
            {finding.failure_summary}
          </div>
        )}
      </Cell>
      <Cell className="text-xs">{STATUS_LABEL[finding.status]}</Cell>
    </Row>
  );
}

function RuleBulkBar({
  findingIds,
  ruleId,
}: {
  findingIds: number[];
  ruleId: string;
}) {
  const qc = useQueryClient();
  const [target, setTarget] = useState<FindingStatus>("reviewing");
  // The ids go with the change: these are the ones the dialog named, and the
  // list can be another by the time it is answered (a new filter, a reload).
  const mutation = useMutation({
    mutationFn: ({ ids, next, rationale }: { ids: number[]; next: FindingStatus; rationale: string }) =>
      api.bulkSetA11yStatus(ids, next, rationale || undefined),
    onSuccess: () => decisionsChanged(qc),
  });
  const onApply = async () => {
    mutation.reset();
    const rationale = await requestStatusRationale(
      target,
      `${findingIds.length === 1 ? "1 occurrence" : `all ${findingIds.length.toLocaleString()} occurrences`} of “${ruleId}”`,
      findingIds,
    );
    if (rationale === null) return;
    mutation.mutate({ ids: findingIds, next: target, rationale });
  };

  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 rounded-xs border border-edge bg-surface-subtle px-3 py-2 text-sm">
      <Select
        id={`rule-bulk-${ruleId}`}
        label="New status for all:"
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
        {mutation.isPending
          ? "Changing…"
          : `Change status of all ${findingIds.length.toLocaleString()}`}
      </Button>
      <StatusChangeMessage
        count={mutation.variables?.ids.length ?? 0}
        noun="occurrence"
        changing={mutation.isPending}
        changed={mutation.data?.updated}
      />
      {mutation.isError && (
        <span className="text-xs text-sev-critical" role="alert">
          {mutation.error instanceof Error
            ? mutation.error.message
            : "Status not changed. Try again."}
        </span>
      )}
    </div>
  );
}
