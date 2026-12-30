import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { CopyButton, RecordField } from "@/components/admin/record";
import admin from "@/messages/en/admin.json";
import common from "@/messages/en/common.json";

const writeText = vi.fn<(text: string) => Promise<void>>();

beforeEach(() => {
  vi.useFakeTimers();
  writeText.mockReset();
  writeText.mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("RecordField and CopyButton with useClipboardStatus", () => {
  it("renders a native button inside RecordField and announces copy status politely", async () => {
    render(
      <NextIntlClientProvider locale="en" messages={{ common, admin }}>
        <dl>
          <RecordField label="ORCID" value="0000-0001-2345-6789" mono />
        </dl>
      </NextIntlClientProvider>,
    );

    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent("");

    const btn = screen.getByRole("button", { name: "0000-0001-2345-6789" });
    expect(btn.tagName).toBe("BUTTON");
    expect(btn).toHaveAttribute("type", "button");
    expect(btn.closest("dd")).not.toBeNull();
    expect(btn).toHaveClass("focus-visible:ring-2", "focus-visible:ring-[var(--ring)]");

    await act(async () => {
      fireEvent.click(btn);
      await Promise.resolve();
    });

    expect(writeText).toHaveBeenCalledWith("0000-0001-2345-6789");
    expect(status).toHaveTextContent("ORCID copied to clipboard");

    act(() => {
      vi.advanceTimersByTime(1500);
    });
    expect(status).toHaveTextContent("");
  });

  it("renders an anchor instead of a copy button when href is provided", () => {
    render(
      <NextIntlClientProvider locale="en" messages={{ common, admin }}>
        <dl>
          <RecordField label="OpenAlex" value="W123" href="https://openalex.org/W123" />
        </dl>
      </NextIntlClientProvider>,
    );

    expect(screen.getByRole("link", { name: "W123" })).toHaveAttribute(
      "href",
      "https://openalex.org/W123",
    );
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("announces clipboard copy in CopyButton and fails silently when clipboard rejects", async () => {
    render(
      <NextIntlClientProvider locale="en" messages={{ common, admin }}>
        <CopyButton text='{"ok":true}' label="Copy record" />
      </NextIntlClientProvider>,
    );

    const btn = screen.getByRole("button", { name: "Copy record" });
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent("");

    // Rejection is caught silently without false announcement
    writeText.mockRejectedValueOnce(new Error("denied"));
    await act(async () => {
      fireEvent.click(btn);
      await Promise.resolve();
    });
    expect(status).toHaveTextContent("");
    expect(btn).toHaveTextContent("Copy record");

    // Success updates button text and polite status region
    await act(async () => {
      fireEvent.click(btn);
      await Promise.resolve();
    });
    expect(btn).toHaveTextContent("Copied");
    expect(status).toHaveTextContent("Copied to clipboard");

    act(() => {
      vi.advanceTimersByTime(1500);
    });
    expect(btn).toHaveTextContent("Copy record");
    expect(status).toHaveTextContent("");
  });
});
