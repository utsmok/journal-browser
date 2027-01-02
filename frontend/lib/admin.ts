import type { components } from "./api-types";
import { useCallback, useEffect, useState } from "react";

/**
 * Shared admin plumbing: bearer-token storage, authenticated fetch helpers,
 * and the admin payload types, derived from the generated contract.
 */
const TOKEN_KEY = "jb-admin-token";

/** Error with an HTTP status; message stays technical (console only). */
export class AdminError extends Error {
  status: number;
  constructor(status: number, path: string) {
    super(`${status} on ${path}`);
    this.name = "AdminError";
    this.status = status;
  }
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return sessionStorage.getItem(TOKEN_KEY);
}

/** Back to the sign-in form: for a caller whose token the API refused. */
export function signOutExpired(): void {
  sessionStorage.removeItem(TOKEN_KEY);
  window.location.reload();
}

export async function adminLogin(password: string): Promise<string> {
  const res = await fetch("/api/v1/admin/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  if (!res.ok) throw new AdminError(res.status, "/login");
  const { token } = (await res.json()) as { token: string };
  return token;
}

async function adminFetch<T>(path: string, token: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api/v1/admin${path}`, {
    ...init,
    cache: "no-store",
    headers: { Authorization: `Bearer ${token}`, ...(init.headers ?? {}) },
  });
  if (!res.ok) throw new AdminError(res.status, path);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export function adminGet<T>(path: string, token: string): Promise<T> {
  return adminFetch<T>(path, token);
}

export function adminPut<T>(path: string, token: string, body: unknown): Promise<T> {
  return adminFetch<T>(path, token, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function adminPost<T>(path: string, token: string, body: unknown): Promise<T> {
  return adminFetch<T>(path, token, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function adminPatch<T>(path: string, token: string, body: unknown): Promise<T> {
  return adminFetch<T>(path, token, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function adminDelete(path: string, token: string): Promise<void> {
  return adminFetch<void>(path, token, { method: "DELETE" });
}

/** POST /admin/work-identities/bulk: local types until the generated
 * contract regenerates (api-types.ts is not hand-edited). */
export type WorkIdentityBulkUpdate = {
  source_pk: string;
  status: "confirmed" | "missing" | "candidate";
  note?: string | null;
};

export type WorkIdentityBulkIn = {
  institution_id: number;
  source: string;
  reviewer: string;
  updates: WorkIdentityBulkUpdate[];
};

export type WorkIdentityBulkOut = {
  confirmed: number;
  missing: number;
  reopened: number;
  unchanged: number;
  errors: { source_pk: string; error: string }[];
};

export function bulkWorkIdentities(
  token: string,
  body: WorkIdentityBulkIn,
): Promise<WorkIdentityBulkOut> {
  return adminPost<WorkIdentityBulkOut>("/work-identities/bulk", token, body);
}

/** Session-cached admin token plus a setter that persists/removes it. */
export function useAdminToken(): [string | null, (token: string | null) => void] {
  const [token, setToken] = useState<string | null>(null);
  useEffect(() => {
    setToken(getStoredToken());
  }, []);
  const update = useCallback((t: string | null) => {
    if (t) sessionStorage.setItem(TOKEN_KEY, t);
    else sessionStorage.removeItem(TOKEN_KEY);
    setToken(t);
  }, []);
  return [token, update];
}

type Schemas = components["schemas"];

export type AdminRun = Schemas["AdminRunOut"];

export type FlaggedDeal = Schemas["FlaggedDealOut"];

export type InstitutionDirectoryEntry = Schemas["InstitutionOut"];

export type SettingType = "string" | "number" | "bool" | "secret" | "list";

export type SettingField = {
  key: string;
  section: "global" | "institution";
  type: SettingType;
  label: string;
  help?: string | null;
  default?: string | number | boolean | null;
};

/** GET /admin/settings: schema-driven global settings; secrets arrive masked. */
export type SettingsResponse = {
  schema: SettingField[];
  values: Record<string, string | number | boolean | null>;
};

/** GET/PUT /admin/institutions/{code}. */
export type InstitutionSettings = Schemas["AdminInstitutionOut"];

/** GET /admin/deals and the base of GET /admin/deals/{id}. */
export type AdminDeal = Schemas["AdminDealOut"];

export type AdminDealJournal = Schemas["AdminDealJournal"];

/** GET/PUT/POST /admin/deals…: a deal plus its journal membership list. */
export type AdminDealDetail = Schemas["AdminDealDetail"];

/** GET /admin/feedback: one user report with its page-data dump. */
export type FeedbackAdmin = Schemas["FeedbackAdminOut"];

/** GET/PUT /admin/author-identities: one resolution row for review. */
export type AuthorIdentityAdmin = Schemas["AuthorIdentityAdminOut"];

/** GET /admin/author-identities is now an offset page (total = unpaginated count). */
export type AuthorIdentityPage = Schemas["AuthorIdentityPageOut"];

/** GET/PUT /admin/work-identities: one cross-source work link for review. */
export type WorkIdentityAdmin = Schemas["WorkIdentityAdminOut"];

/** GET /admin/work-identities is now an offset page (total = unpaginated count). */
export type WorkIdentityPage = Schemas["WorkIdentityPageOut"];

/** GET /admin/venue-discrepancies: one journal field on which its sources disagree. */
export type VenueDiscrepancy = Schemas["VenueDiscrepancyOut"];

/** GET /admin/venue-discrepancies is an offset page; groups count each source per field. */
export type VenueDiscrepancyPage = Schemas["VenueDiscrepancyPageOut"];

/** GET /admin/venue-discrepancies/{issn_l}/{field}/corrections: text to send per source. */
export type CorrectionDrafts = Schemas["CorrectionDraftsOut"];

/** GET /admin/venue-discrepancies/{issn_l}/{field}/preview: what pinning the field to one source changes. */
export type PinPreview = Schemas["PinPreviewOut"];

/** GET /admin/opindx-discrepancies: one Opindx/OpenAlex field disagreement. */
export type OpindxDiscrepancy = Schemas["OpindxDiscrepancyOut"];

/** GET /admin/opindx-discrepancies: one list for the newest score year. */
export type OpindxDiscrepancyPage = Schemas["OpindxDiscrepancyPageOut"];

/** GET /admin/status-changes: one audited admin status flip. */
export type StatusChange = Schemas["StatusChangeOut"];

/** GET /admin/summary: dashboard counters for the overview page. */
export type AdminSummary = Schemas["AdminSummaryOut"];

/** GET /admin/usage/summary: usage dashboard rollup over a trailing window. */
export type UsageSummary = Schemas["UsageSummaryOut"];

/** GET /admin/usage/events: one offset page of raw usage events. */
export type UsageEventsPage = Schemas["UsageEventsPageOut"];

/** GET /admin/external-author/{id}: stored OpenAlex profile + recent works. */
export type StoredExternalAuthor = Schemas["AdminExternalAuthorOut"];
