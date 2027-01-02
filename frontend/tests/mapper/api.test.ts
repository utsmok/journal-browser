import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, KEYS_REQUIRED_EVENT, mapperGet, mapperPost } from "@/lib/mapper/api";
import { saveMapperKeys } from "@/lib/mapper/keys";

function jsonOk(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200 });
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status });
}

describe("mapper api client", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it("sends no key header when none are stored", async () => {
    const fetchMock = vi.fn(async (_url: RequestInfo, _init: RequestInit) =>
      jsonOk({ enabled: true }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await mapperGet("/status");
    const headers = new Headers(fetchMock.mock.calls[0][1].headers);
    expect(headers.get("X-Mapper-Keys")).toBeNull();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/mapper/status");
  });

  it("sends stored keys as base64 JSON in X-Mapper-Keys", async () => {
    saveMapperKeys({ openalex: "oa-key", core: "c" }, false);
    const fetchMock = vi.fn(async (_url: RequestInfo, _init: RequestInit) => jsonOk({ id: "p1" }));
    vi.stubGlobal("fetch", fetchMock);
    await mapperGet("/projects/p1");
    const headers = new Headers(fetchMock.mock.calls[0][1].headers);
    expect(headers.get("X-Mapper-Keys")).toBe(
      btoa(JSON.stringify({ openalex: "oa-key", core: "c" })),
    );
  });

  it("sends the stored admin token", async () => {
    window.sessionStorage.setItem("jb-admin-token", "tok");
    const fetchMock = vi.fn(async (_url: RequestInfo, _init: RequestInit) => jsonOk({ id: "p1" }));
    vi.stubGlobal("fetch", fetchMock);
    await mapperGet("/projects/p1");
    const headers = new Headers(fetchMock.mock.calls[0][1].headers);
    expect(headers.get("Authorization")).toBe("Bearer tok");
  });

  it("posts a JSON body", async () => {
    const fetchMock = vi.fn(async (_url: RequestInfo, _init: RequestInit) => jsonOk({ id: "p2" }));
    vi.stubGlobal("fetch", fetchMock);
    await mapperPost("/projects", { name: "n", brief: "b" });
    const [url, init] = fetchMock.mock.calls[0];
    const headers = new Headers(init.headers);
    expect(url).toBe("/api/v1/mapper/projects");
    expect(init.method).toBe("POST");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(JSON.parse(String(init.body))).toEqual({ name: "n", brief: "b" });
  });

  it("throws ApiError with the backend detail on error responses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: RequestInfo, _init: RequestInit) =>
        jsonResponse(422, { detail: "bad request" }),
      ),
    );
    await expect(mapperGet("/status")).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      detail: "bad request",
    });
  });

  it("announces a spent server budget and throws a 402 ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: RequestInfo, _init: RequestInit) =>
        jsonResponse(402, { detail: "openalex_budget" }),
      ),
    );
    let required = 0;
    window.addEventListener(KEYS_REQUIRED_EVENT, () => required++);
    await expect(mapperGet("/projects/p1/usage")).rejects.toMatchObject({ status: 402 });
    expect(required).toBe(1);
  });

  it("returns the parsed body on success", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: RequestInfo, _init: RequestInit) => jsonOk({ cost_today_usd: 0.5 })),
    );
    await expect(mapperGet("/projects/p1/usage")).resolves.toEqual({ cost_today_usd: 0.5 });
  });
});

describe("ApiError", () => {
  it("carries status, path, and optional detail", () => {
    const error = new ApiError(404, "/projects/x", undefined);
    expect(error.status).toBe(404);
    expect(error.path).toBe("/projects/x");
    expect(error.detail).toBeUndefined();
    expect(error.message).toContain("404");
  });
});
