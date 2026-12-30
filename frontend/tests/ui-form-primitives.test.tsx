import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { FacetSearchInput } from "@/components/ui/facet-search-input";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { StatusMessage } from "@/components/ui/status-message";
import { Textarea } from "@/components/ui/textarea";

afterEach(cleanup);

describe("Textarea", () => {
  it("renders a textarea and forwards refs and props", () => {
    const ref = React.createRef<HTMLTextAreaElement>();
    render(<Textarea ref={ref} aria-label="Notes" placeholder="Enter notes" rows={4} />);
    const el = screen.getByLabelText("Notes");
    expect(el.tagName).toBe("TEXTAREA");
    expect(el).toHaveAttribute("placeholder", "Enter notes");
    expect(ref.current).toBe(el);
  });
});

describe("FormField", () => {
  it("generates a unique id and associates a visible label with the control", () => {
    render(
      <>
        <FormField label="First field">{(props) => <Input {...props} />}</FormField>
        <FormField label="Second field">{(props) => <Textarea {...props} />}</FormField>
      </>,
    );
    const first = screen.getByLabelText("First field");
    const second = screen.getByLabelText("Second field");
    expect(first.id).toBeTruthy();
    expect(second.id).toBeTruthy();
    expect(first.id).not.toBe(second.id);
    expect(first).not.toHaveAttribute("aria-describedby");
    expect(first).not.toHaveAttribute("aria-invalid");
  });

  it("supports srOnlyLabel while preserving programmatic label association", () => {
    const { container } = render(
      <FormField label="Markdown content" srOnlyLabel>
        {(props) => <Textarea {...props} />}
      </FormField>,
    );
    const control = screen.getByLabelText("Markdown content");
    const label = container.querySelector(`label[for="${control.id}"]`);
    expect(label).toHaveClass("sr-only");
  });

  it("links hint and error text via aria-describedby and sets aria-invalid", () => {
    render(
      <FormField label="Title" hint="Short summary" error="Title is required" required>
        {(props) => <Input {...props} required />}
      </FormField>,
    );
    const control = screen.getByLabelText("Title");
    expect(control).toHaveAttribute("aria-invalid", "true");
    const describedBy = control.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    const ids = (describedBy ?? "").split(" ");
    expect(ids).toHaveLength(2);
    expect(document.getElementById(ids[0])).toHaveTextContent("Short summary");
    expect(document.getElementById(ids[1])).toHaveTextContent("Title is required");
    expect(screen.getByRole("alert")).toHaveTextContent("Title is required");
  });
});

describe("FacetSearchInput", () => {
  it("renders a search input with an associated sr-only label and emits string updates", () => {
    const onChange = vi.fn();
    const { container } = render(
      <FacetSearchInput
        label="Filter publisher"
        placeholder="Filter publisher…"
        value=""
        onChange={onChange}
      />,
    );
    const input = screen.getByLabelText("Filter publisher");
    expect(input).toHaveAttribute("type", "search");
    expect(input).toHaveAttribute("placeholder", "Filter publisher…");
    const label = container.querySelector(`label[for="${input.id}"]`);
    expect(label).toHaveClass("sr-only");

    fireEvent.change(input, { target: { value: "elsevier" } });
    expect(onChange).toHaveBeenCalledWith("elsevier");
  });
});

describe("StatusMessage", () => {
  it("keeps role=status container mounted when empty and announces updates in place", () => {
    const { rerender } = render(<StatusMessage variant="status">{null}</StatusMessage>);
    const region = screen.getByRole("status");
    expect(region).toHaveAttribute("aria-live", "polite");
    expect(region).toHaveClass("sr-only");
    expect(region).toBeEmptyDOMElement();

    rerender(<StatusMessage variant="status">Report sent.</StatusMessage>);
    expect(screen.getByRole("status")).toBe(region);
    expect(region).not.toHaveClass("sr-only");
    expect(region).toHaveTextContent("Report sent.");
  });

  it("renders role=alert for error variant and updates in place", () => {
    const { rerender } = render(<StatusMessage variant="error">{null}</StatusMessage>);
    const region = screen.getByRole("alert");
    expect(region).toHaveClass("sr-only");

    rerender(<StatusMessage variant="error">Save failed.</StatusMessage>);
    expect(screen.getByRole("alert")).toBe(region);
    expect(region).not.toHaveClass("sr-only");
    expect(region).toHaveTextContent("Save failed.");
  });
});
