import { cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { OverviewSection } from "@/components/admin/sections/overview-section";
import admin from "@/messages/en/admin.json";

vi.mock("@/lib/admin", () => ({
  useAdminToken: () => ["test-token", vi.fn()],
}));

vi.mock("@/hooks/use-admin-resource", () => ({
  useAdminResource: () => ({
    data: null,
    setData: vi.fn(),
    loading: false,
    error: null,
    setError: vi.fn(),
    refresh: vi.fn(),
  }),
}));

afterEach(() => {
  cleanup();
});

describe("OverviewSection", () => {
  it("exposes an accessible name on the recent harvest runs View all link", () => {
    render(
      <NextIntlClientProvider locale="en" messages={{ admin }}>
        <OverviewSection basePath="/admin" />
      </NextIntlClientProvider>,
    );

    const link = screen.getByRole("link", { name: "View all harvest runs" });
    expect(link).toHaveAttribute("href", "/admin/runs");
    expect(link).toHaveTextContent("View all");
  });
});
