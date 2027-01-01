"use client";

import { Fragment, useState } from "react";
import { useTranslations } from "next-intl";

import { CopyButton } from "@/components/admin/record";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { StatusMessage } from "@/components/ui/status-message";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { useAdminResource } from "@/hooks/use-admin-resource";
import { formatDateTime } from "@/lib/format";
import { AdminError, adminDelete, adminPatch, type FeedbackAdmin } from "@/lib/admin";

const STATUSES = ["todo", "in_progress", "done", "wontfix"] as const;
const PRIORITIES = ["low", "normal", "high", "critical"] as const;

const STATUS_LABEL_KEYS: Record<(typeof STATUSES)[number], `feedback.status${string}`> = {
  todo: "feedback.statusTodo",
  in_progress: "feedback.statusInProgress",
  done: "feedback.statusDone",
  wontfix: "feedback.statusWontfix",
};

const PRIORITY_LABEL_KEYS: Record<(typeof PRIORITIES)[number], `feedback.priority${string}`> = {
  low: "feedback.priorityLow",
  normal: "feedback.priorityNormal",
  high: "feedback.priorityHigh",
  critical: "feedback.priorityCritical",
};

function FeedbackDetail({
  item,
  token,
  onUnauthorized,
  onChanged,
}: {
  item: FeedbackAdmin;
  token: string;
  onUnauthorized: (token: string | null) => void;
  onChanged: () => void;
}) {
  const t = useTranslations("admin");
  const [notes, setNotes] = useState(item.resolution_notes ?? "");
  const [error, setError] = useState<string | null>(null);
  // page_data is the widget's own buildPageDump output; the contract types it
  // as a free-form object, so the two read sites narrow it here.
  const pageData = item.page_data as { url?: string; queries?: unknown[] } | undefined;

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      setError(null);
      onChanged();
    } catch (err) {
      if (err instanceof AdminError && err.status === 401) {
        onUnauthorized(null);
        return;
      }
      setError(
        t("feedback.updateFailed", {
          message: err instanceof Error ? err.message : String(err),
        }),
      );
    }
  }

  return (
    <TableRow>
      <TableCell colSpan={5}>
        <div className="space-y-3 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--muted)] p-3">
          <p className="whitespace-pre-wrap text-sm">{item.description}</p>
          {item.page_url && (
            <p className="text-xs text-[var(--muted-foreground)]">
              {t("feedback.pageLine")} <span className="font-mono">{item.page_url}</span>
            </p>
          )}
          <div className="flex flex-wrap items-end gap-2">
            <FormField label={t("feedback.notesLabel")} className="min-w-60 flex-1">
              {(fieldProps) => (
                <Textarea
                  {...fieldProps}
                  className="min-h-16 text-sm"
                  value={notes}
                  maxLength={8000}
                  onChange={(e) => setNotes(e.target.value)}
                />
              )}
            </FormField>
            <Button
              size="sm"
              onClick={() =>
                run(() => adminPatch(`/feedback/${item.id}`, token, { resolution_notes: notes }))
              }
            >
              {t("feedback.saveNotes")}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                if (confirm(t("feedback.deleteConfirm"))) {
                  void run(() => adminDelete(`/feedback/${item.id}`, token));
                }
              }}
            >
              {t("feedback.delete")}
            </Button>
          </div>
          <StatusMessage variant="error" className="text-sm">
            {error}
          </StatusMessage>
          {pageData && (
            <details>
              <summary className="cursor-pointer text-xs text-[var(--muted-foreground)]">
                {t("feedback.pageData", { count: pageData.queries?.length ?? 0 })}
                {pageData.url ? ` — ${pageData.url}` : ""}
              </summary>
              <div className="mt-2 flex justify-end">
                <CopyButton text={JSON.stringify(item.page_data, null, 2)} />
              </div>
              <pre className="mt-2 max-h-72 overflow-auto rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-2 text-xs">
                {JSON.stringify(item.page_data, null, 2)}
              </pre>
            </details>
          )}
        </div>
      </TableCell>
    </TableRow>
  );
}

