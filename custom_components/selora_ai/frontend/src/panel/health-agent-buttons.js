import { html } from "lit";
import { renderActionButton } from "../shared/action-button.js";
import { renderAgentLogo } from "../shared/agent-logos.js";
import { writeClipboard } from "../shared/clipboard.js";
import { interpolate } from "../shared/i18n.js";
import { technicalLines } from "./health-technical.js";

// "Ask Claude" / "Ask Codex" on a Health finding, beside "Ask Selora AI": one
// button per AI app the household connected over MCP lately
// (`selora_ai/insights/list` → `agents`, newest first). The button copies the
// prompt and opens a modal saying what to do with it — a toast in a corner
// left people with a prompt on the clipboard and no idea where it goes.

// The prompt for an AI app connected over MCP. Unlike Selora's own chat, that
// app starts with no context: it needs the ids to look things up and the
// tools that answer a health question, or it guesses from the title. Ids, not
// names — a name is ambiguous in a big home.
export function agentPrompt(rec) {
  const lines = [
    `My Selora home health check flagged this ${rec.category || "issue"}: "${rec.title}".`,
  ];
  if (rec.detail) lines.push(rec.detail);
  if (rec.device_id) lines.push(`Device id: ${rec.device_id}.`);
  lines.push(...technicalLines(rec));
  if (rec.entities && rec.entities.length) {
    lines.push(`Affected entities: ${rec.entities.join(", ")}.`);
  }
  lines.push(
    "Please troubleshoot it with the Selora MCP tools: selora_get_device " +
      "for the device and its integration, selora_get_entity_history for " +
      "when the problem started, selora_get_logs and selora_list_repairs for " +
      "errors around that time, and selora_get_diagnostics if the " +
      "integration offers them. Tell me the likely cause and how to fix it. " +
      "Ask me before changing anything.",
  );
  return lines.join("\n");
}

// Apps that open with the prompt filled in, not sent. The web chats need
// Selora turned on among the chat's connectors; the desktop apps read their
// MCP servers from their own config, so there is nothing to turn on — but
// their link does nothing where the app isn't installed, so the modal keeps
// the copy. Anything else (Cursor, VS Code…) is pasted into wherever it runs.
//   Codex:       codex://new?prompt=  (developers.openai.com/codex/app/commands)
//   Claude Code: claude-cli://open?q= (code.claude.com/docs/en/deep-links)
const _AGENT_LINKS = {
  Claude: { base: "https://claude.ai/new?q=", web: true },
  ChatGPT: { base: "https://chatgpt.com/?q=", web: true },
  // Undocumented, like ChatGPT's; Grok may send the prompt as it opens.
  Grok: { base: "https://grok.com/?q=", web: true },
  Codex: { base: "codex://new?prompt=", web: false },
  "Claude Code": { base: "claude-cli://open?q=", web: false },
};

function _agentLink(name, prompt) {
  if (!Object.prototype.hasOwnProperty.call(_AGENT_LINKS, name)) return null;
  const { base, web } = _AGENT_LINKS[name];
  return { url: base + encodeURIComponent(prompt), web };
}

export function agentChatUrl(name, prompt) {
  return _agentLink(name, prompt)?.url ?? null;
}

// At most two: the row already holds Ask Selora AI, Ignore and sometimes
// Open in Settings and Delete.
const _MAX_AGENT_BUTTONS = 2;

// Every way out goes through here, so the Escape listener never outlives the
// modal.
function _closeAskAgent(host) {
  host._askAgent = null;
  if (host._askAgentKeydown) {
    window.removeEventListener("keydown", host._askAgentKeydown);
    host._askAgentKeydown = null;
  }
}

async function _openAskAgent(host, name, rec) {
  const prompt = agentPrompt(rec);
  host._askAgent = { name, title: rec.title, prompt, copied: null };
  if (!host._askAgentKeydown && typeof window !== "undefined") {
    host._askAgentKeydown = (e) => {
      if (e.key === "Escape") _closeAskAgent(host);
    };
    window.addEventListener("keydown", host._askAgentKeydown);
  }
  const copied = await writeClipboard(prompt);
  if (host._askAgent?.prompt === prompt) {
    host._askAgent = { ...host._askAgent, copied };
  }
}

async function _copyAgain(host) {
  const target = host._askAgent;
  if (!target) return;
  const copied = await writeClipboard(target.prompt);
  if (host._askAgent === target) host._askAgent = { ...target, copied };
}

