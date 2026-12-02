import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";

import { Sparkline } from "@/components/charts/sparkline";

afterEach(cleanup);

it("labels the chart for assistive technology", () => {
  render(<Sparkline values={[1, 2, 3]} ariaLabel="References per citing year" />);
  expect(screen.getByRole("img", { name: "References per citing year" })).toBeInTheDocument();
});

it("shows the values in a visually hidden table", () => {
  render(<Sparkline values={[1200, null, 3400]} ariaLabel="s" />);
  expect(screen.getByRole("cell", { name: "1,200" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "—" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "3,400" })).toBeInTheDocument();
});

it("breaks the line at a null value", () => {
  const { container } = render(<Sparkline values={[2, 3, null, 8, 9]} ariaLabel="s" />);
  const svg = container.querySelector("svg");
  expect(svg?.querySelectorAll("polyline")).toHaveLength(2);
});

it("draws nothing for a value with no non-null neighbours", () => {
  const { container } = render(<Sparkline values={[2, null, 8]} ariaLabel="s" />);
  const svg = container.querySelector("svg");
  expect(svg?.querySelectorAll("polyline")).toHaveLength(0);
});

it("keeps one continuous line when no value is null", () => {
  const { container } = render(<Sparkline values={[2, 5, 8]} ariaLabel="s" />);
  const svg = container.querySelector("svg");
  expect(svg?.querySelectorAll("polyline")).toHaveLength(1);
});

it("uses the color the caller passes", () => {
  const { container } = render(<Sparkline values={[1, 2]} color="#123456" ariaLabel="s" />);
  expect(container.querySelector("polyline")).toHaveAttribute("stroke", "#123456");
});
