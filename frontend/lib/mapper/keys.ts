/**
 * Mapper API keys live in this browser only: sessionStorage by default,
 * localStorage when the user asks for it ("Remember on this device").
 * Every mapper request carries them to the backend in one header; the
 * server never stores or logs them.
 */

export const MAPPER_SOURCES = [
  "openalex",
  "semanticscholar",
  "pubmed",
  "opencitations",
  "core",
] as const;

export type MapperSource = (typeof MAPPER_SOURCES)[number];
export type MapperKeys = Partial<Record<MapperSource, string>>;

const SESSION_STORAGE_KEY = "jb-mapper-keys";
const LOCAL_STORAGE_KEY = "jb-mapper-keys-local";
export const KEYS_CHANGED_EVENT = "jb-mapper-keys-changed";

function readStore(storage: Storage, key: string): MapperKeys | null {
  try {
    const raw = storage.getItem(key);
    return raw ? (JSON.parse(raw) as MapperKeys) : null;
  } catch {
    return null;
  }
}

/** The saved keys: local storage first (they survive reloads), then the tab session. */
export function loadMapperKeys(): MapperKeys {
  if (typeof window === "undefined") return {};
  return (
    readStore(window.localStorage, LOCAL_STORAGE_KEY) ??
    readStore(window.sessionStorage, SESSION_STORAGE_KEY) ??
    {}
  );
}

/** True when the keys were kept with "Remember on this device". */
export function keysRemembered(): boolean {
  return typeof window !== "undefined" && window.localStorage.getItem(LOCAL_STORAGE_KEY) !== null;
}

/** Save the keys to the requested store and drop them from the other one. */
export function saveMapperKeys(keys: MapperKeys, remember: boolean): void {
  if (typeof window === "undefined") return;
  const trimmed = Object.fromEntries(
    MAPPER_SOURCES.map((source) => [source, keys[source]?.trim() ?? ""]).filter(
      ([, value]) => value !== "",
    ),
  );
  const raw = JSON.stringify(trimmed);
  if (remember) {
    window.localStorage.setItem(LOCAL_STORAGE_KEY, raw);
    window.sessionStorage.removeItem(SESSION_STORAGE_KEY);
  } else {
    window.sessionStorage.setItem(SESSION_STORAGE_KEY, raw);
    window.localStorage.removeItem(LOCAL_STORAGE_KEY);
  }
  window.dispatchEvent(new Event(KEYS_CHANGED_EVENT));
}

/** Remove the keys from both stores. */
export function clearMapperKeys(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(LOCAL_STORAGE_KEY);
  window.sessionStorage.removeItem(SESSION_STORAGE_KEY);
  window.dispatchEvent(new Event(KEYS_CHANGED_EVENT));
}
