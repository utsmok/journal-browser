import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { EditToolbar } from "@/components/docs/edit-toolbar";
import { FeedbackWidget } from "@/components/feedback/feedback-widget";
import { SectionNav } from "@/components/journal/section-nav";
import { GapMatrix } from "@/components/mapper/map/gap-matrix";
import commonMessages from "@/messages/en/common.json";
import docsMessages from "@/messages/en/docs.json";
import journalsMessages from "@/messages/en/journals.json";

let mockPathname = "/ut/journals/1234-5678";

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));

vi.mock("@/hooks/use-institution", () => ({
  useInstitution: () => "ut",
}));

const messages = {
  common: commonMessages,
  docs: docsMessages,
  journals: journalsMessages,
};

function renderWithProviders(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={messages}>
        {ui}
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

class MockResizeObserver {
  static instances: MockResizeObserver[] = [];
  callback: ResizeObserverCallback;
  observed: Element[] = [];
  disconnected = false;

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
    MockResizeObserver.instances.push(this);
  }

  observe(target: Element) {
    this.observed.push(target);
  }

  unobserve(target: Element) {
    this.observed = this.observed.filter((el) => el !== target);
  }

  disconnect() {
    this.disconnected = true;
    this.observed = [];
  }

  trigger(size: { width?: number; height?: number }) {
    const entry = {
      target: this.observed[0],
      contentRect: {
        width: size.width ?? 0,
        height: size.height ?? 0,
      },
      borderBoxSize: [
        {
          inlineSize: size.width ?? 0,
          blockSize: size.height ?? 0,
        },
      ],
    } as unknown as ResizeObserverEntry;
    this.callback([entry], this as unknown as ResizeObserver);
  }
}

class MockIntersectionObserver {
  static rootMargins: string[] = [];
  observe = vi.fn();
  unobserve = vi.fn();
  disconnect = vi.fn();

  constructor(_cb: IntersectionObserverCallback, options?: IntersectionObserverInit) {
    if (options?.rootMargin) {
      MockIntersectionObserver.rootMargins.push(options.rootMargin);
    }
  }
}

function mockMatchMedia(matches: boolean) {
  const listeners = new Set<(e: MediaQueryListEvent) => void>();
  let currentMatches = matches;
  const mql = {
    get matches() {
      return currentMatches;
    },
    media: "(min-width: 1024px)",
    addEventListener: (_event: string, listener: (e: MediaQueryListEvent) => void) => {
      listeners.add(listener);
    },
    removeEventListener: (_event: string, listener: (e: MediaQueryListEvent) => void) => {
      listeners.delete(listener);
    },
  };
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: vi.fn(() => mql),
  });
  return {
    setMatches(next: boolean) {
      currentMatches = next;
      const event = { matches: next, media: mql.media } as MediaQueryListEvent;
      for (const listener of listeners) listener(event);
    },
  };
}

beforeEach(() => {
  mockPathname = "/ut/journals/1234-5678";
  MockResizeObserver.instances = [];
  MockIntersectionObserver.rootMargins = [];
  document.documentElement.style.removeProperty("--scroll-pad-top");
  document.documentElement.style.removeProperty("--scroll-pad-bottom");
  vi.stubGlobal("ResizeObserver", MockResizeObserver);
  vi.stubGlobal("IntersectionObserver", MockIntersectionObserver);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.documentElement.style.removeProperty("--scroll-pad-top");
  document.documentElement.style.removeProperty("--scroll-pad-bottom");
});

describe("SectionNav scroll-padding and useSectionSpy sync", () => {
  it("syncs measured nav height + 16px to --scroll-pad-top, updates useSectionSpy rootMargin, and cleans up on unmount", () => {
    const overview = document.createElement("section");
    overview.id = "overview";
    document.body.appendChild(overview);

    const { unmount } = renderWithProviders(
      <SectionNav sections={[{ id: "overview", label: "Overview" }]} />,
    );

    const observer = MockResizeObserver.instances[0];
    expect(observer).toBeDefined();
    expect(MockIntersectionObserver.rootMargins).toContain("-72px 0px -55% 0px");

    act(() => {
      observer.trigger({ height: 92 });
    });

    expect(document.documentElement.style.getPropertyValue("--scroll-pad-top")).toBe("108px");
    expect(MockIntersectionObserver.rootMargins).toContain("-108px 0px -55% 0px");

    unmount();
    expect(observer.disconnected).toBe(true);
    expect(document.documentElement.style.getPropertyValue("--scroll-pad-top")).toBe("");
    overview.remove();
  });

  it("does not throw when ResizeObserver is unavailable", () => {
    vi.stubGlobal("ResizeObserver", undefined);
    expect(() =>
      renderWithProviders(<SectionNav sections={[{ id: "overview", label: "Overview" }]} />),
    ).not.toThrow();
  });
});

