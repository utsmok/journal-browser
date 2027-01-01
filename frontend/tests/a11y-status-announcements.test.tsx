import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { LoginForm } from "@/components/admin/login-form";
import { FeedbackWidget } from "@/components/feedback/feedback-widget";
import { CopyButton } from "@/components/journal/shared";
import { ShortlistView } from "@/components/shortlist/shortlist-view";
import { StatusMessage } from "@/components/ui/status-message";
import { clearShortlist, saveJournals } from "@/lib/shortlist";
import adminMessages from "@/messages/en/admin.json";
import commonMessages from "@/messages/en/common.json";
import homeMessages from "@/messages/en/home.json";
import journalsMessages from "@/messages/en/journals.json";
import shortlistMessages from "@/messages/en/shortlist.json";

vi.mock("next/navigation", () => ({
  usePathname: () => "/ut/search",
  useParams: () => ({ inst: "ut" }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({
    name: "University of Twente",
    short: "UT",
    windowStart: 2020,
    windowEnd: 2025,
  }),
}));

vi.mock("@/hooks/use-institution", () => ({
  useInstitution: () => "ut",
}));

vi.mock("@/hooks/use-year-filter", () => ({
  useYearRange: () => ({ year_from: 2020, year_to: 2025 }),
}));

const messages = {
  admin: adminMessages,
  common: commonMessages,
  home: homeMessages,
  journals: journalsMessages,
  shortlist: shortlistMessages,
};

function renderWithProviders(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={messages}>
        {ui}
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("StatusMessage", () => {
  it("stays mounted with sr-only when empty and supports status, error, and inline modes", () => {
    const { rerender } = render(<StatusMessage>{null}</StatusMessage>);
    const status = screen.getByRole("status");
    expect(status.tagName).toBe("DIV");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveAttribute("aria-atomic", "true");
    expect(status).toHaveClass("sr-only");

    rerender(<StatusMessage>Saved</StatusMessage>);
    expect(status).toHaveTextContent("Saved");
    expect(status).not.toHaveClass("sr-only");

    rerender(
      <StatusMessage variant="error" inline>
        Failed to save
      </StatusMessage>,
    );
    const alert = screen.getByRole("alert");
    expect(alert.tagName).toBe("SPAN");
    expect(alert).not.toHaveAttribute("aria-live");
    expect(alert).toHaveAttribute("aria-atomic", "true");
    expect(alert).toHaveTextContent("Failed to save");
  });
});

describe("Journal CopyButton", () => {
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

  it("keeps button aria-label stable without aria-live and announces success and failure via persistent status", async () => {
    renderWithProviders(<CopyButton text="1234-5678" label="ISSN-L" />);

    const btn = screen.getByRole("button", { name: "Copy ISSN-L" });
    expect(btn).not.toHaveAttribute("aria-live");

    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveAttribute("aria-atomic", "true");
    expect(status).toHaveClass("sr-only");
    expect(status).toHaveTextContent("");

    await act(async () => {
      fireEvent.click(btn);
      await Promise.resolve();
    });
    expect(writeText).toHaveBeenCalledWith("1234-5678");
    expect(btn).toHaveAttribute("aria-label", "Copy ISSN-L");
    expect(status).toHaveTextContent("ISSN-L copied to clipboard");

    act(() => {
      vi.advanceTimersByTime(1500);
    });
    expect(status).toHaveTextContent("");

    writeText.mockRejectedValueOnce(new Error("denied"));
    await act(async () => {
      fireEvent.click(btn);
      await Promise.resolve();
    });
    expect(btn).toHaveAttribute("aria-label", "Copy ISSN-L");
    expect(status).toHaveTextContent("Could not copy ISSN-L");

    act(() => {
      vi.advanceTimersByTime(1500);
    });
    expect(status).toHaveTextContent("");
  });
});

describe("FeedbackWidget validation and manual close", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  it("rejects whitespace-only input with aria-invalid, aria-describedby, and role=alert without posting", () => {
    renderWithProviders(<FeedbackWidget />);
    fireEvent.click(screen.getByRole("button", { name: "Report an issue" }));

    const titleInput = screen.getByLabelText("Title");
    const descriptionArea = screen.getByLabelText("Description");
    const alertRegion = screen.getByRole("alert");
    expect(alertRegion).toBeEmptyDOMElement();

    fireEvent.change(titleInput, { target: { value: "   " } });
    fireEvent.change(descriptionArea, { target: { value: "  \n\t " } });
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));

    expect(fetch).not.toHaveBeenCalled();
    expect(titleInput).toHaveAttribute("aria-invalid", "true");
    expect(descriptionArea).toHaveAttribute("aria-invalid", "true");

    const titleErrorId = titleInput.getAttribute("aria-describedby");
    const descErrorId = descriptionArea.getAttribute("aria-describedby");
    expect(titleErrorId).toBeTruthy();
    expect(descErrorId).toBeTruthy();
    expect(document.getElementById(titleErrorId!)).toHaveTextContent(
      commonMessages.feedback.titleRequired,
    );
    expect(document.getElementById(descErrorId!)).toHaveTextContent(
      commonMessages.feedback.descriptionRequired,
    );
    expect(alertRegion).toHaveTextContent(commonMessages.feedback.titleRequired);
    expect(alertRegion).toHaveTextContent(commonMessages.feedback.descriptionRequired);
  });

  it("stays open after submission without auto-close timer, focuses Close, and resets state on close", async () => {
    vi.useFakeTimers();
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 1 }), { status: 201 }),
    );
    renderWithProviders(<FeedbackWidget />);
    fireEvent.click(screen.getByRole("button", { name: "Report an issue" }));

    const statusRegion = screen.getByRole("status");
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Broken link" } });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "Link returns 404." },
    });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Send report" }));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(statusRegion).toHaveTextContent(commonMessages.feedback.success);
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    // Advance well past the removed 2-second auto-close timer; dialog must stay open.
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    const closeButtons = screen.getAllByRole("button", { name: "Close" });
    const manualCloseBtn = closeButtons[closeButtons.length - 1];
    expect(document.activeElement).toBe(manualCloseBtn);

    fireEvent.click(manualCloseBtn);
    expect(screen.queryByRole("dialog")).toBeNull();

    // Reopening shows a reset form.
    fireEvent.click(screen.getByRole("button", { name: "Report an issue" }));
    expect(screen.getByLabelText("Title")).toHaveValue("");
    expect(screen.getByLabelText("Description")).toHaveValue("");
  });
});

