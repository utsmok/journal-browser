import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import Link from "next/link";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import common from "@/messages/en/common.json";

let mockPathname = "/ut/deals";

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));

vi.mock("@/hooks/use-api", () => ({
  useInstitutionsDirectory: () => ({
    data: [
      { code: "ut", name: "University of Twente", short_name: "UT" },
      { code: "tudelft", name: "TU Delft", short_name: "TUD" },
    ],
  }),
}));

vi.mock("@/hooks/use-institution", () => ({
  useInstitutionRow: () => ({ cited_works_enabled: true }),
}));

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({ short: "UT", name: "University of Twente" }),
}));

import { BrandLink, SiteNav } from "@/components/site-nav";
import { NavDropdown } from "@/components/ui/nav-dropdown";

beforeEach(() => {
  mockPathname = "/ut/deals";
});

afterEach(cleanup);

describe("NavDropdown primitive", () => {
  it("renders disclosure trigger and semantic list without menu roles", () => {
    render(
      <NavDropdown trigger="Resources">
        {({ close }) => (
          <>
            <li>
              <Link href="/a" onClick={close}>
                Item A
              </Link>
            </li>
            <li>
              <Link href="/b" onClick={close}>
                Item B
              </Link>
            </li>
          </>
        )}
      </NavDropdown>,
    );

    const trigger = screen.getByRole("button", { name: "Resources" });
    expect(trigger).toHaveAttribute("type", "button");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).not.toHaveAttribute("aria-haspopup");
    const panelId = trigger.getAttribute("aria-controls");
    expect(panelId).toBeTruthy();
    expect(screen.queryByRole("list")).toBeNull();

    fireEvent.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("list");
    expect(list.id).toBe(panelId);
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.queryByRole("menuitem")).toBeNull();
    expect(screen.getByRole("link", { name: "Item A" })).toHaveAttribute("href", "/a");
    expect(screen.getByRole("link", { name: "Item B" })).toHaveAttribute("href", "/b");
  });

  it("closes on Escape and restores focus to the trigger button", () => {
    render(
      <NavDropdown trigger="Resources">
        <li>
          <Link href="/a">Item A</Link>
        </li>
      </NavDropdown>,
    );

    const trigger = screen.getByRole("button", { name: "Resources" });
    fireEvent.click(trigger);
    const link = screen.getByRole("link", { name: "Item A" });
    link.focus();
    expect(document.activeElement).toBe(link);

    fireEvent.keyDown(link, { key: "Escape" });

    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list")).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it("closes on outside pointerdown and when focus leaves the container", () => {
    render(
      <div>
        <NavDropdown trigger="Resources">
          <li>
            <Link href="/a">Item A</Link>
          </li>
          <li>
            <Link href="/b">Item B</Link>
          </li>
        </NavDropdown>
        <button type="button">Outside</button>
      </div>,
    );

    const trigger = screen.getByRole("button", { name: "Resources" });
    const outside = screen.getByRole("button", { name: "Outside" });

    // Open, move focus between trigger and link inside -> stays open
    fireEvent.click(trigger);
    const linkA = screen.getByRole("link", { name: "Item A" });
    const linkB = screen.getByRole("link", { name: "Item B" });
    fireEvent.blur(trigger, { relatedTarget: linkA });
    expect(trigger).toHaveAttribute("aria-expanded", "true");

    // A click on a link that takes no focus (Safari) blurs without a target
    fireEvent.blur(trigger, { relatedTarget: null });
    expect(trigger).toHaveAttribute("aria-expanded", "true");

    // Blur leaving container (e.g. tabbing past the last link) -> closes
    fireEvent.blur(linkB, { relatedTarget: outside });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list")).toBeNull();

    // Open again, then outside pointerdown -> closes
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    fireEvent.pointerDown(outside);
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("closes automatically on route change", () => {
    const { rerender } = render(
      <NavDropdown trigger="Resources">
        <li>
          <Link href="/a">Item A</Link>
        </li>
      </NavDropdown>,
    );

    const trigger = screen.getByRole("button", { name: "Resources" });
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");

    mockPathname = "/ut/cited";
    rerender(
      <NavDropdown trigger="Resources">
        <li>
          <Link href="/a">Item A</Link>
        </li>
      </NavDropdown>,
    );

    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list")).toBeNull();
  });
});

describe("SiteNav and BrandLink disclosure dropdowns", () => {
  it("DataExplorerMenu uses disclosure navigation and restores focus on Escape", () => {
    render(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <SiteNav />
      </NextIntlClientProvider>,
    );

    const trigger = screen.getByRole("button", { name: common.nav.dataExplorer });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).not.toHaveAttribute("aria-haspopup");
    const panelId = trigger.getAttribute("aria-controls");
    expect(panelId).toBeTruthy();

    fireEvent.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("list");
    expect(list.id).toBe(panelId);
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.queryByRole("menuitem")).toBeNull();

    const links = list.querySelectorAll("a");
    expect(links).toHaveLength(2);
    links[0].focus();
    fireEvent.keyDown(links[0], { key: "Escape" });

    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(document.activeElement).toBe(trigger);
  });

  it("InstitutionSwitcher uses disclosure navigation, restores focus on Escape, and closes on blur out", () => {
    render(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <div>
          <BrandLink />
          <button type="button">After header</button>
        </div>
      </NextIntlClientProvider>,
    );

    const trigger = screen.getByRole("button", {
      name: `${common.nav.switchInstitution} (UT)`,
    });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).not.toHaveAttribute("aria-haspopup");
    const panelId = trigger.getAttribute("aria-controls");
    expect(panelId).toBeTruthy();

    fireEvent.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("list");
    expect(list.id).toBe(panelId);
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.queryByRole("menuitem")).toBeNull();

    const allUnivLink = screen.getByRole("link", { name: common.nav.allUniversities });
    allUnivLink.focus();
    fireEvent.keyDown(allUnivLink, { key: "Escape" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(document.activeElement).toBe(trigger);

    // Reopen and tab past last link
    fireEvent.click(trigger);
    const lastLink = screen.getByRole("link", { name: common.nav.allUniversities });
    const afterHeader = screen.getByRole("button", { name: "After header" });
    fireEvent.blur(lastLink, { relatedTarget: afterHeader });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });
});