describe("EditToolbar scroll-padding sync", () => {
  it("updates --scroll-pad-bottom on desktop (including when sign-in opens) and restores on unmount", () => {
    const media = mockMatchMedia(true);
    const { unmount } = renderWithProviders(
      <EditToolbar
        token={null}
        onToken={vi.fn()}
        editing={false}
        setEditing={vi.fn()}
        authError={null}
      />,
    );

    const observer = MockResizeObserver.instances[0];
    expect(observer).toBeDefined();

    act(() => {
      observer.trigger({ height: 36 });
    });
    // 96px (lg:bottom-24) + 36px + 16px = 148px
    expect(document.documentElement.style.getPropertyValue("--scroll-pad-bottom")).toBe("148px");

    fireEvent.click(screen.getByRole("button", { name: docsMessages.toolbar.edit }));
    act(() => {
      observer.trigger({ height: 120 });
    });
    // 96px + 120px + 16px = 232px
    expect(document.documentElement.style.getPropertyValue("--scroll-pad-bottom")).toBe("232px");

    // Switching below 1024px removes the inline desktop override
    act(() => {
      media.setMatches(false);
    });
    expect(document.documentElement.style.getPropertyValue("--scroll-pad-bottom")).toBe("");

    unmount();
    expect(observer.disconnected).toBe(true);
  });
});

describe("FeedbackWidget admin scoping", () => {
  it("clears --scroll-pad-bottom on /admin routes and restores on unmount", () => {
    mockPathname = "/admin/settings";
    const { unmount } = renderWithProviders(<FeedbackWidget />);

    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(document.documentElement.style.getPropertyValue("--scroll-pad-bottom")).toBe("0px");

    unmount();
    expect(document.documentElement.style.getPropertyValue("--scroll-pad-bottom")).toBe("");
  });

  it("leaves CSS fallback intact on public routes", () => {
    mockPathname = "/ut/journals/1234-5678";
    renderWithProviders(<FeedbackWidget />);

    expect(
      screen.getByRole("button", { name: commonMessages.feedback.reportIssue }),
    ).toBeInTheDocument();
    expect(document.documentElement.style.getPropertyValue("--scroll-pad-bottom")).toBe("");
  });
});

describe("GapMatrix horizontal scroll-padding", () => {
  it("syncs --matrix-sticky-col-width from sticky Approach header", () => {
    const { unmount } = renderWithProviders(
      <GapMatrix
        methods={[
          {
            id: "m1",
            label: "Organ-on-a-chip microfluidics",
            short: "OoC",
            abstraction: "in vitro",
            query: "organ-on-a-chip",
            all_total: 100,
            total: 12,
            inst_total: 2,
            years: { "2024": 6, "2025": 6 },
            openalex_ids: [],
            scale: null,
            notes: null,
            measured: {},
          },
        ]}
        targets={[
          {
            id: "t1",
            label: "Lung",
            kind: "organ",
            query: "lung",
            total: 12,
            years: { "2024": 6, "2025": 6 },
            inst_total: 2,
          },
          {
            id: "t2",
            label: "Sensor",
            kind: "device",
            query: "sensor",
            total: 5,
            years: { "2024": 2, "2025": 3 },
            inst_total: 1,
          },
        ]}
        cells={[
          {
            key: "m1|t1",
            m: "m1",
            t: "t1",
            total: 12,
            inst: 2,
            modifier: null,
            modifier_inst: null,
            years: { "2024": 6, "2025": 6 },
            top: [],
            expected: 10,
            gap: false,
            verdict: "as expected",
          },
        ]}
        overrides={{}}
        rules={{ min_expected: 5, deficit_ratio: 0.5, surplus_ratio: 1.5 }}
        gapPapers={5}
        hasInstitution
        curation={{}}
        onCuration={vi.fn()}
        onCalibrationChange={vi.fn()}
        onOpenCell={vi.fn()}
        onFilterMap={vi.fn()}
      />,
    );

    const region = screen.getByRole("region", { name: "Approach by target gap matrix" });
    expect(region.style.scrollPaddingLeft).toBe("var(--matrix-sticky-col-width, 11rem)");

    const observer = MockResizeObserver.instances[0];
    expect(observer).toBeDefined();

    act(() => {
      observer.trigger({ width: 210 });
    });
    expect(region.style.getPropertyValue("--matrix-sticky-col-width")).toBe("218px");

    unmount();
    expect(observer.disconnected).toBe(true);
    expect(region.style.getPropertyValue("--matrix-sticky-col-width")).toBe("");
  });
});
