import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";

import { Heatmap } from "@/components/charts/heatmap";
import charts from "@/messages/en/charts.json";

const fmt = (value: number) => value.toLocaleString("en");
const label = (x: string, y: string, value: number | null) => `${y} cites ${x}: ${value ?? 0} refs`;

const xLabels = ["1990", "1991"];
const yLabels = ["2020", "2021"];
const values = [
  [10, 1000],
  [100, null],
];

function renderHeatmap(props: Partial<Parameters<typeof Heatmap>[0]> = {}) {
  return render(
    <NextIntlClientProvider locale="en" messages={{ charts }}>
      <Heatmap
        xLabels={xLabels}
        yLabels={yLabels}
        values={values}
        xName="publication year"
        yName="citing year"
        formatValue={fmt}
        cellLabel={label}
        {...props}
      />
    </NextIntlClientProvider>,
  );
}

afterEach(cleanup);

it("names every cell with the caller's label, including zero and null cells", () => {
  renderHeatmap({
    values: [
      [10, 0],
      [null, 100],
    ],
  });
  expect(screen.getByRole("gridcell", { name: "2020 cites 1990: 10 refs" })).toBeInTheDocument();
  expect(screen.getByRole("gridcell", { name: "2020 cites 1991: 0 refs" })).toBeInTheDocument();
  expect(screen.getByRole("gridcell", { name: "2021 cites 1990: 0 refs" })).toBeInTheDocument();
  expect(screen.getByRole("gridcell", { name: "2021 cites 1991: 100 refs" })).toBeInTheDocument();
});

it("repeats the cell label as its tooltip", () => {
  renderHeatmap();
  expect(screen.getByTitle("2021 cites 1990: 100 refs")).toBeInTheDocument();
});

it("shows the full grid in a visually hidden table", () => {
  renderHeatmap();
  const table = screen.getByRole("table", { name: "citing year by publication year" });
  expect(within(table).getByRole("columnheader", { name: "citing year" })).toBeInTheDocument();
  expect(within(table).getByRole("columnheader", { name: "1990" })).toBeInTheDocument();
  const row2021 = within(table).getByRole("row", { name: /^2021/ });
  const cells = within(row2021).getAllByRole("cell");
  expect(cells.map((cell) => cell.textContent)).toEqual(["100", "—"]);
});

it("moves focus between cells with the arrow keys", () => {
  renderHeatmap();
  const cells = screen.getAllByRole("gridcell");
  cells[0].focus();
  expect(document.activeElement).toBe(cells[0]);
  fireEvent.keyDown(cells[0], { key: "ArrowRight" });
  expect(document.activeElement).toBe(cells[1]);
  fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
  expect(document.activeElement).toBe(cells[3]);
});

it("shades cells on a base-10 log scale between the non-zero extremes", () => {
  renderHeatmap();
  // jsdom 31 resolves computed colors (a var() chain becomes transparent),
  // so assert the inline style the component writes.
  const bgOf = (title: string) => screen.getByTitle(title).style.backgroundColor;
  expect(bgOf("2020 cites 1990: 10 refs")).toBe(
    "color-mix(in srgb, var(--primary) 15%, var(--card))",
  );
  expect(bgOf("2021 cites 1990: 100 refs")).toBe(
    "color-mix(in srgb, var(--primary) 57%, var(--card))",
  );
  expect(bgOf("2020 cites 1991: 1000 refs")).toBe(
    "color-mix(in srgb, var(--primary) 100%, var(--card))",
  );
  expect(bgOf("2021 cites 1991: 0 refs")).toBe("var(--card)");
});

it("explains the legend with the non-zero range", () => {
  renderHeatmap();
  expect(screen.getByText("Darker means more, on a log scale")).toBeInTheDocument();
  expect(screen.getByText("10 to 1,000")).toBeInTheDocument();
});

it("renders nothing without labels", () => {
  const { container } = renderHeatmap({ xLabels: [] });
  expect(container).toBeEmptyDOMElement();
});

it("updates the hover/focus readout bar on pointer enter and focus", () => {
  renderHeatmap();
  const readout = screen.getByTestId("heatmap-readout");
  expect(readout).toHaveTextContent("");
  const cell = screen.getByRole("gridcell", { name: "2021 cites 1990: 100 refs" });
  fireEvent.pointerEnter(cell);
  expect(readout).toHaveTextContent("2021 cites 1990: 100 refs");
  fireEvent.pointerLeave(screen.getByRole("grid"));
  expect(readout).toHaveTextContent("");
  fireEvent.focus(cell);
  expect(readout).toHaveTextContent("2021 cites 1990: 100 refs");
});

it("auto-thins x-axis labels for wide year grids keeping first, 5-year marks, and last", () => {
  const wideX = ["earlier", ...Array.from({ length: 37 }, (_, i) => String(1990 + i))];
  const { container } = renderHeatmap({
    xLabels: wideX,
    yLabels: ["2026"],
    values: [wideX.map(() => 10)],
  });
  const tickRow = container.querySelector(".mt-1.flex .flex.min-w-0.flex-1");
  const visibleTicks = Array.from(tickRow?.querySelectorAll("span") ?? [])
    .map((el) => el.textContent)
    .filter(Boolean);
  expect(visibleTicks).toEqual([
    "earlier",
    "1990",
    "1995",
    "2000",
    "2005",
    "2010",
    "2015",
    "2020",
    "2026",
  ]);
});
