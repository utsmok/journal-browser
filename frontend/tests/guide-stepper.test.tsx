import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { GuideStepper } from "@/components/guide/guide-stepper";
import common from "@/messages/en/common.json";
import guide from "@/messages/en/guide.json";

afterEach(cleanup);

describe("GuideStepper", () => {
  it("exposes non-empty accessible names and completed state on all viewports", () => {
    const onSelectStep = vi.fn();
    render(
      <NextIntlClientProvider locale="en" messages={{ common, guide }}>
        <GuideStepper
          current={3}
          maxReached={3}
          canAdvanceFrom1={true}
          onSelectStep={onSelectStep}
        />
      </NextIntlClientProvider>,
    );

    const step1 = screen.getByRole("button", { name: "Paper (completed)" });
    const step2 = screen.getByRole("button", { name: "Funder (completed)" });
    const step3 = screen.getByRole("button", { name: /Budget/ });
    const step4 = screen.getByRole("button", { name: /Options/ });

    expect(step1).toBeEnabled();
    expect(step2).toBeEnabled();
    expect(step3).toHaveAttribute("aria-current", "step");
    expect(step4).toBeDisabled();

    // Label uses sr-only on mobile and becomes visible at sm+ instead of display:none
    const labelSpan = step1.querySelector("span.sr-only");
    expect(labelSpan).not.toBeNull();
    expect(labelSpan).toHaveClass("sm:not-sr-only", "sm:truncate");
    expect(labelSpan).not.toHaveClass("hidden");

    fireEvent.click(step1);
    expect(onSelectStep).toHaveBeenCalledWith(1);
  });
});
