import { describe, it, expect, vi } from "vitest";
import {
  AUTOMATION_HISTORY,
  SCENE_HISTORY,
  loadVersions,
  refreshOpenSceneHistories,
} from "../version-kinds.js";

function makeHost(result) {
  return {
    hass: { callWS: vi.fn(async () => result) },
    _t: (_key, fallback) => fallback,
    _showToast: vi.fn(),
    requestUpdate: vi.fn(),
    _versions: {},
    _loadingVersions: {},
    _sceneVersions: {},
    _loadingSceneVersions: {},
    _sceneActiveTab: {},
  };
}

describe("loadVersions", () => {
  it("keeps each kind's history in its own map, newest first", async () => {
    const host = makeHost([{ version_id: "v1" }, { version_id: "v2" }]);

    await loadVersions(host, SCENE_HISTORY, "1700");
    await loadVersions(host, AUTOMATION_HISTORY, "1700");

    expect(host.hass.callWS).toHaveBeenNthCalledWith(1, {
      type: "selora_ai/get_scene_versions",
      scene_id: "1700",
    });
    expect(host.hass.callWS).toHaveBeenNthCalledWith(2, {
      type: "selora_ai/get_automation_versions",
      automation_id: "1700",
    });
    expect(host._sceneVersions["1700"].map((v) => v.version_id)).toEqual([
      "v2",
      "v1",
    ]);
    expect(host._versions["1700"]).toHaveLength(2);
    expect(host._loadingSceneVersions["1700"]).toBe(false);
  });
});

describe("refreshOpenSceneHistories", () => {
  it("refetches every open history, even when its count is unchanged", async () => {
    const host = makeHost([]);
    host._sceneActiveTab = { a: "history", b: "history", c: "yaml" };
    host._sceneVersions = { a: [{}, {}], b: [{}] };
    host._scenes = [
      { scene_id: "a", version_count: 2 },
      { scene_id: "b", version_count: 2 },
      { scene_id: "c", version_count: 9 },
    ];

    refreshOpenSceneHistories(host);

    expect(host.hass.callWS.mock.calls.map(([msg]) => msg.scene_id)).toEqual([
      "a",
      "b",
    ]);
  });
});