export function renderAgentButtons(host, rec) {
  const agents = (host._mcpAgents || []).slice(0, _MAX_AGENT_BUTTONS);
  // A quick-action pill whose badge is the app's logo: the badge says where
  // the press goes, as the arrow on Ask Selora AI says Selora.
  return agents.map(({ name }) =>
    renderActionButton({
      label: interpolate(host._t("insights_ask_agent", "Ask {agent}"), {
        agent: name,
      }),
      markContent: renderAgentLogo(name, 18),
      onClick: () => _openAskAgent(host, name, rec),
    }),
  );
}

function _steps(host, target, link) {
  const agent = { agent: target.name };
  const first = link
    ? host._t(
        "insights_agent_step_open",
        "Open {agent} below. The prompt is already filled in.",
      )
    : target.copied === false
      ? host._t(
          "insights_agent_step_copy",
          "Copy the prompt below. Your browser blocked copying it for you.",
        )
      : host._t(
          "insights_agent_step_copied",
          "The prompt is copied to your clipboard.",
        );
  const second = !link
    ? host._t(
        "insights_agent_step_paste",
        "Paste it into a new {agent} conversation, where Selora is connected.",
      )
    : link.web
      ? host._t(
          "insights_agent_step_connector",
          "Check that Selora is turned on in the chat's connectors, so {agent} can see your home.",
        )
      : host._t(
          "insights_agent_step_app_fallback",
          "If {agent} doesn't open, copy the prompt and paste it into a new conversation.",
        );
  const third = host._t(
    "insights_agent_step_send",
    "Send it. {agent} looks into your home through Selora and asks before changing anything.",
  );
  return [first, second, third].map((s) => interpolate(s, agent));
}

export function renderAskAgentModal(host) {
  const target = host._askAgent;
  if (!target) return "";
  const close = () => _closeAskAgent(host);
  const link = _agentLink(target.name, target.prompt);
  const agent = { agent: target.name };
  return html`
    <div
      class="modal-overlay"
      @click=${(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div
        class="modal-content ask-agent-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ask-agent-title"
      >
        <div class="ask-agent-head">
          <span class="ask-agent-logo"
            >${renderAgentLogo(target.name, 36)}</span
          >
          <div>
            <div id="ask-agent-title" class="ask-agent-title">
              ${interpolate(host._t("insights_ask_agent", "Ask {agent}"), agent)}
            </div>
            <div class="ask-agent-subtitle">${target.title}</div>
          </div>
          <ha-icon-button
            class="ask-agent-close"
            .label=${host._t("insights_agent_close", "Close")}
            @click=${close}
          >
            <ha-icon icon="mdi:close"></ha-icon>
          </ha-icon-button>
        </div>
        <ol class="ask-agent-steps">
          ${_steps(host, target, link).map((s) => html`<li>${s}</li>`)}
        </ol>
        <details class="ask-agent-prompt">
          <summary>
            ${host._t("insights_agent_show_prompt", "Show the prompt")}
          </summary>
          <pre>${target.prompt}</pre>
        </details>
        <div class="ask-agent-actions">
          <button class="btn btn-outline" @click=${() => _copyAgain(host)}>
            <ha-icon
              icon=${target.copied ? "mdi:check" : "mdi:content-copy"}
            ></ha-icon>
            ${
              target.copied
                ? host._t("insights_agent_copied", "Copied")
                : host._t("insights_agent_copy", "Copy prompt")
            }
          </button>
          ${
            // A web chat opens in a new tab and the modal closes. An app link
            // opens in place (a new tab would be left blank) and the modal
            // stays, for the copy if the app isn't installed.
            link
              ? html`<a
                  class="btn btn-primary"
                  href=${link.url}
                  target=${link.web ? "_blank" : "_self"}
                  rel="noopener noreferrer"
                  @click=${() => {
                    if (link.web) close();
                  }}
                >
                  <ha-icon icon="mdi:open-in-new"></ha-icon>
                  ${interpolate(
                    host._t("insights_agent_open", "Open {agent}"),
                    agent,
                  )}
                </a>`
              : html`<button class="btn btn-primary" @click=${close}>
                  ${host._t("insights_agent_done", "Done")}
                </button>`
          }
        </div>
      </div>
    </div>
  `;
}
