// Approving risky MCP calls from a phone: the switches in Settings → MCP
// Server and the approval dialog a push opens. Calls live in
// mcp-approvals-actions.js.
//
// The request reads as Home Assistant names things: the service ("Unlock")
// and each target by its name and area, resolved by the backend. The exact
// call the app sent stays one tap away under "Technical details". Everything
// shown is only ever interpolated as Lit text values — escaped — and set
// apart as what the app asked for, so it cannot pass for Selora's own words.
import { html } from "lit";

import { renderCardHeading } from "../shared/card-heading.js";
import { interpolate } from "../shared/i18n.js";
import { DOMAIN_ICONS } from "./entity-link.js";
import { agentLabel, connectedWith } from "./render-file-access.js";

export const KINDS = {
  code: {
    icon: "mdi:package-down",
    label: ["mcp_approval_kind_code", "Installing code"],
    desc: [
      "mcp_approval_kind_code_desc",
      "HACS downloads and repositories, apps, blueprints, dashboard resources",
    ],
    verb: ["mcp_approval_verb_code", "install code"],
  },
  security: {
    icon: "mdi:lock-open-variant-outline",
    label: ["mcp_approval_kind_security", "Unlocking and opening"],
    desc: [
      "mcp_approval_kind_security_desc",
      "Locks, alarms, garage doors and gates",
    ],
    verb: ["mcp_approval_verb_security", "unlock, disarm or open"],
  },
  removal: {
    icon: "mdi:delete-outline",
    label: ["mcp_approval_kind_removal", "Removing things"],
    desc: [
      "mcp_approval_kind_removal_desc",
      "Devices, entities, integrations, blueprints, cameras, HACS downloads, files",
    ],
    verb: ["mcp_approval_verb_removal", "remove something"],
  },
  restart: {
    icon: "mdi:restart",
    label: ["mcp_approval_kind_restart", "Restarting Home Assistant"],
    desc: [
      "mcp_approval_kind_restart_desc",
      "Every automation stops for about a minute",
    ],
    verb: ["mcp_approval_verb_restart", "restart Home Assistant"],
  },
};

function t(host, [key, fallback], values) {
  const phrase = host._t(key, fallback);
  return values ? interpolate(phrase, values) : phrase;
}

/** The settings block: one switch per kind of action. */
export function renderMcpApprovalSettings(host) {
  const state = host._mcpApprovals;
  if (!state || state.categories.length === 0) return "";
  const enabled = new Set(state.enabled);
  return html`
    <div class="settings-section-title">
      ${host._t("mcp_approval_settings_title", "APPROVE FROM MY PHONE")}
    </div>
    <p style="font-size:13px;color:var(--secondary-text-color);margin:0 0 8px;">
      ${t(
        host,
        [
          "mcp_approval_settings_desc",
          "For these, an AI app needs your approval from the Home Assistant app on your phone, not only in its own chat. One approval lets that app do the same kind of thing for {minutes} minutes.",
        ],
        { minutes: state.minutes },
      )}
    </p>
    ${state.categories
      .filter((c) => KINDS[c])
      .map(
        (category) => html`
          <div class="service-row">
            <div class="service-label-group">
              <label>${t(host, KINDS[category].label)}</label>
              <span class="service-desc">${t(host, KINDS[category].desc)}</span>
            </div>
            <ha-switch
              .checked=${enabled.has(category)}
              ?disabled=${host._mcpApprovalsBusy}
              @change=${(e) =>
                host._setMcpApprovalKind(category, e.target.checked)}
            ></ha-switch>
          </div>
        `,
      )}
  `;
}

function targetIcon(host, target) {
  const icon =
    (target.id && host.hass?.states?.[target.id]?.attributes?.icon) ||
    (target.id && DOMAIN_ICONS[target.id.split(".", 1)[0]]) ||
    "mdi:circle-small";
  return html`<ha-icon .icon=${icon}></ha-icon>`;
}

