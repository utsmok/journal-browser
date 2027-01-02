/**
 * Fetch wrapper for the mapper API (/api/v1/mapper). Every call carries the
 * admin token and the browser-stored keys, those in one X-Mapper-Keys header
 * (base64 of the JSON); the backend never stores or logs them. A 402 with detail "openalex_budget"
 * means the server key's daily budget is spent, so the UI asks for an
 * OpenAlex key: the error dispatches KEYS_REQUIRED_EVENT and the mounted
 * keys dialog host opens.
 *
 * Response shapes come from the generated lib/api-types.ts (npm run
 * generate); the Mapper* aliases name them for this module's callers.
 */
import { getStoredToken, signOutExpired } from "@/lib/admin";
import type { components } from "@/lib/api-types";
import { loadMapperKeys, type MapperKeys } from "@/lib/mapper/keys";

type Schemas = components["schemas"];

export const KEYS_REQUIRED_EVENT = "jb-mapper-keys-required";

/**
 * Opens the keys dialog. The 402 budget path marks the reason, so the
 * dialog can explain itself; buttons that offer the dialog dispatch the
 * same event without a reason.
 */
export function openMapperKeysDialog(reason?: "budget"): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(
      reason
        ? new CustomEvent(KEYS_REQUIRED_EVENT, { detail: { reason } })
        : new Event(KEYS_REQUIRED_EVENT),
    );
  }
}

export class ApiError extends Error {
  status: number;
  path: string;
  /** The `detail` string the backend sent, when present (e.g. "openalex_budget"). */
  detail?: string;
  constructor(status: number, path: string, detail?: string) {
    super(`API ${status} on ${path}`);
    this.name = "ApiError";
    this.status = status;
    this.path = path;
    this.detail = detail;
  }
}

function keysHeader(keys: MapperKeys): string | undefined {
  const present = Object.values(keys).some((value) => value);
  return present ? btoa(JSON.stringify(keys)) : undefined;
}

async function mapperSend(
  method: "GET" | "POST" | "PUT" | "PATCH",
  path: string,
  body?: unknown,
  params?: Record<string, string | number | boolean | undefined | null>,
  signal?: AbortSignal,
): Promise<Response> {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const keys = keysHeader(loadMapperKeys());
  const token = getStoredToken();
  const res = await fetch(`/api/v1/mapper${path}${search.size ? `?${search}` : ""}`, {
    method,
    cache: "no-store",
    signal,
    headers: {
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(keys ? { "X-Mapper-Keys": keys } : {}),
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
  if (res.ok) return res;
  if (res.status === 401) signOutExpired();
  let detail: string | undefined;
  try {
    const data = (await res.json()) as { detail?: string };
    detail = typeof data?.detail === "string" ? data.detail : undefined;
  } catch {
    // Non-JSON error body: keep the status alone.
  }
  if (res.status === 402 && detail === "openalex_budget") openMapperKeysDialog("budget");
  throw new ApiError(res.status, path, detail);
}

async function mapperFetch<T>(...args: Parameters<typeof mapperSend>): Promise<T> {
  return (await (await mapperSend(...args)).json()) as T;
}

/** The body of a file route. A plain link cannot send the admin token. */
export async function mapperText(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
): Promise<string> {
  return (await mapperSend("GET", path, undefined, params)).text();
}

export function mapperGet<T>(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
  signal?: AbortSignal,
): Promise<T> {
  return mapperFetch<T>("GET", path, undefined, params, signal);
}

export function mapperPost<T>(path: string, body?: unknown): Promise<T> {
  return mapperFetch<T>("POST", path, body);
}

export function mapperPut<T>(path: string, body?: unknown): Promise<T> {
  return mapperFetch<T>("PUT", path, body);
}

export function mapperPatch<T>(path: string, body?: unknown): Promise<T> {
  return mapperFetch<T>("PATCH", path, body);
}

/** Platform payload types, aliased from the generated API schema. */
export type MapperStatus = Schemas["StatusOut"];
export type MapperProject = Schemas["ProjectOut"];
export type MapperProjectCreate = Schemas["ProjectCreate"];
export type MapperProjectPatch = Schemas["ProjectPatch"];
export type MapperPaperState = "core" | "included" | "candidate" | "excluded";
export type MapperPaperPut = Schemas["PaperPut"];
export type MapperPaper = Schemas["PaperOut"];
export type MapperUsageRow = Schemas["UsageRow"];
export type MapperUsage = Schemas["UsageOut"];
export type MapperKeysCheck = Schemas["KeysCheckOut"];
export type MapperWork = Schemas["WorkOut"];
export type MapperJob = Schemas["JobOut"];
export type MapperEvent = Schemas["EventOut"];
export type MapperLookupSync = Schemas["LookupSync"];
export type MapperLookupJob = Schemas["LookupJob"];
export type MapperLookupIn = Schemas["LookupIn"];
export type MapperDegradedRouting = Schemas["DegradedRouting"];
export type MapperStaleness = Schemas["StalenessOut"];
export type MapperStalenessResult = Schemas["StalenessResult"];
export type PureWorkRow = Schemas["PureWorkRow"];
export type PureSearchOut = Schemas["PureSearchOut"];
export type MapperWorkLinks = Schemas["WorkLinksOut"];
export type MapperEnrichOut = Schemas["EnrichOut"];
