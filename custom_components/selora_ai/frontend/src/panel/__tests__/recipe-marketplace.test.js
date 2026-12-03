import { describe, expect, it, vi } from "vitest";

import {
  renderMarketplacePanel,
  waitsOnMarketplace,
} from "../recipe-marketplace.js";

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
  if (typeof node === "function") return "";
  return String(node);
}

function handlers(node, out = []) {
  if (Array.isArray(node)) node.forEach((n) => handlers(n, out));
  else if (typeof node === "function") out.push(node);
  else if (node && typeof node === "object" && "values" in node) {
    handlers(node.values, out);
  }
  return out;
}

function row(state, status = "needs_input") {
  return {
    kind: "integration",
    status,
    title: "Team Tracker",
    payload: {
      domain: "teamtracker",
      marketplace: {
        repository: "vasqued2/ha-teamtracker",
        version: "v0.15.2",
        state,
      },
    },
  };
}

function host(callWS = vi.fn(async () => ({ state: "needs_restart" }))) {
  return {
    hass: { callWS },
    _recipeWizardSlug: "packers-fan",
    _t: (_key, fallback) => fallback,
    _refreshRecipePreview: vi.fn(async () => {}),
    requestUpdate: vi.fn(),
  };
}

// The wizard's frame, reduced to what the row puts in it.
const shell = (_host, title, status, body, footer) => [
  title,
  `[${status}]`,
  body,
  footer,
];

describe("waitsOnMarketplace", () => {
  it("holds a row until Home Assistant has loaded the integration", () => {
    expect(waitsOnMarketplace(row("not_downloaded"))).toBe(true);
    expect(waitsOnMarketplace(row("needs_restart"))).toBe(true);
    expect(waitsOnMarketplace(row("available"))).toBe(false);
    expect(waitsOnMarketplace(row("needs_restart", "ok"))).toBe(false);
    expect(waitsOnMarketplace({ kind: "integration", payload: {} })).toBe(
      false,
    );
  });
});

describe("renderMarketplacePanel", () => {
  it("says what it installs before the download", () => {
    const text = flatten(
      renderMarketplacePanel(host(), row("not_downloaded"), shell),
    );
    expect(text).toContain("vasqued2/ha-teamtracker, v0.15.2");
    expect(text).toContain("runs inside Home Assistant");
    expect(text).toContain("Install from the Marketplace");
  });

  it("downloads for this recipe, then reads the row again", async () => {
    const h = host();
    const [press] = handlers(
      renderMarketplacePanel(h, row("not_downloaded"), shell),
    );
    await press();
    expect(h.hass.callWS).toHaveBeenCalledWith({
      type: "selora_ai/recipes/marketplace_download",
      slug: "packers-fan",
      domain: "teamtracker",
    });
    expect(h._refreshRecipePreview).toHaveBeenCalled();
  });

  it("shows why a download failed", async () => {
    const h = host(
      vi.fn(async () => {
        throw { message: "GitHub rate limit" };
      }),
    );
    const [press] = handlers(
      renderMarketplacePanel(h, row("not_downloaded"), shell),
    );
    await press();
    const text = flatten(
      renderMarketplacePanel(h, row("not_downloaded"), shell),
    );
    expect(text).toContain("GitHub rate limit");
    expect(text).toContain("[failed]");
  });

  it("tries again after a failure", async () => {
    let calls = 0;
    const h = host(
      vi.fn(async () => {
        calls += 1;
        if (calls === 1) throw { message: "GitHub rate limit" };
        return { state: "needs_restart" };
      }),
    );
    const [first] = handlers(
      renderMarketplacePanel(h, row("not_downloaded"), shell),
    );
    await first();
    const [second] = handlers(
      renderMarketplacePanel(h, row("not_downloaded"), shell),
    );
    await second();
    expect(h.hass.callWS).toHaveBeenCalledTimes(2);
    expect(h._refreshRecipePreview).toHaveBeenCalled();
  });

  it("sends someone who has not accepted the Marketplace's warning there", async () => {
    const h = host(
      vi.fn(async () => {
        throw {
          code: "marketplace_warning",
          message: "Open the Marketplace and read the warning first",
        };
      }),
    );
    const [press] = handlers(
      renderMarketplacePanel(h, row("not_downloaded"), shell),
    );
    await press();
    const panel = renderMarketplacePanel(h, row("not_downloaded"), shell);
    expect(flatten(panel)).toContain("read the warning first");
    expect(flatten(panel)).toContain("Open the Marketplace");

    const pushState = vi.fn();
    const dispatchEvent = vi.fn();
    vi.stubGlobal("history", { pushState });
    vi.stubGlobal("window", { dispatchEvent });
    try {
      const [open] = handlers(panel);
      open();
    } finally {
      vi.unstubAllGlobals();
    }
    expect(pushState).toHaveBeenCalledWith(null, "", "/marketplace");
    expect(dispatchEvent).toHaveBeenCalled();
  });

  it("offers the restart once downloaded", async () => {
    const h = host(vi.fn(async () => ({ status: "restarting" })));
    const panel = renderMarketplacePanel(h, row("needs_restart"), shell);
    expect(flatten(panel)).toContain("Restart Home Assistant");
    const [press] = handlers(panel);
    await press();
    expect(h.hass.callWS).toHaveBeenCalledWith({
      type: "selora_ai/recipes/restart",
    });
    // Home Assistant going down drops the connection: still restarting.
    expect(
      flatten(renderMarketplacePanel(h, row("needs_restart"), shell)),
    ).toContain("Restarting…");
  });

  it("reports a restart the configuration check refused", async () => {
    const h = host(
      vi.fn(async () => {
        throw { code: "restart_refused", message: "Invalid config" };
      }),
    );
    const [press] = handlers(
      renderMarketplacePanel(h, row("needs_restart"), shell),
    );
    await press();
    expect(
      flatten(renderMarketplacePanel(h, row("needs_restart"), shell)),
    ).toContain("Invalid config");
  });
});