/** What the app asked for, plainly, with the exact call folded away. */
function renderAsked(host, req) {
  const summary = req.summary;
  if (!summary) {
    // On one line: the quote keeps whitespace (pre-wrap), so a line break
    // around the value showed as a blank line and an indent.
    const action = req.action;
    return html`<blockquote class="file-access-reason">${action}</blockquote>`;
  }
  const targets = Array.isArray(summary.targets) ? summary.targets : [];
  return html`
    <div class="mcp-approval-asked">
      <div class="mcp-approval-what">${summary.what}</div>
      ${
        targets.length
          ? html`<ul class="mcp-approval-targets">
              ${targets.map(
                (target) => html`
                  <li>
                    ${targetIcon(host, target)}
                    <span class="mcp-approval-target-name">${target.name}</span>
                    ${
                      target.detail
                        ? html`<span class="mcp-approval-target-detail"
                            >${target.detail}</span
                          >`
                        : ""
                    }
                  </li>
                `,
              )}
            </ul>`
          : ""
      }
      ${
        summary.more
          ? html`<div class="mcp-approval-more">
              ${t(host, ["mcp_approval_more", "and {count} more"], {
                count: summary.more,
              })}
            </div>`
          : ""
      }
    </div>
    <details class="mcp-approval-details">
      <summary>${host._t("mcp_approval_details", "Technical details")}</summary>
      <code>${req.action}</code>
    </details>
  `;
}

function renderRequest(host, req, minutes) {
  const kind = KINDS[req.category] || KINDS.removal;
  const who = req.agent_client || agentLabel(host, req);
  // Signed in as the homeowner is the normal case and says nothing; a named
  // key or a Home Assistant token is worth a line.
  const via =
    req.agent_kind && req.agent_kind !== "selora_account"
      ? connectedWith(host, req)
      : "";
  return html`
    ${renderCardHeading({
      icon: kind.icon,
      title: t(host, ["mcp_approval_headline", "{agent} wants to {verb}"], {
        agent: who,
        verb: t(host, kind.verb),
      }),
    })}
    <div class="file-access-section-label">
      ${host._t("mcp_approval_asked", "What the app asked to do")}
    </div>
    ${renderAsked(host, req)}
    <div class="file-access-risk">
      <ha-icon icon="mdi:timer-outline"></ha-icon>
      <span>
        ${t(
          host,
          [
            "mcp_approval_scope",
            "Allowing lets {agent} {verb} for the next {minutes} minutes, starting with this.",
          ],
          { agent: who, verb: t(host, kind.verb), minutes },
        )}
      </span>
    </div>
    ${
      via
        ? html`<p class="file-access-via">
            ${host._t("file_access_connected_with", "Connected with")}: ${via}
          </p>`
        : ""
    }
    <div class="file-access-footer">
      <div class="file-access-footer-buttons">
        <button
          class="btn btn-outline"
          ?disabled=${host._mcpApprovalsBusy}
          @click=${() => host._decideMcpApproval(req.id, false)}
        >
          ${host._t("mcp_approval_deny", "Don't allow")}
        </button>
        <button
          class="btn btn-primary"
          ?disabled=${host._mcpApprovalsBusy}
          @click=${() => host._decideMcpApproval(req.id, true)}
        >
          ${host._t("mcp_approval_allow", "Allow")}
        </button>
      </div>
    </div>
  `;
}

function renderGone(host) {
  return html`
    ${renderCardHeading({
      icon: "mdi:shield-check-outline",
      title: host._t("mcp_approval_title", "Approval request"),
    })}
    <p class="file-access-status">
      ${host._t(
        "mcp_approval_gone",
        "This request was already answered or has expired.",
      )}
    </p>
    <div class="file-access-actions">
      <button class="btn btn-outline" @click=${() => host._closeMcpApproval()}>
        ${host._t("file_access_close", "Close")}
      </button>
    </div>
  `;
}

/** The dialog a push opens, for one request. */
export function renderMcpApprovalDialog(host) {
  const target = host._mcpApprovalDialog;
  if (!target) return "";
  const state = host._mcpApprovals;
  const req = state?.requests?.find((r) => r?.id === target.id);
  let body;
  if (!state) body = html`<span class="spinner"></span>`;
  else if (target.gone || !req) body = renderGone(host);
  else body = renderRequest(host, req, state.minutes);
  return html`
    <div
      class="modal-overlay"
      @click=${(e) => {
        if (e.target === e.currentTarget) host._closeMcpApproval();
      }}
    >
      <div
        class="modal-content file-access-dialog"
        role="dialog"
        aria-modal="true"
      >
        ${body}
      </div>
    </div>
  `;
}
