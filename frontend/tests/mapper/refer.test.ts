import { describe, expect, it } from "vitest";

import { referredInstitution } from "@/lib/mapper/refer";

const CODES = ["utwente", "rug"];

describe("referredInstitution", () => {
  it("prefers the ?inst= query parameter", () => {
    expect(
      referredInstitution("?inst=rug", "https://journal-browser.nl/utwente/authors", CODES),
    ).toBe("rug");
  });

  it("ignores an unknown ?inst= value", () => {
    expect(referredInstitution("?inst=nope", null, CODES)).toBeNull();
  });

  it("falls back to the referrer's institution path segment", () => {
    expect(referredInstitution(null, "https://journal-browser.nl/utwente/deals", CODES)).toBe(
      "utwente",
    );
  });

  it("ignores a referrer that names no hosted institution", () => {
    expect(referredInstitution(null, "https://example.org/about", CODES)).toBeNull();
    expect(referredInstitution(null, "/mapper", CODES)).toBeNull();
  });

  it("returns null without any hint", () => {
    expect(referredInstitution(null, null, CODES)).toBeNull();
    expect(referredInstitution("?", "https://example.org", [])).toBeNull();
  });
});
