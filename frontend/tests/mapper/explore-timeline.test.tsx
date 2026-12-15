/** The timeline renders one dot per placed candidate with band colors,
 * and its summary names what is drawn (the table stays the accessible
 * view of the same rows). */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import CandidateTimeline, { type TimelineDatum } from "@/components/mapper/stages/explore/timeline";

const datum = (over: Partial<TimelineDatum>): TimelineDatum => ({
  work_id: 1,
  title: "A paper",
  year: 2024,
  score: 3,
  band: "recent",
  ...over,
});

describe("CandidateTimeline", () => {
  afterEach(cleanup);

  it("draws every candidate with a year and names the bands in the summary", () => {
    const rows = [
      datum({ work_id: 1, year: 2020, band: "foundational", score: 5 }),
      datum({ work_id: 2, year: 2025, band: "recent", score: 2 }),
      datum({ work_id: 3, year: null, band: "unknown" }), // not drawn
    ];
    render(<CandidateTimeline rows={rows} onSelect={vi.fn()} />);
    const chart = screen.getByRole("img");
    expect(chart).toBeTruthy();
    expect(chart.getAttribute("aria-label")).toContain("2 candidates");
    expect(chart.getAttribute("aria-label")).toContain("1 foundational");
    expect(chart.querySelectorAll("circle")).toHaveLength(2);
    // The dot tooltip carries the paper.
    const title = chart.querySelector("circle title");
    expect(title?.textContent).toContain("A paper");
  });

  it("renders an empty chart without crashing", () => {
    render(<CandidateTimeline rows={[]} onSelect={vi.fn()} />);
    expect(screen.getByRole("img").querySelectorAll("circle")).toHaveLength(0);
  });
});
