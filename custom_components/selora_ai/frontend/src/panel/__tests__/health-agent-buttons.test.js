import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import {
  agentChatUrl,
  agentPrompt,
  renderAgentButtons,
  renderAskAgentModal,
} from "../health-agent-buttons.js";

function ser(value) {
  if (value == null || typeof value === "boolean") return "";
  if (typeof value === "string" || typeof value === "number")
    return String(value);
  if (typeof value === "function") return "[fn]";
  if (Array.isArray(value)) return value.map(ser).join("");
  if (value.strings) {
    let out = "";
    for (let i = 0; i < value.strings.length; i++) {
      out += value.strings[i];
      if (i < value.values.length) out += ser(value.values[i]);
    }
    return out;
  }
  return "[obj]";
}

function handlers(node, out = []) {
  if (Array.isArray(node)) node.forEach((n) => handlers(n, out));
  else if (typeof node === "function") out.push(node);
  else if (node && typeof node === "object" && "values" in node) {
    handlers(node.values, out);
  }
  return out;
}

const host = (agents) => ({
  _mcpAgents: agents.map((name) => ({ name, last_seen: "" })),
  _askAgent: null,
  _t: (_key, fallback) => fallback,
});

const OFFLINE = {
  category: "issue",
  title: "R1S is offline",
  detail: "R1S (Garage) is unavailable — check its power.",
  device_id: "dev123",
  entities: ["sensor.r1s_charging_rate", "sensor.r1s_charging_speed"],
};

describe("asking a connected AI app about a Health finding", () => {
  it("gives the app the ids to look up, not just the title", () => {
    const prompt = agentPrompt(OFFLINE);
    expect(prompt).toContain('"R1S is offline"');
    expect(prompt).toContain("Device id: dev123.");
    expect(prompt).toContain(
      "sensor.r1s_charging_rate, sensor.r1s_charging_speed",
    );
    expect(prompt).toContain("Ask me before changing anything.");
  });

  it("names only tools the MCP server has", () => {
    // A renamed tool would send the app hunting for one that is gone.
    const names = readFileSync(
      new URL("../../../../mcp_server/names.py", import.meta.url),
      "utf8",
    );
    const tools = agentPrompt(OFFLINE).match(/selora_[a-z_]+/g);
    expect(tools.length).toBeGreaterThan(0);
    for (const tool of tools) expect(names).toContain(`"${tool}"`);
  });

  it("opens Claude and ChatGPT with the prompt filled in", () => {
    const prompt = agentPrompt(OFFLINE);
    const claude = new URL(agentChatUrl("Claude", prompt));
    expect(claude.origin).toBe("https://claude.ai");
    expect(claude.searchParams.get("q")).toBe(prompt);
    const chatgpt = new URL(agentChatUrl("ChatGPT", prompt));
    expect(chatgpt.searchParams.get("q")).toBe(prompt);
    const grok = new URL(agentChatUrl("Grok", prompt));
    expect(grok.origin).toBe("https://grok.com");
    expect(grok.searchParams.get("q")).toBe(prompt);
  });

  it("opens the desktop apps through their own links", () => {
    expect(agentChatUrl("Codex", "a b")).toBe("codex://new?prompt=a%20b");
    expect(agentChatUrl("Claude Code", "a b")).toBe(
      "claude-cli://open?q=a%20b",
    );
  });

  it("leaves an app without a link to the clipboard", () => {
    expect(agentChatUrl("Cursor", "x")).toBeNull();
  });
});

describe("the ask-your-AI modal", () => {
  it("offers the two most recent apps, each with its mark", () => {
    const h = host(["Claude", "Codex", "Cursor"]);
    const out = ser(renderAgentButtons(h, OFFLINE));
    expect(out).toContain("Ask Claude");
    expect(out).toContain("Ask Codex");
    expect(out).not.toContain("Cursor");
    expect(out).toContain('fill="currentColor"'); // Claude's mark
    expect(out).toContain("0 0 320 320"); // OpenAI's mark, for Codex
    expect(out).not.toContain("agent-logo-monogram");
  });

  it("draws them as quick-action pills, the logo in the badge", () => {
    const out = ser(renderAgentButtons(host(["Codex"]), OFFLINE));
    expect(out).toContain("action-btn action-btn--quiet");
    expect(out).toMatch(/action-btn-mark[^]*0 0 320 320/);
  });

  it("draws Grok's glyph in the card's colour, so it inverts with the theme", () => {
    const out = ser(renderAgentButtons(host(["Grok"]), OFFLINE));
    expect(out).toContain("fill:var(--agent-logo-cutout");
  });

  it("gives an app without a mark its initial", () => {
    const out = ser(renderAgentButtons(host(["HomeBot"]), OFFLINE));
    expect(out).toContain("agent-logo-monogram");
    expect(out).toContain(">H</span");
  });

  it("opens with the steps instead of a toast", async () => {
    const h = host(["Cursor"]);
    await handlers(renderAgentButtons(h, OFFLINE))[0]();
    expect(h._askAgent.name).toBe("Cursor");
    expect(h._askAgent.prompt).toBe(agentPrompt(OFFLINE));
    const out = ser(renderAskAgentModal(h));
    expect(out).toContain("Paste it into a new Cursor conversation");
    expect(out).toContain("R1S is offline");
    expect(out).not.toContain("://");
  });

  it("opens Codex in place and keeps the copy for when it isn't installed", async () => {
    const h = host(["Codex"]);
    await handlers(renderAgentButtons(h, OFFLINE))[0]();
    const out = ser(renderAskAgentModal(h));
    expect(out).toContain("codex://new?prompt=");
    expect(out).toContain("target=_self");
    expect(out).toContain("If Codex doesn't open");
    expect(out).toContain("Copy prompt");
    expect(out).not.toContain("connectors");
  });

  it("says so when the browser would not copy", async () => {
    // No clipboard in the test runtime: the copy fails, as on plain http.
    const h = host(["Cursor"]);
    await handlers(renderAgentButtons(h, OFFLINE))[0]();
    expect(h._askAgent.copied).toBe(false);
    expect(ser(renderAskAgentModal(h))).toContain("Copy the prompt below.");
  });

  it("opens Claude with the prompt from the modal", async () => {
    const h = host(["Claude"]);
    await handlers(renderAgentButtons(h, OFFLINE))[0]();
    const out = ser(renderAskAgentModal(h));
    expect(out).toContain("https://claude.ai/new?q=");
    expect(out).toContain("Open Claude");
    expect(out).toContain("turned on in the chat's connectors");
  });

  it("closes from its corner and on Escape", async () => {
    const realWindow = globalThis.window;
    globalThis.window = new EventTarget();
    try {
      const h = host(["Codex"]);
      await handlers(renderAgentButtons(h, OFFLINE))[0]();
      expect(ser(renderAskAgentModal(h))).toContain("ask-agent-close");

      window.dispatchEvent(
        Object.assign(new Event("keydown"), { key: "Escape" }),
      );
      expect(h._askAgent).toBeNull();
      expect(h._askAgentKeydown).toBeNull(); // the listener goes with it
    } finally {
      globalThis.window = realWindow;
    }
  });

  it("renders nothing while closed", () => {
    expect(renderAskAgentModal(host(["Claude"]))).toBe("");
  });
});