/** Admin triage for user feedback: filter by status, patch inline, expand for
 * details and the page-data dump. Status flips are audited server-side
 * (status_changes). */
export function FeedbackSection({
  token,
  onUnauthorized,
}: {
  token: string;
  onUnauthorized: (token: string | null) => void;
}) {
  const t = useTranslations("admin");
  const [filter, setFilter] = useState<string>("all");
  const [patchError, setPatchError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const q = filter === "all" ? "" : `?status=${encodeURIComponent(filter)}`;
  const { data, loading, error, refresh } = useAdminResource<FeedbackAdmin[]>(
    `/feedback${q}`,
    token,
    () => onUnauthorized(null),
    "feedback",
  );
  const items = data ?? [];

  async function patch(id: number, body: Record<string, string>) {
    try {
      await adminPatch(`/feedback/${id}`, token, body);
      await refresh();
    } catch (err) {
      if (err instanceof AdminError && err.status === 401) {
        onUnauthorized(null);
        return;
      }
      setPatchError(
        t("feedback.updateFailed", {
          message: err instanceof Error ? err.message : String(err),
        }),
      );
    }
  }

  const selectCls =
    "rounded-[var(--radius)] border border-input bg-[var(--card)] px-2 py-1 text-xs";

  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">
          {loading
            ? t("feedback.headingLoading")
            : t("feedback.headingCount", { count: items.length })}
        </h2>
        <div className="flex items-center gap-2 text-sm">
          <label htmlFor="feedback-filter" className="text-muted-foreground">
            {t("feedback.statusLabel")}
          </label>
          <select
            id="feedback-filter"
            className={selectCls}
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value);
              setOpenId(null);
            }}
          >
            <option value="all">{t("feedback.all")}</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(STATUS_LABEL_KEYS[s])}
              </option>
            ))}
          </select>
        </div>
      </div>
      <StatusMessage variant="error" className="text-sm">
        {error}
      </StatusMessage>
      <StatusMessage variant="error" className="text-sm">
        {patchError}
      </StatusMessage>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("feedback.columnReceived")}</TableHead>
            <TableHead>{t("feedback.columnTitle")}</TableHead>
            <TableHead>{t("feedback.columnCategory")}</TableHead>
            <TableHead>{t("feedback.columnStatus")}</TableHead>
            <TableHead>{t("feedback.columnPriority")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((item) => (
            <Fragment key={item.id}>
              <TableRow
                className="cursor-pointer"
                onClick={() => setOpenId(openId === item.id ? null : item.id)}
              >
                <TableCell className="whitespace-nowrap text-xs text-muted-foreground">
                  {formatDateTime(item.created_at)}
                </TableCell>
                <TableCell className="max-w-xs truncate font-medium" title={item.title}>
                  {item.title}
                </TableCell>
                <TableCell className="text-xs">{item.category ?? "—"}</TableCell>
                <TableCell onClick={(e) => e.stopPropagation()}>
                  <select
                    className={selectCls}
                    value={item.status}
                    onChange={(e) => void patch(item.id, { status: e.target.value })}
                    aria-label={t("feedback.statusOf", { title: item.title })}
                  >
                    {STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {t(STATUS_LABEL_KEYS[s])}
                      </option>
                    ))}
                  </select>
                </TableCell>
                <TableCell onClick={(e) => e.stopPropagation()}>
                  <select
                    className={selectCls}
                    value={item.priority}
                    onChange={(e) => void patch(item.id, { priority: e.target.value })}
                    aria-label={t("feedback.priorityOf", { title: item.title })}
                  >
                    {PRIORITIES.map((p) => (
                      <option key={p} value={p}>
                        {t(PRIORITY_LABEL_KEYS[p])}
                      </option>
                    ))}
                  </select>
                </TableCell>
              </TableRow>
              {openId === item.id && (
                <FeedbackDetail
                  key={`detail-${item.id}`}
                  item={item}
                  token={token}
                  onUnauthorized={onUnauthorized}
                  onChanged={refresh}
                />
              )}
            </Fragment>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}
