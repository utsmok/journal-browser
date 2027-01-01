"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { AuthorIdentityDrawer } from "@/components/admin/author-identity-drawer";
import { CardPager } from "@/components/card-pager";
import { useReviewer } from "@/components/admin/record";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Hint, InfoTip } from "@/components/ui/hint";
import { Input } from "@/components/ui/input";
import { StatusMessage } from "@/components/ui/status-message";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAdminResource } from "@/hooks/use-admin-resource";
import { adminPut, type AuthorIdentityAdmin, type AuthorIdentityPage } from "@/lib/admin";

/** Matches the backend's IDENTITY_STATUSES; "all" omits the filter param. */
const STATUS_FILTERS = ["candidate", "confirmed", "rejected", "all"] as const;
type StatusFilter = (typeof STATUS_FILTERS)[number];

const FILTER_LABEL_KEYS: Record<StatusFilter, `identities.status${string}` | "identities.all"> = {
  candidate: "identities.statusCandidate",
  confirmed: "identities.statusConfirmed",
  rejected: "identities.statusRejected",
  all: "identities.all",
};

/** Lowercase status word for the empty-state sentence. */
const EMPTY_STATUS_WORDS: Record<Exclude<StatusFilter, "all">, string> = {
  candidate: "candidate",
  confirmed: "confirmed",
  rejected: "rejected",
};

const SELECT_CLASS =
  "h-9 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]";

function StatusBadge({ status }: { status: AuthorIdentityAdmin["status"] }) {
  const variant =
    status === "confirmed" ? "secondary" : status === "rejected" ? "outline" : "muted";
  return <Badge variant={variant}>{status}</Badge>;
}

function rowKey(row: AuthorIdentityAdmin): string {
  return `${row.institution_id}:${row.author_pure_uuid}:${row.source}:${row.external_id}`;
}

/**
 * Identity-cascade review: the resolution rows with per-row status flips.
 * A flip is sticky server-side and reaches authors.openalex_ids at the
 * next authors ingest; the panel just reflects and persists decisions.
 * Every actual flip is audited server-side (status_changes). Row click
 * opens the side-by-side compare drawer for the real decision work.
 */
