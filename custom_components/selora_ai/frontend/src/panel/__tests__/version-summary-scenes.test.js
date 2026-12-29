import { describe, it, expect } from "vitest";
import { phraseVersionChanges } from "../version-summary.js";

// A scene's change list is the automation's, with the devices it sets as its
// items: the same phrasing reads both.
const host = {
  hass: {
    language: "en",
    states: {
      "light.porch": {
        entity_id: "light.porch",
        attributes: { friendly_name: "Porch" },
      },
      "media_player.tv": {
        entity_id: "media_player.tv",
        attributes: { friendly_name: "TV" },
      },
    },
  },
};
const phrase = (changes) => phraseVersionChanges(host, changes);

describe("phraseVersionChanges on a scene", () => {
  it("names the value that moved on the device, not the whole member", () => {
    const s = phrase([
      {
        kind: "item_changed",
        section: "entities",
        entity: "light.porch",
        before: { entity_id: "light.porch", state: "on", brightness: 255 },
        after: { entity_id: "light.porch", state: "on", brightness: 128 },
        details: [
          {
            path: ["brightness"],
            before: 255,
            after: 128,
            entity: "light.porch",
          },
        ],
        detail_count: 1,
      },
    ]);
    expect(s).toBe("Porch brightness changed from 255 to 128.");
  });

  it("names an added device by its name and state", () => {
    const s = phrase([
      {
        kind: "item_added",
        section: "entities",
        entity: "media_player.tv",
        after: { entity_id: "media_player.tv", state: "on" },
      },
    ]);
    expect(s).toBe("Device added: “TV (on)”.");
  });

  it("says which device changed when too much moved to list", () => {
    const s = phrase([
      {
        kind: "item_changed",
        section: "entities",
        entity: "light.porch",
        details: [
          { path: ["brightness"], before: 1, after: 2 },
          { path: ["color_temp"], before: 1, after: 2 },
          { path: ["state"], before: "off", after: "on" },
        ],
        detail_count: 5,
      },
    ]);
    expect(s).toBe("Porch updated.");
  });

  it("reads a scene rename as a rename", () => {
    const s = phrase([
      { kind: "field_changed", field: "name", before: "A", after: "Evening" },
    ]);
    expect(s).toBe("Renamed to “Evening”.");
  });
});
