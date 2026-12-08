import { describe, expect, it } from "vitest";

import { settingValue } from "../render-recipes.js";

function flatten(node) {
  if (node == null || typeof node === "boolean") return "";
  if (Array.isArray(node)) return node.map(flatten).join("");
  if (typeof node === "object" && node.strings && "values" in node) {
    let out = "";
    node.strings.forEach((s, i) => {
      out += s;
      if (i < node.values.length) out += flatten(node.values[i]);
    });
    return out;
  }
  return String(node);
}

const host = {
  hass: {
    states: {
      "media_player.tv": { attributes: { friendly_name: "Living room TV" } },
    },
  },
};

describe("settingValue", () => {
  it("names each entity of a mapping input", () => {
    const out = flatten(
      settingValue(host, {
        "media_player.tv": "AA:BB:CC:DD:EE:FF",
        "media_player.gone": "11:22:33:44:55:66",
      }),
    );
    expect(out).toContain("Living room TV");
    expect(out).toContain("AA:BB:CC:DD:EE:FF");
    expect(out).toContain("media_player.gone");
    expect(out).not.toContain("[object Object]");
  });

  it("joins a list and prints a plain value as is", () => {
    expect(settingValue(host, ["a", "b"])).toBe("a, b");
    expect(settingValue(host, 22)).toBe("22");
  });
});
