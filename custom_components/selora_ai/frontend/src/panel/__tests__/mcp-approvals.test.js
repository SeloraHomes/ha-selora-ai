import { describe, it, expect, vi, afterEach } from "vitest";

import { _checkTabParam } from "../session-actions.js";
import * as actions from "../mcp-approvals-actions.js";
import {
  renderMcpApprovalDialog,
  renderMcpApprovalSettings,
} from "../render-mcp-approvals.js";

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

// Every literal template chunk: text passed as a VALUE never appears here,
// since Lit escapes values, so what the app sent must only ever be one.
function literals(node) {
  if (Array.isArray(node)) return node.map(literals).join("");
  if (node && typeof node === "object" && node.strings && "values" in node) {
    return node.strings.join("") + literals(node.values);
  }
  return "";
}

const REQUEST = {
  id: "r1",
  agent: "Claude",
  agent_client: "Claude",
  agent_kind: "mcp_token",
  agent_name: "Kitchen key",
  category: "removal",
  action: "<img src=x onerror=alert(1)> Remove device (device id: d1)",
  minutes: 10,
};

function host(overrides = {}) {
  return {
    _t: (_key, fallback) => fallback,
    _mcpApprovals: {
      categories: ["code", "security", "removal", "restart"],
      enabled: ["removal"],
      minutes: 10,
      requests: [REQUEST],
    },
    _mcpApprovalsBusy: false,
    _decideMcpApproval: vi.fn(),
    _closeMcpApproval: vi.fn(),
    _setMcpApprovalKind: vi.fn(),
    ...overrides,
  };
}

describe("settings", () => {
  it("shows one switch per kind, on for the chosen ones", () => {
    const text = flatten(renderMcpApprovalSettings(host()));
    expect(text).toContain("Installing code");
    expect(text).toContain("Unlocking and opening");
    expect(text).toContain("Removing things");
    expect(text).toContain("Restarting Home Assistant");
    expect(text).toContain("for 10 minutes");
  });

  it("shows nothing to a non-admin", () => {
    expect(
      renderMcpApprovalSettings(
        host({
          _mcpApprovals: {
            categories: [],
            enabled: [],
            minutes: 10,
            requests: [],
          },
        }),
      ),
    ).toBe("");
  });
});

describe("dialog", () => {
  it("names the app and the kind, and keeps the app's words as a value", () => {
    const h = host({ _mcpApprovalDialog: { id: "r1", gone: false } });
    const tpl = renderMcpApprovalDialog(h);
    const text = flatten(tpl);
    expect(text).toContain("Claude wants to remove something");
    expect(text).toContain("for the next 10 minutes");
    expect(literals(tpl)).not.toContain("onerror");
  });

  it("reads as what it does and on what, the exact call folded away", () => {
    const h = host({
      _mcpApprovalDialog: { id: "r1", gone: false },
      _mcpApprovals: {
        categories: ["security"],
        enabled: ["security"],
        minutes: 10,
        requests: [
          {
            ...REQUEST,
            category: "security",
            action:
              "Execute command (entity id: lock.front_door; service: lock.unlock)",
            summary: {
              what: "Unlock",
              targets: [
                {
                  name: "Front Door",
                  id: "lock.front_door",
                  detail: "Entrance",
                },
                { name: "<b>Back</b> door" },
              ],
              more: 2,
            },
          },
        ],
      },
    });
    const tpl = renderMcpApprovalDialog(h);
    const text = flatten(tpl);
    expect(text).toContain("Unlock");
    expect(text).toContain("Front Door");
    expect(text).toContain("Entrance");
    expect(text).toContain("and 2 more");
    expect(text).toMatch(
      /<details[\s\S]*Technical details[\s\S]*service: lock\.unlock/,
    );
    expect(literals(tpl)).not.toContain("<b>Back</b>");
  });

  it("falls back to the exact call for a request without a summary", () => {
    const h = host({ _mcpApprovalDialog: { id: "r1", gone: false } });
    const text = flatten(renderMcpApprovalDialog(h));
    expect(text).toContain("Remove device (device id: d1)");
    expect(text).not.toContain("Technical details");
    // The quote keeps whitespace: nothing may sit around the app's words.
    expect(text).toMatch(/file-access-reason">[^\s]/);
    expect(text).toMatch(/[^\s]<\/blockquote>/);
  });

  it("says when the request is gone", () => {
    const h = host({ _mcpApprovalDialog: { id: "other", gone: false } });
    expect(flatten(renderMcpApprovalDialog(h))).toContain(
      "already answered or has expired",
    );
  });
});

describe("actions", () => {
  it("sends only the chosen kinds, in order", async () => {
    const callWS = vi.fn().mockResolvedValue({ enabled: ["code", "removal"] });
    const h = {
      ...host(),
      hass: { callWS },
      _loadMcpApprovals: vi.fn(),
    };
    await actions._setMcpApprovalKind.call(h, "code", true);
    expect(callWS).toHaveBeenCalledWith({
      type: "selora_ai/mcp_approvals/set",
      categories: ["code", "removal"],
    });
  });

  it("explains a refusal from an access token", async () => {
    const callWS = vi
      .fn()
      .mockRejectedValue({ code: "login_session_required", message: "x" });
    const toast = vi.fn();
    const h = {
      ...host(),
      hass: { callWS },
      _loadMcpApprovals: vi.fn(),
      _showToast: toast,
    };
    await actions._decideMcpApproval.call(h, "r1", true);
    expect(toast.mock.calls[0][0]).toContain("not with an access token");
  });
});

describe("the notification deep link", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stub(url) {
    const replaceState = vi.fn();
    vi.stubGlobal("window", {
      location: new URL(url),
      history: { replaceState },
    });
    return replaceState;
  }

  it("opens the dialog for the request and drops the param", () => {
    const replaceState = stub("http://ha/selora-ai?mcp_approval=r1");
    const h = {
      hass: {},
      _activeTab: "chat",
      _tabRestored: true,
      _openMcpApproval: vi.fn(),
    };
    _checkTabParam.call(h);
    expect(h._openMcpApproval).toHaveBeenCalledWith("r1");
    expect(String(replaceState.mock.calls.at(-1)[2])).not.toContain(
      "mcp_approval",
    );
  });

  it("waits for hass on a cold load", () => {
    stub("http://ha/selora-ai?mcp_approval=r1");
    const h = {
      hass: null,
      _activeTab: "chat",
      _tabRestored: true,
      _openMcpApproval: vi.fn(),
    };
    _checkTabParam.call(h);
    expect(h._openMcpApproval).not.toHaveBeenCalled();
    expect(h._pendingMcpApproval).toBe("r1");
  });
});
