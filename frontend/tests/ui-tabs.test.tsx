import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import * as React from "react";
import { afterEach, describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";

import { PageTabs } from "@/components/page-tabs";
import { Tab, TabList, TabPanel, Tabs } from "@/components/ui/tabs";

afterEach(cleanup);

function ControlledTabs({
  initial = "first",
  dir,
  disableMiddle = false,
}: {
  initial?: "first" | "second" | "third";
  dir?: "ltr" | "rtl";
  disableMiddle?: boolean;
}) {
  const [value, setValue] = React.useState<"first" | "second" | "third">(initial);
  return (
    <div dir={dir}>
      <Tabs value={value} onValueChange={setValue}>
        <TabList aria-label="Sample tabs">
          <Tab value="first">First</Tab>
          <Tab value="second" disabled={disableMiddle}>
            Second
          </Tab>
          <Tab value="third">Third</Tab>
        </TabList>
        <TabPanel value="first">First panel</TabPanel>
        <TabPanel value="second">Second panel</TabPanel>
        <TabPanel value="third">Third panel</TabPanel>
      </Tabs>
    </div>
  );
}

describe("Tabs primitive", () => {
  it("manages roving tabIndex and links tab ids, aria-controls, and aria-labelledby", () => {
    render(<ControlledTabs />);

    const tabs = screen.getAllByRole("tab");
    expect(tabs).toHaveLength(3);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(tabs[0]).toHaveAttribute("tabindex", "0");
    expect(tabs[1]).toHaveAttribute("aria-selected", "false");
    expect(tabs[1]).toHaveAttribute("tabindex", "-1");
    expect(tabs[2]).toHaveAttribute("aria-selected", "false");
    expect(tabs[2]).toHaveAttribute("tabindex", "-1");

    const ids = tabs.map((tab) => tab.id);
    expect(new Set(ids).size).toBe(3);
    for (const tab of tabs) {
      expect(tab.id).not.toBe("");
      expect(tab.getAttribute("aria-controls")).toBeTruthy();
    }

    const panel = screen.getByRole("tabpanel");
    expect(panel).toHaveTextContent("First panel");
    expect(panel.id).toBe(tabs[0].getAttribute("aria-controls"));
    expect(panel.getAttribute("aria-labelledby")).toBe(tabs[0].id);
  });

  it("moves focus and activates tabs on ArrowRight, ArrowLeft, Home, and End with wrapping", () => {
    render(<ControlledTabs />);

    const [first, second, third] = screen.getAllByRole("tab");
    first.focus();

    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(document.activeElement).toBe(second);
    expect(second).toHaveAttribute("aria-selected", "true");
    expect(second).toHaveAttribute("tabindex", "0");
    expect(first).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Second panel");
    expect(screen.getByRole("tabpanel").id).toBe(second.getAttribute("aria-controls"));
    expect(screen.getByRole("tabpanel").getAttribute("aria-labelledby")).toBe(second.id);

    fireEvent.keyDown(second, { key: "End" });
    expect(document.activeElement).toBe(third);
    expect(third).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Third panel");

    // Wrap from last to first on ArrowRight
    fireEvent.keyDown(third, { key: "ArrowRight" });
    expect(document.activeElement).toBe(first);
    expect(first).toHaveAttribute("aria-selected", "true");

    // Wrap from first to last on ArrowLeft
    fireEvent.keyDown(first, { key: "ArrowLeft" });
    expect(document.activeElement).toBe(third);
    expect(third).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(third, { key: "Home" });
    expect(document.activeElement).toBe(first);
    expect(first).toHaveAttribute("aria-selected", "true");
  });

  it("reverses ArrowLeft and ArrowRight in RTL containers", () => {
    render(<ControlledTabs dir="rtl" />);

    const [first, second, third] = screen.getAllByRole("tab");
    first.focus();

    // In RTL, ArrowLeft advances to the next tab
    fireEvent.keyDown(first, { key: "ArrowLeft" });
    expect(document.activeElement).toBe(second);
    expect(second).toHaveAttribute("aria-selected", "true");

    // In RTL, ArrowRight moves back to the previous tab
    fireEvent.keyDown(second, { key: "ArrowRight" });
    expect(document.activeElement).toBe(first);
    expect(first).toHaveAttribute("aria-selected", "true");

    // Wrapping backward in RTL via ArrowRight goes to last
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(document.activeElement).toBe(third);
    expect(third).toHaveAttribute("aria-selected", "true");
  });

  it("skips disabled tabs during keyboard navigation", () => {
    render(<ControlledTabs disableMiddle />);

    const [first, , third] = screen.getAllByRole("tab");
    first.focus();

    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(document.activeElement).toBe(third);
    expect(third).toHaveAttribute("aria-selected", "true");
  });

  it("generates distinct non-colliding ids for nested Tabs instances", () => {
    function Nested() {
      const [outer, setOuter] = React.useState("a");
      const [inner, setInner] = React.useState("a");
      return (
        <Tabs value={outer} onValueChange={setOuter}>
          <TabList aria-label="Outer">
            <Tab value="a">Outer A</Tab>
            <Tab value="b">Outer B</Tab>
          </TabList>
          <TabPanel value="a">
            <Tabs value={inner} onValueChange={setInner}>
              <TabList aria-label="Inner">
                <Tab value="a">Inner A</Tab>
                <Tab value="b">Inner B</Tab>
              </TabList>
              <TabPanel value="a">Inner content</TabPanel>
            </Tabs>
          </TabPanel>
        </Tabs>
      );
    }

    render(<Nested />);
    const outerTab = screen.getByRole("tab", { name: "Outer A" });
    const innerTab = screen.getByRole("tab", { name: "Inner A" });
    expect(outerTab.id).not.toBe(innerTab.id);
    expect(outerTab.getAttribute("aria-controls")).not.toBe(innerTab.getAttribute("aria-controls"));
  });
});

describe("PageTabs", () => {
  it("shares ARIA linkage with sibling TabPanel when rendered inside Tabs", () => {
    function Harness() {
      const [tab, setTab] = React.useState<"current" | "archive">("current");
      return (
        <Tabs value={tab} onValueChange={setTab}>
          <PageTabs
            ariaLabel="Deals"
            value={tab}
            onChange={setTab}
            items={[
              { value: "current", label: "Current" },
              { value: "archive", label: "Archive" },
            ]}
          />
          <TabPanel value={tab}>
            <p>{tab === "current" ? "Current deals" : "Archived deals"}</p>
          </TabPanel>
        </Tabs>
      );
    }

    render(<Harness />);
    const currentTab = screen.getByRole("tab", { name: "Current" });
    const archiveTab = screen.getByRole("tab", { name: "Archive" });

    expect(currentTab).toHaveAttribute("tabindex", "0");
    expect(archiveTab).toHaveAttribute("tabindex", "-1");

    const panel = screen.getByRole("tabpanel");
    expect(panel.id).toBe(currentTab.getAttribute("aria-controls"));
    expect(panel.getAttribute("aria-labelledby")).toBe(currentTab.id);

    currentTab.focus();
    fireEvent.keyDown(currentTab, { key: "ArrowRight" });

    expect(document.activeElement).toBe(archiveTab);
    expect(archiveTab).toHaveAttribute("aria-selected", "true");
    expect(archiveTab).toHaveAttribute("tabindex", "0");
    expect(currentTab).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Archived deals");
    expect(screen.getByRole("tabpanel").getAttribute("aria-labelledby")).toBe(archiveTab.id);
  });

  it("supports keyboard navigation when rendered standalone", () => {
    function Standalone() {
      const [tab, setTab] = React.useState<"one" | "two">("one");
      return (
        <PageTabs
          ariaLabel="Standalone tabs"
          value={tab}
          onChange={setTab}
          items={[
            { value: "one", label: "One" },
            { value: "two", label: "Two" },
          ]}
        />
      );
    }

    render(<Standalone />);
    const one = screen.getByRole("tab", { name: "One" });
    const two = screen.getByRole("tab", { name: "Two" });
    one.focus();
    fireEvent.keyDown(one, { key: "ArrowRight" });
    expect(document.activeElement).toBe(two);
    expect(two).toHaveAttribute("aria-selected", "true");
  });
});
