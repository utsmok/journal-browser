import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { readCitedParams } from "@/components/cited/cited-params";
import { ScenarioPanel } from "@/components/cited/scenario-panel";
import charts from "@/messages/en/charts.json";
import cited from "@/messages/en/cited.json";
import common from "@/messages/en/common.json";

const useCitedScenarioMock = vi.fn();

vi.mock("@/hooks/use-api", () => ({
  useCitedScenario: (...args: unknown[]) => useCitedScenarioMock(...args),
}));

beforeEach(() => {
  useCitedScenarioMock.mockReset();
  useCitedScenarioMock.mockReturnValue({
    data: {
      total_needs_access_uncovered: 200,
      excluded: { book: 0, repository: 0, unknown: 0 },
      rows: [
        {
          publisher_id: "pub-elsevier",
          publisher_name: "Elsevier",
          needs_access_uncovered: 120,
        },
        {
          publisher_id: "pub-springer",
          publisher_name: "Springer Nature",
          needs_access_uncovered: 80,
        },
      ],
    },
    isPending: false,
    isFetching: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  });
});

afterEach(cleanup);

function renderScenario(pick: string[], update = vi.fn()) {
  const params = {
    ...readCitedParams(new URLSearchParams("tab=gaps")),
    pick,
  };
  return {
    update,
    ...render(
      <NextIntlClientProvider locale="en" messages={{ cited, charts, common }}>
        <ScenarioPanel params={params} update={update} quickPicks={[]} />
      </NextIntlClientProvider>,
    ),
  };
}

describe("ScenarioPanel", () => {
  it("exposes Remove {name} via aria-label without title on picked-publisher chips", () => {
    const { update } = renderScenario(["pub-elsevier", "pub-loading"]);

    const resolvedBtn = screen.getByRole("button", { name: "Remove Elsevier" });
    expect(resolvedBtn).toHaveTextContent("Elsevier");
    expect(resolvedBtn).not.toHaveAttribute("title");
    expect(resolvedBtn.getAttribute("aria-label")).toContain(resolvedBtn.textContent ?? "");

    const fallbackBtn = screen.getByRole("button", { name: "Remove pub-loading" });
    expect(fallbackBtn).toHaveTextContent("pub-loading");
    expect(fallbackBtn).not.toHaveAttribute("title");
    expect(fallbackBtn.getAttribute("aria-label")).toContain(fallbackBtn.textContent ?? "");

    fireEvent.click(resolvedBtn);
    expect(update).toHaveBeenCalledWith({ pick: ["pub-loading"] });
  });
});
