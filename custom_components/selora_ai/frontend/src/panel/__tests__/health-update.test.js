import { describe, expect, it, vi } from "vitest";

import { _installUpdate } from "../insights-actions.js";
import { updateInProgress } from "../render-insights.js";

describe("an update already running", () => {
  it("counts a percentage, even 0, as running", () => {
    expect(updateInProgress({ in_progress: 0 })).toBe(true);
    expect(updateInProgress({ in_progress: 42 })).toBe(true);
    expect(updateInProgress({ in_progress: true })).toBe(true);
  });

  it("counts false or nothing as idle", () => {
    expect(updateInProgress({ in_progress: false })).toBe(false);
    expect(updateInProgress({})).toBe(false);
    expect(updateInProgress(undefined)).toBe(false);
  });
});

function host(features, callService = vi.fn().mockResolvedValue({})) {
  return {
    hass: {
      states: {
        "update.router": {
          attributes: { friendly_name: "Router", supported_features: features },
        },
      },
      callService,
      callWS: vi.fn().mockResolvedValue({}),
    },
    _installingUpdates: new Set(),
    _loadInsights: vi.fn().mockResolvedValue(),
    _loadAudit: vi.fn().mockResolvedValue(),
    _showToast: vi.fn(),
    _t: (_key, fallback) => fallback,
  };
}

const FINDING = { update_entity: "update.router" };

describe("installing an update from its Health card", () => {
  it("backs up first when the entity can, then rescans", async () => {
    const h = host(1 | 8);
    await _installUpdate.call(h, FINDING);
    expect(h.hass.callService).toHaveBeenCalledWith("update", "install", {
      entity_id: "update.router",
      backup: true,
    });
    expect(h.hass.callWS).toHaveBeenCalledWith({
      type: "selora_ai/insights/rescan",
    });
    expect(h._showToast).toHaveBeenCalledWith(
      "Router is up to date",
      "success",
    );
    expect(h._installingUpdates.size).toBe(0);
  });

  it("asks for no backup an entity cannot take", async () => {
    const h = host(1);
    await _installUpdate.call(h, FINDING);
    expect(h.hass.callService.mock.calls[0][2]).toEqual({
      entity_id: "update.router",
    });
  });

  it("shows Updating while the install runs, once", async () => {
    let finish;
    const h = host(
      1,
      vi.fn(
        () =>
          new Promise((resolve) => {
            finish = resolve;
          }),
      ),
    );
    const running = _installUpdate.call(h, FINDING);
    expect(h._installingUpdates.has("update.router")).toBe(true);
    await _installUpdate.call(h, FINDING); // a second press does nothing
    expect(h.hass.callService).toHaveBeenCalledTimes(1);
    finish({});
    await running;
    expect(h._installingUpdates.has("update.router")).toBe(false);
  });

  it("says why when the install fails", async () => {
    const h = host(1, vi.fn().mockRejectedValue(new Error("no space")));
    await _installUpdate.call(h, FINDING);
    expect(h._showToast).toHaveBeenCalledWith(
      "Couldn't update Router: no space",
      "error",
    );
    expect(h._installingUpdates.size).toBe(0);
  });
});
