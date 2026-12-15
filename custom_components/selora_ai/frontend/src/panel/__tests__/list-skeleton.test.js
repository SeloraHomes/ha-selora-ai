import { describe, expect, it } from "vitest";

import { renderScenes } from "../render-scenes.js";

function ser(value) {
  if (value == null || typeof value === "boolean") return "";
  if (typeof value === "string" || typeof value === "number")
    return String(value);
  if (Array.isArray(value)) return value.map(ser).join("");
  if (value.strings) {
    let out = "";
    for (let i = 0; i < value.strings.length; i++) {
      out += value.strings[i];
      if (i < value.values.length) out += ser(value.values[i]);
    }
    return out;
  }
  return "";
}

function scenesPage(loaded) {
  return ser(
    renderScenes({
      _t: (_key, fallback) => fallback,
      _scenes: [],
      _scenesLoaded: loaded,
      _expandedScenes: {},
      _deletingScene: {},
      _loadingToChat: {},
      _savingScene: {},
      _testingScene: {},
      _yamlOpen: {},
      _sceneYamlOpen: {},
      _sceneFilter: "",
      _sceneStatusFilter: "all",
      _sceneSortBy: "name",
      _sceneSortDir: "asc",
      _searchRegistry: {},
      _ensureSearchRegistries: () => {},
      _sceneEditedEntities: () => ({}),
      _sceneIsDirty: () => false,
      _llmNeedsSetup: false,
      hass: { states: {}, entities: {}, devices: {}, areas: {} },
    }),
  );
}

describe("a list that has not answered yet", () => {
  it("shows placeholder rows, not the empty state", () => {
    const markup = scenesPage(false);
    expect(markup).toContain("auto-row is-skeleton");
    expect(markup).not.toContain("No scenes found");
  });

  it("shows the empty state once the list is read", () => {
    const markup = scenesPage(true);
    expect(markup).toContain("No scenes found");
    expect(markup).not.toContain("is-skeleton");
  });
});