describe("Persistent live regions in admin and shortlist views", () => {
  it("mounts an empty role=alert in LoginForm and announces login errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response("nope", { status: 403 })));
    renderWithProviders(<LoginForm onToken={vi.fn()} />);

    const alertRegion = screen.getByRole("alert");
    expect(alertRegion).toBeEmptyDOMElement();

    fireEvent.change(screen.getByLabelText(adminMessages.login.passwordLabel), {
      target: { value: "wrong" },
    });
    fireEvent.click(screen.getByRole("button", { name: adminMessages.login.signIn }));

    await waitFor(() => {
      expect(alertRegion).toHaveTextContent(adminMessages.login.wrongPassword);
    });
  });

  it("keeps fallback URL input outside role=status when ShortlistView copy fails", async () => {
    const writeText = vi.fn().mockRejectedValue(new Error("insecure"));
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    saveJournals("ut", [{ issnL: "1234-5678", title: "Journal One" }]);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            items: [],
            missing: ["1234-5678"],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    renderWithProviders(<ShortlistView shared={false} sharedIssnLs={[]} />);

    const copyBtn = await screen.findByRole("button", { name: shortlistMessages.actions.copyLink });
    fireEvent.click(copyBtn);

    await waitFor(() => {
      const statuses = screen.getAllByRole("status");
      expect(
        statuses.some((el) => el.textContent?.includes(shortlistMessages.actions.linkCopyFailed)),
      ).toBe(true);
    });

    const fallbackInput = screen.getByRole("textbox", { name: shortlistMessages.actions.copyLink });
    expect(fallbackInput).toHaveAttribute("readonly");
    expect(fallbackInput.closest('[role="status"]')).toBeNull();
    clearShortlist("ut");
  });
});
