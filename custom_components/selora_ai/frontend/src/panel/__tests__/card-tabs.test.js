import { describe, it, expect, vi } from "vitest";
import { firstCardTab, renderCardTabs } from "../card-tabs.js";

// Flatten a lit template into its markup, and collect its click handlers in
// document order.
function flatten(value, handlers) {
  if (value == null || value === false) return "";
  if (Array.isArray(value))
    return value.map((v) => flatten(v, handlers)).join("");
  if (typeof value === "function") {
    handlers.push(value);
    return "";
  }
  if (value.strings) {
    return value.strings
      .map(
        (s, i) =>
          s +
          (i < value.values.length ? flatten(value.values[i], handlers) : ""),
      )
      .join("");
  }
  return String(value);
}

const TABS = [
  { id: "flow", label: "Flow", show: false },
  { id: "yaml", label: "YAML" },
  { id: "history", label: "History", count: 3 },
];

describe("renderCardTabs", () => {
  it("shows only the tabs that apply, separated, with the count", () => {
    const handlers = [];
    const markup = flatten(
      renderCardTabs({ tabs: TABS, active: "yaml", onSelect: () => {} }),
      handlers,
    );

    expect(markup).not.toContain("Flow");
    expect(markup.match(/card-tab-sep/g)).toHaveLength(1);
    expect(markup).toContain('<span class="card-tab-count">3</span>');
    expect(handlers).toHaveLength(2);
  });

  it("selects a tab, and closes the card when the open one is pressed", () => {
    const onSelect = vi.fn();
    const handlers = [];
    flatten(renderCardTabs({ tabs: TABS, active: "yaml", onSelect }), handlers);

    handlers[0]();
    handlers[1]();

    expect(onSelect.mock.calls).toEqual([[null], ["history"]]);
  });

  it("opens on the first tab shown", () => {
    expect(firstCardTab(TABS)).toBe("yaml");
    expect(firstCardTab([{ id: "x", show: false }])).toBeNull();
  });
});
