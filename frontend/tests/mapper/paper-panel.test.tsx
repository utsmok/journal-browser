import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { PaperPanel } from "@/components/mapper/map/paper-panel";
import type { Method, PanelState, Paper, Target } from "@/components/mapper/map/types";
import common from "@/messages/en/common.json";
import mapper from "@/messages/en/mapper.json";

const SAMPLE_PAPER: Paper = {
  id: "W1",
  work_id: "W1",
  title: "Microplastic transport in rivers",
  year: 2025,
  venue: "Water Research",
  doi: "10.1000/test",
  authors: "Jane Doe",
  cites: 12,
  inst: false,
  instPeople: [],
  instGroups: [],
  topic: null,
  methods: ["m1"],
  targets: ["t1"],
  probes: [],
  refs: [],
  abstract: null,
  x: 0.5,
  y: 0.5,
  cluster: 0,
};

const SAMPLE_METHOD: Method = {
  id: "m1",
  label: "FTIR",
  short: "FTIR",
  abstraction: "in vitro",
  query: "ftir",
  all_total: 100,
  total: 10,
  years: { "2025": 10 },
  inst_total: 0,
  openalex_ids: [],
  scale: null,
  notes: null,
  measured: {},
};

const SAMPLE_TARGET: Target = {
  id: "t1",
  label: "Rivers",
  kind: "device",
  query: "rivers",
  total: 10,
  years: { "2025": 10 },
  inst_total: 0,
};

const SAMPLE_STATE: PanelState = {
  mode: "papers",
  title: "Cell papers",
  papers: [SAMPLE_PAPER],
};

const writeText = vi.fn<(text: string) => Promise<void>>();

beforeEach(() => {
  // jsdom's HTMLDialogElement may not implement show()/close() natively
  if (!HTMLDialogElement.prototype.show) {
    HTMLDialogElement.prototype.show = function show() {
      this.setAttribute("open", "");
    };
  }
  if (!HTMLDialogElement.prototype.close) {
    HTMLDialogElement.prototype.close = function close() {
      this.removeAttribute("open");
    };
  }
  writeText.mockReset();
  writeText.mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function PanelHarness({ hideTriggerOnOpen = false }: { hideTriggerOnOpen?: boolean }) {
  const [state, setState] = React.useState<PanelState | null>(null);
  return (
    <NextIntlClientProvider locale="en" messages={{ common, mapper }}>
      <div>
        {!(hideTriggerOnOpen && state !== null) && (
          <button type="button" onClick={() => setState(SAMPLE_STATE)}>
            Open cell
          </button>
        )}
        <PaperPanel
          state={state}
          methods={[SAMPLE_METHOD]}
          targets={[SAMPLE_TARGET]}
          allPapersById={new Map([[SAMPLE_PAPER.id, SAMPLE_PAPER]])}
          onClose={() => setState(null)}
          onOpenPaper={vi.fn()}
          onFilterMap={vi.fn()}
        />
      </div>
    </NextIntlClientProvider>
  );
}

describe("PaperPanel with useNonModalDialog and useClipboardStatus", () => {
  it("focuses Close on open, stays non-modal, and restores focus on Escape and Close button", () => {
    render(<PanelHarness />);

    const trigger = screen.getByRole("button", { name: "Open cell" });
    vi.spyOn(trigger, "getClientRects").mockReturnValue([
      { width: 100, height: 32 } as DOMRect,
    ] as unknown as DOMRectList);

    // Open via trigger
    trigger.focus();
    fireEvent.click(trigger);

    const closeBtn = screen.getByRole("button", { name: "Close" });
    expect(document.activeElement).toBe(closeBtn);
    // Non-modal: background remains interactive (no inert on trigger)
    expect(trigger.closest("[inert]")).toBeNull();

    // Closing via Escape restores focus to trigger
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.activeElement).toBe(trigger);

    // Re-open and close via Close button restores focus to trigger
    fireEvent.click(trigger);
    const closeBtn2 = screen.getByRole("button", { name: "Close" });
    expect(document.activeElement).toBe(closeBtn2);
    fireEvent.click(closeBtn2);
    expect(document.activeElement).toBe(trigger);
  });

  it("writes BibTeX to clipboard and populates a persistent polite live region", async () => {
    render(<PanelHarness />);

    const trigger = screen.getByRole("button", { name: "Open cell" });
    fireEvent.click(trigger);

    const status = screen.getByRole("status", { hidden: true });
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent("");

    const copyBtn = screen.getByRole("button", { name: "Copy BibTeX" });
    await act(async () => {
      fireEvent.click(copyBtn);
      await Promise.resolve();
    });

    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText.mock.calls[0][0]).toContain("Microplastic transport in rivers");
    expect(copyBtn).toHaveTextContent("Copied BibTeX");
    expect(status).toHaveTextContent("BibTeX copied to clipboard");
  });
});
