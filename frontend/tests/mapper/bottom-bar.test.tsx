import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";

import { BottomBar, callsText } from "@/components/mapper/workspace/bottom-bar";
import { NextActionProvider, useNextAction } from "@/components/mapper/workspace/project-context";

vi.mock("next-intl", () => ({
  useTranslations: () => (key: string, values?: Record<string, unknown>) =>
    values === undefined ? key : `${key}:${JSON.stringify(values)}`,
}));

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function stubFetch(): void {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/jobs")) {
        return Promise.resolve(
          jsonResponse([
            { id: "a", kind: "harvest", status: "running", progress: {} },
            { id: "b", kind: "lookup", status: "queued", progress: {} },
          ]),
        );
      }
      if (url.includes("/usage")) {
        return Promise.resolve(
          jsonResponse({
            rows: [],
            cost_today: 0.02,
            cache_hits_today: 7,
            server_budget_usd: 0.1,
            server_spent_today: 0.02,
            server_remaining_usd: 0.08,
            routing_degraded: { at: "2026-12-15T10:00:00Z", n: 3, error: "doi.org timeout" },
          }),
        );
      }
      if (url.includes("/explore/rounds")) {
        return Promise.resolve(
          jsonResponse({
            rounds: [
              { round: 1, new_includes: 2 },
              { round: 2, new_includes: 4 },
            ],
          }),
        );
      }
      return Promise.resolve(jsonResponse({}));
    }),
  );
}

function Bar({ price }: { price: { label: string; usd: number; calls: Record<string, number> } }) {
  const publish = useNextAction().publish;
  // Publish the way a stage would, then render the bar.
  return (
    <div>
      <button type="button" onClick={() => publish(price)}>
        publish
      </button>
      <BottomBar projectId="p-test" />
    </div>
  );
}

function renderBar(price?: { label: string; usd: number; calls: Record<string, number> }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <NextActionProvider>
        {price ? <Bar price={price} /> : <BottomBar projectId="p-test" />}
      </NextActionProvider>
    </QueryClientProvider>,
  );
}

describe("bottom bar", () => {
  beforeEach(() => {
    stubFetch();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows the live running-job count from /jobs", async () => {
    const { container } = renderBar();
    await waitFor(() => expect(container.textContent).toContain('"count":2'));
  });

  it("shows the latest explorer round's new includes", async () => {
    const { container } = renderBar();
    await waitFor(() => {
      expect(container.textContent).toContain('"count":4');
      expect(container.textContent).toContain('"round":2');
    });
  });

  it("warns when lookup routing degraded", async () => {
    const { container } = renderBar();
    await waitFor(() => expect(container.textContent).toContain("workspace.routingDegraded"));
    expect(screen.getByTitle(/doi.org timeout/)).toBeTruthy();
  });

  it("shows the price the current stage published", async () => {
    const { container } = renderBar({
      label: "Run harvest",
      usd: 0.0112,
      calls: { search: 10, list: 2 },
    });
    fireEvent.click(screen.getByText("publish"));
    await waitFor(() => expect(container.textContent).toContain("Run harvest"));
    expect(container.textContent).toContain("$0.0112");
    expect(container.textContent).toContain("10 search");
  });

  it("formats the calls map like every price preview", () => {
    expect(callsText({ search: 10, list: 2, singleton: 0 })).toBe("10 search, 2 list");
  });
});