export function IdentitiesPanel({
  token,
  inst,
  onUnauthorized,
}: {
  token: string;
  /** Optional institution code; omitted lists every institution. */
  inst?: string;
  onUnauthorized: () => void;
}) {
  const t = useTranslations("admin");
  const [filter, setFilter] = useState<StatusFilter>("candidate");
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState<string | null>(null);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [reviewer, setReviewer] = useReviewer();
  // The institution prop changes the query outside this panel; without a
  // reset a stale page can land past the new total and read as "no rows".
  useEffect(() => setPage(1), [inst]);
  const instQ = inst ? `&institution=${encodeURIComponent(inst)}` : "";
  const query = `/author-identities?limit=50&offset=${(page - 1) * 50}${instQ}${filter === "all" ? "" : `&status=${filter}`}`;
  const { data, setData, loading, error, setError } = useAdminResource<AuthorIdentityPage>(
    query,
    token,
    onUnauthorized,
    "identities",
  );
  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / 50));
  const selected = items.find((row) => rowKey(row) === selectedKey) ?? null;

  const flip = async (
    row: AuthorIdentityAdmin,
    status: string,
    note = "",
    changedBy = "",
  ): Promise<void> => {
    if (row.status === status) return;
    const key = rowKey(row);
    setBusy(key);
    try {
      const updated = await adminPut<AuthorIdentityAdmin>("/author-identities", token, {
        institution_id: row.institution_id,
        author_pure_uuid: row.author_pure_uuid,
        source: row.source,
        external_id: row.external_id,
        status,
        ...(changedBy ? { changed_by: changedBy } : {}),
        ...(note ? { note } : {}),
      });
      // Replace from the server response; the flip is audited and sticky
      // there, so the row we show must be the stored one.
      setData((current) =>
        current
          ? { ...current, items: current.items.map((r) => (rowKey(r) === key ? updated : r)) }
          : current,
      );
    } catch (err) {
      setError(
        t("identities.flipFailed", {
          id: row.external_id,
          message: err instanceof Error ? err.message : String(err),
        }),
      );
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <label htmlFor="identity-status-filter" className="whitespace-nowrap">
          {t("identities.statusLabel")}
        </label>
        <InfoTip label={t("identities.statusLabel")} content={t("identities.statusFilterTitle")} />
        <select
          id="identity-status-filter"
          value={filter}
          onChange={(event) => {
            setFilter(event.target.value as StatusFilter);
            setPage(1);
          }}
          className={SELECT_CLASS}
        >
          {STATUS_FILTERS.map((value) => (
            <option key={value} value={value}>
              {t(FILTER_LABEL_KEYS[value])}
            </option>
          ))}
        </select>
        <label htmlFor="identity-reviewer" className="whitespace-nowrap text-muted-foreground">
          {t("identities.reviewer")}
        </label>
        <Input
          id="identity-reviewer"
          placeholder={t("identities.reviewerPlaceholder")}
          value={reviewer}
          onChange={(event) => setReviewer(event.target.value)}
          className="h-9 w-56"
        />
        <StatusMessage variant="status" inline className="text-[var(--muted-foreground)]">
          {loading ? t("loading") : t("identities.rowsCount", { count: total })}
        </StatusMessage>
        <StatusMessage variant="error" inline className="text-sm">
          {error}
        </StatusMessage>
      </div>
      <Table>
        <caption className="sr-only">{t("identities.caption")}</caption>
        <TableHeader>
          <TableRow>
            <TableHead>{t("identities.columnAuthor")}</TableHead>
            <TableHead>{t("identities.columnExternalId")}</TableHead>
            <TableHead>{t("identities.columnSource")}</TableHead>
            {!inst && <TableHead>{t("identities.columnInstitution")}</TableHead>}
            <TableHead>{t("identities.columnStatus")}</TableHead>
            <TableHead>{t("identities.columnMethod")}</TableHead>
            <TableHead className="text-right">{t("identities.columnWorks")}</TableHead>
            <TableHead>{t("identities.columnReview")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((row) => {
            const key = rowKey(row);
            return (
              <TableRow key={key} className="cursor-pointer" onClick={() => setSelectedKey(key)}>
                <TableCell className="font-medium">
                  {row.author_name ?? (
                    <span className="font-mono text-xs">{row.author_pure_uuid}</span>
                  )}
                </TableCell>
                <TableCell className="whitespace-nowrap font-mono text-xs">
                  {row.source === "openalex" ? (
                    <a
                      href={`https://openalex.org/${row.external_id}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                      onClick={(event) => event.stopPropagation()}
                    >
                      {row.external_id}
                    </a>
                  ) : (
                    row.external_id
                  )}
                </TableCell>
                <TableCell>{row.source}</TableCell>
                {!inst && <TableCell>{row.institution_code ?? "—"}</TableCell>}
                <TableCell>
                  <StatusBadge status={row.status} />
                  {row.orcid_corroborated && (
                    <Hint content={t("identities.orcidBadgeTitle")}>
                      <Badge variant="muted" className="ml-1">
                        {t("identities.orcidBadge")}
                      </Badge>
                    </Hint>
                  )}
                </TableCell>
                <TableCell className="text-xs">{row.method ?? "—"}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {row.n_works.toLocaleString("en")}
                </TableCell>
                <TableCell>
                  <div className="flex gap-1">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={busy === key || row.status === "confirmed"}
                      onClick={(event) => {
                        event.stopPropagation();
                        void flip(row, "confirmed");
                      }}
                    >
                      {t("identities.confirm")}
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={busy === key || row.status === "rejected"}
                      onClick={(event) => {
                        event.stopPropagation();
                        void flip(row, "rejected");
                      }}
                    >
                      {t("identities.reject")}
                    </Button>
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
          {!loading && items.length === 0 && (
            <TableRow>
              <TableCell
                colSpan={inst ? 8 : 9}
                className="text-center text-[var(--muted-foreground)]"
              >
                {filter === "all"
                  ? t(inst ? "identities.emptyAllInst" : "identities.emptyAll")
                  : t(inst ? "identities.emptyStatusInst" : "identities.emptyStatus", {
                      status: EMPTY_STATUS_WORDS[filter],
                    })}
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
      {pages > 1 && (
        <CardPager
          page={page}
          pages={pages}
          total={total}
          onPage={setPage}
          label={t("identities.pagerRows")}
        />
      )}
      {selected && (
        <AuthorIdentityDrawer
          key={rowKey(selected)}
          row={selected}
          token={token}
          busy={busy}
          onClose={() => setSelectedKey(null)}
          onFlip={(row, status, note, changedBy) => void flip(row, status, note, changedBy)}
        />
      )}
    </div>
  );
}
