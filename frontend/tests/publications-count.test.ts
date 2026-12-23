import { describe, expect, it } from "vitest";

import { publicationsCount } from "@/components/author/publications-count";
import type { AuthorProfile } from "@/lib/api";

type Profile = Pick<AuthorProfile, "works" | "oa_by_year">;

function profile(listed: number, worksByYear: number[]): Profile {
  return {
    works: Array.from({ length: listed }, () => ({})) as Profile["works"],
    oa_by_year: worksByYear.map((total, i) => ({ year: 2026 - i, total })) as Profile["oa_by_year"],
  };
}

describe("publicationsCount", () => {
  it("counts the listed publications while the list is complete", () => {
    // One book rides along in a list of 119 works.
    expect(publicationsCount(profile(120, [94, 20, 5]))).toBe(120);
  });

  it("shows the total of the yearly counts as a lower bound once the list is cut", () => {
    // 200 newest works plus 6 books are listed; 464 works exist.
    expect(publicationsCount(profile(206, [300, 100, 64]))).toBe("464+");
  });

  it("never shows a bound below the number of listed rows", () => {
    expect(publicationsCount(profile(206, [201]))).toBe("206+");
  });
});
