import { useQueryClient } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";

vi.mock("next/navigation", () => ({ usePathname: () => "/ut" }));

const siteFallback = {
  name: "University of Twente",
  short: "UT",
  libraryUrl: "",
  oaGuideUrl: "",
  supportEmail: "",
  adminContact: null,
  researchPortalUrl: "",
};

function GcTime() {
  return <output>{String(useQueryClient().getDefaultOptions().queries?.gcTime)}</output>;
}

// React reads window.event before it renders, so jsdom's window goes away
// inside the tree, for the components that build the query client, and comes
// back in the first child, before any effect runs.
function WithoutWindow({ children }: { children: ReactNode }) {
  vi.stubGlobal("window", undefined);
  return children;
}

function WithWindowAgain() {
  vi.unstubAllGlobals();
  return null;
}

describe("Providers", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sets no garbage-collection time during a server render", () => {
    const { container } = render(
      <WithoutWindow>
        <Providers siteFallback={siteFallback}>
          <WithWindowAgain />
          <GcTime />
        </Providers>
      </WithoutWindow>,
    );
    expect(container.querySelector("output")?.textContent).toBe("Infinity");
  });

  it("keeps fifteen minutes in the browser", () => {
    const { container } = render(
      <Providers siteFallback={siteFallback}>
        <GcTime />
      </Providers>,
    );
    expect(container.querySelector("output")?.textContent).toBe("900000");
  });
});
