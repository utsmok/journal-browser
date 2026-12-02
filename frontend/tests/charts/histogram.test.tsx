import { cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, expect, it } from "vitest";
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

function renderChart(marker?: { index: number; label: string }) {
  return render(
    <NextIntlClientProvider locale="en" messages={{ charts }}>
      <Histogram
        bars={bars}
        xName="age"
        formatValue={fmt}
        marker={marker}
        ariaLabel="References by age"
      />
    </NextIntlClientProvider>,
  );
}

afterEach(cleanup);

it("lists each part and the total in the hover tooltip", () => {
  renderChart();
  expect(screen.getByTitle("Gold 12, Closed 8, total 20")).toBeInTheDocument();
  expect(screen.getByTitle("Gold 5, Closed 5, total 10")).toBeInTheDocument();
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
