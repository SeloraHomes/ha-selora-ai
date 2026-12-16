import { describe, expect, it } from "vitest";

import { canIgnore } from "../render-insights.js";

describe("Ignore on a Health card", () => {
  it("is offered for the devices or repair a card is about", () => {
    expect(canIgnore({ check_id: "offline_devices", device_id: "d1" })).toBe(
      true,
    );
    expect(canIgnore({ check_id: "unavailable", entities: ["sensor.a"] })).toBe(
      true,
    );
    expect(canIgnore({ check_id: "repairs", repair: { issue_id: "x" } })).toBe(
      true,
    );
  });

  it("is not offered when the devices are an integration error's evidence", () => {
    expect(
      canIgnore({
        check_id: "integration_errors",
        entities: ["light.kitchen", "light.porch"],
      }),
    ).toBe(false);
  });

  it("is not offered with nothing to exclude", () => {
    expect(canIgnore({ check_id: "backups", entities: [] })).toBe(false);
  });
});
