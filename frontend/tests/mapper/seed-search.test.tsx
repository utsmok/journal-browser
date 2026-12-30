import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { SeedSearch } from "@/components/mapper/inputs/seeds";
import mapperWorkspace from "@/messages/en/mapperWorkspace.json";

const mapperGetMock = vi.fn();

vi.mock("@/lib/mapper/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  mapperGet: (...args: unknown[]) => mapperGetMock(...args),
  mapperPost: vi.fn(),
}));

const SAMPLE_WORKS = [
  { openalex_id: "W1", title: "Open Access Citation Advantage", hint: "2020", cited_by_count: 55 },
  { openalex_id: "W2", title: "Open Science Infrastructure", hint: "2022", cited_by_count: 19 },
  { openalex_id: "W3", title: "Open Peer Review Models", hint: "2024", cited_by_count: 7 },
];

function renderSeedSearch(onPick: (id: string) => Promise<void>) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={{ mapperWorkspace }}>
        <SeedSearch onPick={onPick} />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.useFakeTimers();
  mapperGetMock.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("SeedSearch", () => {
  it("supports keyboard navigation, updates aria-activedescendant and aria-selected, and nests no buttons inside options", async () => {
    mapperGetMock.mockResolvedValue(SAMPLE_WORKS);
    const onPick = vi.fn().mockResolvedValue(undefined);
    renderSeedSearch(onPick);

    const input = screen.getByRole("combobox", { name: mapperWorkspace.seeds.searchLabel });
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(input).toHaveAttribute("aria-autocomplete", "list");

    fireEvent.change(input, { target: { value: "open" } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(260);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    const listbox = screen.getByRole("listbox", { name: mapperWorkspace.seeds.searchLabel });
    expect(input).toHaveAttribute("aria-expanded", "true");
    expect(input).toHaveAttribute("aria-controls", listbox.id);

    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(3);
    for (const option of options) {
      expect(option.parentElement).toBe(listbox);
      expect(option.querySelector("button, a")).toBeNull();
    }

    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);

    fireEvent.keyDown(input, { key: "End" });
    expect(options[2]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[2].id);

    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(options[1]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[1].id);

    fireEvent.keyDown(input, { key: "Home" });
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);

    await act(async () => {
      fireEvent.keyDown(input, { key: "Enter" });
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(onPick).toHaveBeenCalledWith("W1");
    expect(input).toHaveValue("");
    expect(input).toHaveAttribute("aria-expanded", "false");
  });

  it("closes on Escape and announces loading and empty states via role=status outside role=listbox", async () => {
    let resolveQuery!: (rows: typeof SAMPLE_WORKS) => void;
    mapperGetMock.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveQuery = resolve;
        }),
    );
    renderSeedSearch(vi.fn().mockResolvedValue(undefined));

    const input = screen.getByRole("combobox", { name: mapperWorkspace.seeds.searchLabel });
    input.focus();
    fireEvent.change(input, { target: { value: "zzzz" } });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(260);
    });

    expect(screen.getByRole("status")).toHaveTextContent(mapperWorkspace.seeds.searching);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    await act(async () => {
      resolveQuery([]);
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(screen.getByRole("status")).toHaveTextContent(mapperWorkspace.seeds.noResults);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    fireEvent.keyDown(input, { key: "Escape" });
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("status")).toHaveTextContent("");
    expect(document.activeElement).toBe(input);
  });
});
