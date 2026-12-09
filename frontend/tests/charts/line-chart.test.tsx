import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { LineChart } from "@/components/charts/line-chart";
import charts from "@/messages/en/charts.json";

const fmt = (value: number) => String(value);

const gold = {
  id: "gold",
  label: "Gold",
  color: "#f4aa2a",
  points: [
    { x: 2020, y: 1 },
    { x: 2021, y: 5 },
    { x: 2022, y: 8 },
    { x: 2023, y: null },
  ],
};
const closed = {
  id: "closed",
  label: "Closed",
  color: "#64748b",
  points: [
    { x: 2020, y: 4 },
    { x: 2021, y: 6 },
    { x: 2022, y: 3 },
    { x: 2023, y: 2 },
  ],
};

function renderChart(props: Partial<Parameters<typeof LineChart>[0]> = {}) {
  return render(
    <NextIntlClientProvider locale="en" messages={{ charts }}>
      <LineChart
        series={[gold, closed]}
        yLabel="references"
        formatValue={fmt}
        ariaLabel="References per citing year"
        {...props}
      />
    </NextIntlClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("shows every series and year in a visually hidden table", () => {
  renderChart();
  const table = screen.getByRole("table", {
    name: "References per citing year (references)",
  });
  expect(within(table).getByRole("columnheader", { name: "Gold" })).toBeInTheDocument();
  expect(within(table).getByRole("columnheader", { name: "Closed" })).toBeInTheDocument();
  const row2022 = within(table).getByRole("row", { name: /^2022/ });
  const cells = within(row2022).getAllByRole("cell");
  expect(cells.map((cell) => cell.textContent)).toEqual(["8", "3"]);
});

it("shows a gap for a null value in the hidden table", () => {
  renderChart();
  const row2023 = screen.getByRole("row", { name: /^2023/ });
  const cells = within(row2023).getAllByRole("cell");
  expect(cells.map((cell) => cell.textContent)).toEqual(["—", "2"]);
});

it("shows the tooltip for the latest year on focus and clears on blur", () => {
  renderChart();
  const plot = screen.getByRole("img", { name: "References per citing year" });
  fireEvent.focus(plot);
  expect(screen.getByText("Gold —")).toBeInTheDocument();
  expect(screen.getByText("Closed 2")).toBeInTheDocument();
  fireEvent.blur(plot);
  expect(screen.queryByText("Closed 2")).not.toBeInTheDocument();
});

it("moves the crosshair with the arrow keys", () => {
  renderChart();
  const plot = screen.getByRole("img", { name: "References per citing year" });
  fireEvent.focus(plot);
  fireEvent.keyDown(plot, { key: "ArrowLeft" });
  expect(screen.getByText("Gold 8")).toBeInTheDocument();
  expect(screen.getByText("Closed 3")).toBeInTheDocument();
  fireEvent.keyDown(plot, { key: "ArrowLeft" });
  expect(screen.getByText("Gold 5")).toBeInTheDocument();
  expect(screen.queryByText("Gold 8")).not.toBeInTheDocument();
});

it("snaps the crosshair to the hovered year", () => {
  renderChart();
  const plot = screen.getByRole("img", { name: "References per citing year" });
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
    left: 0,
    width: 400,
    height: 100,
    top: 0,
    right: 400,
    bottom: 100,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  } as DOMRect);
  fireEvent.pointerMove(plot, { clientX: 100 });
  expect(screen.getByText("Gold 5")).toBeInTheDocument();
  expect(screen.getByText("Closed 6")).toBeInTheDocument();
});

it("stacks the series and reports the total", () => {
  renderChart({ stacked: true });
  const plot = screen.getByRole("img", { name: "References per citing year" });
  fireEvent.focus(plot);
  expect(screen.getByText("Total 2")).toBeInTheDocument();
  const row2021 = screen.getByRole("row", { name: /^2021/ });
  const cells = within(row2021).getAllByRole("cell");
  expect(cells.map((cell) => cell.textContent)).toEqual(["5", "6", "11"]);
});

it("renders nothing without series", () => {
  const { container } = renderChart({ series: [] });
  expect(container).toBeEmptyDOMElement();
});

it("omits hiddenIds from the plot and tooltip", () => {
  const { container } = renderChart({ hiddenIds: new Set(["closed"]) });
  expect(container.querySelectorAll("polyline")).toHaveLength(1);
  const plot = screen.getByRole("img", { name: "References per citing year" });
  fireEvent.focus(plot);
  expect(screen.getByText("Gold —")).toBeInTheDocument();
  expect(screen.queryByText("Closed 2")).not.toBeInTheDocument();
});

it("highlights one series and dims the rest with highlightId", () => {
  const { container } = renderChart({ highlightId: "gold" });
  const lines = Array.from(container.querySelectorAll("polyline"));
  const goldLine = lines.find((el) => el.getAttribute("stroke") === gold.color);
  const closedLine = lines.find((el) => el.getAttribute("stroke") === closed.color);
  expect(goldLine).toHaveAttribute("stroke-width", "3");
  expect(goldLine).toHaveAttribute("stroke-opacity", "1");
  expect(closedLine).toHaveAttribute("stroke-opacity", "0.25");
});

it("sorts tooltip rows by value descending with nulls last", () => {
  renderChart();
  const plot = screen.getByRole("img", { name: "References per citing year" });
  fireEvent.focus(plot);
  const tooltip = screen.getByTestId("line-chart-tooltip");
  // At 2023: Closed = 2, Gold = null -> Closed must appear before Gold
  expect(tooltip.textContent).toMatch(/Closed 2.*Gold —/);
  fireEvent.keyDown(plot, { key: "ArrowLeft" });
  // At 2022: Gold = 8, Closed = 3 -> Gold must appear before Closed
  expect(tooltip.textContent).toMatch(/Gold 8.*Closed 3/);
});

it("renders scatterMarker at exact interpolated coordinates", () => {
  renderChart({
    scatterMarker: { x: 2021.5, y: 4, label: "Picked set", color: "#ff0000" },
  });
  const marker = screen.getByTestId("scatter-marker");
  // xs = [2020, 2021, 2022, 2023] -> px(1)=37.5%, px(2)=62.5%, midpoint=50%
  // max = 8 -> py(4) = 50%
  expect(marker).toHaveStyle({ left: "50%", top: "50%" });
  expect(marker).toHaveAttribute("title", "Picked set");
});

it("auto-thins x-axis ticks when xs.length > 14", () => {
  const longSeries = [
    {
      id: "s",
      label: "Curve",
      color: "#111",
      points: Array.from({ length: 20 }, (_, i) => ({ x: i + 1, y: i * 2 })),
    },
  ];
  const { container } = renderChart({ series: longSeries });
  const tickRow = container.querySelector(".mt-1.flex.gap-2 .flex.min-w-0.flex-1");
  const visibleTicks = Array.from(tickRow?.querySelectorAll("span") ?? [])
    .map((el) => el.textContent)
    .filter(Boolean);
  expect(visibleTicks[0]).toBe("1");
  expect(visibleTicks.at(-1)).toBe("20");
  expect(visibleTicks.length).toBeLessThan(10);
});
