import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { Histogram } from "@/components/charts/histogram";
import charts from "@/messages/en/charts.json";

const fmt = (value: number) => String(value);

const bars = [
  {
    label: "0-3",
    parts: [
      { id: "gold", label: "Gold", color: "#f4aa2a", value: 12 },
      { id: "closed", label: "Closed", color: "#64748b", value: 8 },
    ],
  },
  {
    label: "4-7",
    parts: [
      { id: "gold", label: "Gold", color: "#f4aa2a", value: 5 },
      { id: "closed", label: "Closed", color: "#64748b", value: 5 },
      { id: "diamond", label: "Diamond", color: "#4fe4f8", value: 0 },
    ],
  },
];

function renderChart(marker?: { index: number; label: string }, customBars = bars) {
  return render(
    <NextIntlClientProvider locale="en" messages={{ charts }}>
      <Histogram
        bars={customBars}
        xName="age"
        formatValue={fmt}
        marker={marker}
        ariaLabel="References by age"
      />
    </NextIntlClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("lists each non-zero part and the total in the custom focus/hover tooltip", () => {
  renderChart();
  const plot = screen.getByRole("img", { name: "References by age" });
  fireEvent.focus(plot);
  const tooltip = screen.getByTestId("histogram-tooltip");
  expect(tooltip).toHaveTextContent("0-3");
  expect(tooltip).toHaveTextContent("Gold 12");
  expect(tooltip).toHaveTextContent("Closed 8");
  expect(tooltip).toHaveTextContent("total 20");
  fireEvent.keyDown(plot, { key: "ArrowRight" });
  expect(tooltip).toHaveTextContent("4-7");
  expect(tooltip).toHaveTextContent("Gold 5");
  expect(tooltip).toHaveTextContent("Closed 5");
  expect(tooltip).not.toHaveTextContent("Diamond");
  expect(tooltip).toHaveTextContent("total 10");
  fireEvent.blur(plot);
  expect(screen.queryByTestId("histogram-tooltip")).not.toBeInTheDocument();
});

it("updates the tooltip on pointer hover", () => {
  renderChart();
  const plot = screen.getByRole("img", { name: "References by age" });
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
    left: 0,
    width: 200,
    height: 100,
    top: 0,
    right: 200,
    bottom: 100,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  } as DOMRect);
  fireEvent.pointerMove(plot, { clientX: 150 });
  expect(screen.getByTestId("histogram-tooltip")).toHaveTextContent("4-7");
  fireEvent.pointerLeave(plot);
  expect(screen.queryByTestId("histogram-tooltip")).not.toBeInTheDocument();
});

it("keeps zero-value parts out of the tooltip but shows them in the table", () => {
  renderChart();
  const row = screen.getByRole("row", { name: /4-7/ });
  expect(row).toHaveTextContent("0");
});

it("shows every bar with its parts, total and bar label in a hidden table", () => {
  renderChart();
  expect(screen.getByRole("columnheader", { name: "age" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "Gold" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "Diamond" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "total" })).toBeInTheDocument();
  const firstRow = screen.getByRole("row", { name: /0-3/ });
  expect(firstRow).toHaveTextContent("12");
  expect(firstRow).toHaveTextContent("8");
  expect(firstRow).toHaveTextContent("20");
});

it("labels the chart and its bars for assistive technology", () => {
  renderChart();
  expect(screen.getByRole("img", { name: "References by age" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "Gold" })).toBeInTheDocument();
});

it("renders the marker line with its label", () => {
  renderChart({ index: 1, label: "median 4 years" });
  expect(screen.getByText("median 4 years")).toBeInTheDocument();
});

it("renders nothing without bars", () => {
  const { container } = render(
    <NextIntlClientProvider locale="en" messages={{ charts }}>
      <Histogram bars={[]} xName="age" formatValue={fmt} ariaLabel="empty" />
    </NextIntlClientProvider>,
  );
  expect(container).toBeEmptyDOMElement();
});

it("clamps marker label position near left and right edges", () => {
  const manyBars = Array.from({ length: 31 }, (_, i) => ({
    label: i === 30 ? "30+" : String(i),
    parts: [{ id: "a", label: "a", color: "#111", value: 10 }],
  }));
  const { unmount } = renderChart({ index: 0, label: "median 0" }, manyBars);
  expect(screen.getByTestId("histogram-marker")).toHaveStyle({ left: "12%" });
  unmount();
  renderChart({ index: 30, label: "median 30+" }, manyBars);
  expect(screen.getByTestId("histogram-marker")).toHaveStyle({ left: "88%" });
});

it("auto-thins x-axis labels when bars.length > 16", () => {
  const manyBars = Array.from({ length: 31 }, (_, i) => ({
    label: i === 30 ? "30+" : String(i),
    parts: [{ id: "a", label: "a", color: "#111", value: 10 }],
  }));
  const { container } = renderChart(undefined, manyBars);
  const tickRow = container.querySelector(".mt-1.flex.gap-2 .flex.min-w-0.flex-1");
  const visibleTicks = Array.from(tickRow?.querySelectorAll("span") ?? [])
    .map((el) => el.textContent)
    .filter(Boolean);
  expect(visibleTicks).toEqual(["0", "5", "10", "15", "20", "25", "30+"]);
});
