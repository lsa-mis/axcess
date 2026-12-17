import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import { api } from "../api/client";
import ReportUnavailable, { BadSignInScanNumber } from "../components/ReportUnavailable";
import { Card, LinkButton, PageHeader } from "../components/ui";
import {
  protectedQueryKey,
  useProtectedIdentityContext,
} from "../hooks/useProtectedIdentityContext";
import { PagedTable, usePagedRows } from "../components/TablePagination";
import {
  Cell,
  ColumnHeader,
  Row,
  Table,
  TableHead,
  TableRegion,
} from "../components/table/Table";
import { CHECK_LABEL, REVIEW_TYPE_LABEL } from "../lib/terms";
import type { ProtectedIssueIndexGroup } from "../api/types";

const SOURCE_LABEL: Record<ProtectedIssueIndexGroup["source_layer"], string> = {
  axe: CHECK_LABEL.axe,
  alfa: CHECK_LABEL.alfa,
  keyboard: CHECK_LABEL.keyboard,
  responsive: CHECK_LABEL.responsive,
  focus: CHECK_LABEL.focus,
  protected_image: CHECK_LABEL.protected_image,
  unavailable: "Check not recorded",
};

/** What each automatic result reads as in the Result column. */
const RESULT_LABEL: Record<string, string> = {
  failed: "Failed",
  cant_tell: REVIEW_TYPE_LABEL.expert_review,
  critical: "Critical",
  serious: "Serious",
  moderate: "Moderate",
  minor: "Minor",
};

/**
 * A deliberately aggregate-only review surface for protected reports. It is
 * not a replacement for page evidence: protected URLs, selectors, snippets,
 * screenshots, and OCR/VLM output are intentionally never rendered here.
 */
export default function ProtectedIssueIndexRoute() {
  const { scanId } = useParams<{ scanId: string }>();
  const id = Number(scanId);
  const protectedIdentity = useProtectedIdentityContext();
  const index = useQuery({
    queryKey: protectedQueryKey(
      "issue-index",
      protectedIdentity.fingerprint,
      id,
    ),
    queryFn: () => api.getProtectedIssueIndex(id),
    enabled:
      Number.isSafeInteger(id) && id > 0 && protectedIdentity.mayShow,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
  });
  const groups = useMemo(() => index.data?.groups ?? [], [index.data]);
  const resetKey = useMemo(
    () => groups.map((group) => `${group.source_layer}:${group.rule_id}:${group.engine_outcome}`).join(","),
    [groups],
  );
  const paged = usePagedRows(groups, { resetKey });

  if (!Number.isSafeInteger(id) || id <= 0) {
    return <BadSignInScanNumber />;
  }
  if (protectedIdentity.isChecking && !protectedIdentity.mayShow) {
    return (
      <p aria-live="polite" className="text-sm text-fg-muted">
        Checking that you can open this sign-in scan…
      </p>
    );
  }
  if (!protectedIdentity.mayShow) {
    return <ReportUnavailable error={protectedIdentity.error} access />;
  }
  if (index.error) return <ReportUnavailable error={index.error} />;

  return (
    <>
      <PageHeader
        crumbs={[
          { label: "Reports", to: "/scans" },
          { label: `Sign-in scan #${id}`, to: `/scans/${id}/protected` },
          { label: "Issues" },
        ]}
        title="Sign-in scan issues"
        subtitle="Possible problems the automatic checks found, grouped by rule. Page addresses are hidden. An expert needs to confirm each one."
        actions={<LinkButton to={`/scans/${id}/protected`} variant="secondary">Sign-in scan</LinkButton>}
      />

      {/* "Loading…" only before the first answer. The issues are asked for again
          each time the reader comes back to this browser tab, and the table
          stays in place then. Until 2026-12-17 "Loading…" took its place: focus
          fell to nothing and a screen reader lost its line. Manual checks does
          the same, and says why the old person's data never shows
          (ProtectedManualChecks). SC 2.4.3 Focus Order (Level A). */}
      {index.isLoading && <p aria-live="polite" className="text-sm text-fg-muted">Loading sign-in scan issues…</p>}
      {index.data && (
        <>
          <Card className="mb-4 bg-umich-blue/10 p-4 text-sm text-fg">
            <p>
              Each row is an issue type: possible problems that one automatic check found for one rule. It does not prove
              that the site passes or fails the Web Content Accessibility Guidelines (WCAG).
              Check each one yourself before you assign a fix. Use the approved account and
              only the approved pages.
            </p>
            <p className="mt-2 text-fg-muted">
              This page leaves out affected page addresses and detailed evidence on purpose.
              {index.data.evidence_available
                ? " This version does not accept or show attachments. Check each issue with the approved account and pages."
                : " The time for keeping detailed results has ended. Only these issue counts remain."}
            </p>
          </Card>
          {index.data.groups.length === 0 ? (
            <Card className="p-5 text-sm text-fg-muted">
              No issues are saved yet. This does not prove that the site is accessible.
              Complete the manual checks. Then review what was checked and what the checks cannot find.
            </Card>
          ) : (
            <Card>
              <PagedTable pagination={{ label: "Sign-in scan issues", noun: "issue types", ...paged }}>
                <TableRegion label="Sign-in scan issues table">
                  <Table caption="Sign-in scan issues, grouped by check and rule">
                    <TableHead>
                      <tr>
                        <ColumnHeader>Check</ColumnHeader>
                        <ColumnHeader>Rule</ColumnHeader>
                        <ColumnHeader>WCAG criterion</ColumnHeader>
                        <ColumnHeader>Result</ColumnHeader>
                        <ColumnHeader numeric>Issue occurrences</ColumnHeader>
                        <ColumnHeader numeric>Pages</ColumnHeader>
                      </tr>
                    </TableHead>
                    <tbody>
                      {paged.pageRows.map((group, position) => (
                        <IssueRow
                          key={`${group.source_layer}:${group.rule_id}:${group.engine_outcome ?? "lead"}`}
                          group={group}
                          index={(paged.page - 1) * paged.pageSize + position}
                        />
                      ))}
                    </tbody>
                  </Table>
                </TableRegion>
              </PagedTable>
            </Card>
          )}
          <p className="mt-4 text-sm text-fg-muted">
            <Link to={`/scans/${id}/protected/manual-checks`} className="text-umich-blue underline underline-offset-2">Record manual WCAG checks</Link>, including WCAG 3.3.8 Accessible Authentication (Minimum) for the sign-in steps.
          </p>
        </>
      )}
    </>
  );
}

function IssueRow({ group, index }: { group: ProtectedIssueIndexGroup; index: number }) {
  const outcome = group.engine_outcome ?? group.impact;
  const result = outcome ? RESULT_LABEL[outcome] ?? outcome.replaceAll("_", " ") : REVIEW_TYPE_LABEL.expert_review;
  return (
    <Row index={index}>
      <Cell className="text-fg">{SOURCE_LABEL[group.source_layer]}</Cell>
      {/* The plain name first, as the Issues table says it, and the code name
          after it in parentheses for developers. Code names alone ("image-alt")
          were what a reader heard (Orca, round 4); the developer chose plain
          names on 2026-12-10. Where the server knows no plain name, the code
          name stands alone. Repo plain-language rule 3 (plain phrase first,
          technical term in parentheses); WCAG 2.2 SC 3.1.3 Unusual Words
          (Level AAA). */}
      <Cell className="text-fg">
        {group.title ? (
          <>
            {group.title} <span className="font-mono text-xs">({group.rule_id})</span>
          </>
        ) : (
          <span className="font-mono text-xs">{group.rule_id}</span>
        )}
      </Cell>
      <Cell className="text-fg">{group.wcag_sc ? `${group.wcag_sc}${group.wcag_level ? ` (Level ${group.wcag_level})` : ""}` : "Does not apply"}</Cell>
      <Cell className="text-fg">{result}</Cell>
      <Cell numeric className="text-fg">{group.occurrence_count.toLocaleString()}</Cell>
      <Cell numeric className="text-fg">{group.page_count.toLocaleString()}</Cell>
    </Row>
  );
}
