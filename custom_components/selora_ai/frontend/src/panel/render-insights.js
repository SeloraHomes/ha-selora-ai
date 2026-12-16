import { html } from "lit";
import { renderActionButton } from "../shared/action-button.js";
import { renderMarkdown } from "../shared/markdown.js";
import {
  renderAgentButtons,
  renderAskAgentModal,
} from "./health-agent-buttons.js";
import { renderQuickActions } from "./quick-actions.js";
import { renderTechnical, technicalLines } from "./health-technical.js";
import { renderHealthGauge } from "./health-gauge.js";
import {
  renderScoreBar,
  renderScoreBreakdown,
  syncScoreBar,
} from "./health-score-breakdown.js";
import { renderDeleteDeviceModal } from "./render-delete-device-modal.js";

// Health tab.
//   A deterministic health score + a checklist: every check that ran (device
//   health, automation hygiene, updates), each shown clear or expanded to its
//   finding cards. Data loaded via insights-actions.js (_loadAudit).

const _SEVERITY_META = {
  critical: { color: "#ef4444", icon: "mdi:alert-octagon", order: 0 },
  warning: { color: "#f59e0b", icon: "mdi:alert", order: 1 },
  info: { color: "#3b82f6", icon: "mdi:information", order: 2 },
};

function _severityMeta(sev) {
  return _SEVERITY_META[sev] || _SEVERITY_META.info;
}

function _relativeTime(host, iso) {
  if (!iso) return host._t("insights_never", "never");
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const mins = Math.max(0, Math.round((Date.now() - then) / 60000));
  if (mins < 1) return host._t("insights_just_now", "just now");
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  return hrs < 24 ? `${hrs} h ago` : `${Math.round(hrs / 24)} d ago`;
}

// ── Audit (primary) ──────────────────────────────────────────────────

const _CATEGORY_LABEL = {
  issue: "Issue",
  fix: "Fix",
  improvement: "Improvement",
};

// Render a set of entity references as live HA tile cards, hydrated by the
// panel's _hydrateEntityChips (same path as chat). Only entity_ids that
// actually exist get a tile — an unknown id (e.g. an LLM slip in an audit
// card) is dropped rather than rendered as a broken "unavailable" tile.
function _entityCards(host, entityIds) {
  const ids = (entityIds || []).filter((e) => host.hass?.states?.[e]);
  if (!ids.length) return "";
  return html`<div
    class="selora-entity-grid audit-card-tiles"
    data-entity-ids=${ids.join(",")}
  ></div>`;
}

// Build the chat message for a recommendation's "Ask Selora" button. The
// finding's `action` is a terse card label ("Replace sensor battery.") —
// useless as a prompt on its own. Send the full context (title + detail +
// the affected entity_ids so the assistant can resolve them) framed as a
// help request, so the reply is grounded and actionable.
function _askPrompt(rec) {
  const parts = [
    `My home audit flagged this ${rec.category || "issue"}: "${rec.title}".`,
  ];
  if (rec.detail) parts.push(rec.detail);
  if (rec.entities && rec.entities.length) {
    parts.push(`Affected entities: ${rec.entities.join(", ")}.`);
  }
  const technical = technicalLines(rec);
  if (technical.length)
    parts.push(`Technical details: ${technical.join("; ")}.`);
  // Without the "nothing new" guard the architect reads "how do I fix it" on
  // an automation finding as "build the automation". The fix itself is often
  // a delete or an edit (a duplicate automation), so the reply may offer it:
  // every change in chat waits on the user's confirmation card.
  parts.push(
    "Please explain what's going on and recommend what to do. Don't create " +
      "any new automations, scenes, or devices. If the fix is to delete or " +
      "change something, offer it so I can confirm.",
  );
  return parts.join(" ");
}

// A finding's Settings link is a path inside HA: the router follows pushState
// plus location-changed, without a reload.
function _openLink(link) {
  if (!link.startsWith("/")) {
    window.open(link, "_blank", "noopener");
    return;
  }
  history.pushState(null, "", link);
  window.dispatchEvent(new Event("location-changed"));
}

// HA's `in_progress` is a boolean, or the percentage on older cores — where
// 0 means just started, not idle.
export function updateInProgress(attributes) {
  const progress = attributes?.in_progress;
  return progress === true || typeof progress === "number";
}

// Installs the update from the card. "Updating…" while the install runs,
// whether this card started it or something else did.
function _updateButton(host, rec) {
  const entityId = rec.update_entity;
  const updating =
    host._installingUpdates?.has(entityId) ||
    updateInProgress(host.hass?.states?.[entityId]?.attributes);
  return renderActionButton({
    label: updating
      ? host._t("insights_updating", "Updating…")
      : host._t("insights_install_update", "Update"),
    // Arrow up onto the tray: an upgrade, like the tile's package-up icon.
    mark: "mdi:upload",
    markContent: updating
      ? html`<span class="spinner" style="width:14px;height:14px;"></span>`
      : null,
    tone: "primary",
    disabled: updating,
    onClick: () => host._installUpdate(rec),
  });
}

// Whether Ignore fits the card: a repair, or the devices it is about. An
// integration's error lists the devices it took down as evidence; excluding
// them would hide working devices from Selora and leave the error showing.
export function canIgnore(rec) {
  if (rec.check_id === "integration_errors") return false;
  return Boolean(rec.repair || rec.device_id || rec.entities?.length);
}

// The link button's words, translated: the backend's link_label is the
// English fallback for the page the link opens.
export function linkLabel(host, rec) {
  if (rec.link?.startsWith("/config/repairs")) {
    return host._t("insights_open_repairs", rec.link_label || "Open Repairs");
  }
  return host._t(
    "insights_open_settings",
    rec.link_label || "Open in Settings",
  );
}

function _recCard(host, rec) {
  // A finding with nothing for an AI to look into (a pending update) offers
  // no Ask buttons.
  const ask = rec.ask_ai !== false;
  const meta = _severityMeta(rec.severity);
  const category = host._t(
    `insights_kind_${rec.category}`,
    _CATEGORY_LABEL[rec.category] || rec.category,
  );
  return html`
    <div class="audit-card">
      <div class="audit-card-bar" style="background:${meta.color};"></div>
      <div class="audit-card-body">
        <div class="audit-card-head">
          <ha-icon
            icon=${meta.icon}
            style="color:${meta.color};--mdc-icon-size:18px;"
          ></ha-icon>
          <span class="audit-card-title">${rec.title}</span>
          <span class="badge audit-card-badge">${category}</span>
        </div>
        ${
          rec.detail
            ? html`<div class="audit-card-detail">${rec.detail}</div>`
            : ""
        }
        ${renderTechnical(host, rec)} ${_entityCards(host, rec.entities)}
        <div class="audit-card-actions">
          ${
            // The quick-action pills, one gold answer per row: Update where
            // the card can install, else Ask Selora AI, else the link.
            rec.update_entity ? _updateButton(host, rec) : ""
          }
          ${
            ask
              ? renderActionButton({
                  label: host._t("insights_ask_selora", "Ask Selora AI"),
                  tone: "primary",
                  onClick: () => host._askInNewChat(_askPrompt(rec)),
                })
              : ""
          }
          ${ask ? renderAgentButtons(host, rec) : ""}
          ${
            rec.link
              ? renderActionButton({
                  label: linkLabel(host, rec),
                  mark: "mdi:open-in-new",
                  tone: ask || rec.update_entity ? "quiet" : "primary",
                  onClick: () => _openLink(rec.link),
                })
              : ""
          }
          ${
            // Offline past the removable threshold, and its integration can
            // actually release the device — both decided by the backend, so the
            // button never offers a deletion that would fail.
            rec.removable && rec.device_id
              ? renderActionButton({
                  label: host._t("insights_delete_device", "Delete device"),
                  mark: "mdi:trash-can-outline",
                  tone: "danger",
                  onClick: () => host._promptDeleteDevice(rec),
                })
              : ""
          }
          ${
            canIgnore(rec)
              ? renderActionButton({
                  label: host._t("insights_ignore_short", "Ignore"),
                  mark: "mdi:bell-off-outline",
                  onClick: () => host._ignoreFix(rec),
                })
              : ""
          }
        </div>
      </div>
    </div>
  `;
}

// One checklist row: what the check assessed + its outcome. A clear check
// shows a green tick (so the user sees it WAS tested); a check with issues
// shows an amber marker and expands to the finding cards below it.
function _checkRow(host, check) {
  const issues = check.status === "issues";
  const errored = check.status === "error";
  const findings = check.findings || [];
  const statusText = errored
    ? host._t("insights_check_error", "Couldn't check")
    : issues
      ? `${findings.length} ${findings.length === 1 ? "issue" : "issues"}`
      : host._t("insights_check_clear", "Clear");
  const iconName = errored
    ? "mdi:help-circle-outline"
    : issues
      ? "mdi:alert-circle"
      : "mdi:check-circle";
  const iconClass = errored
    ? "check-error"
    : issues
      ? "check-issues"
      : "check-clear";
  const badgeClass = errored ? "error" : issues ? "issues" : "clear";
  return html`
    <div
      id=${`hc-${check.check_id}`}
      class="check-item ${issues ? "check-item-issues" : ""}"
    >
      <div class="check-head">
        <ha-icon class="check-icon ${iconClass}" icon=${iconName}></ha-icon>
        <span class="check-title">${check.title}</span>
        ${
          check.kind === "model"
            ? html`<span class="badge check-ai">AI</span>`
            : ""
        }
        <span class="check-badge ${badgeClass}">${statusText}</span>
      </div>
      ${
        issues
          ? html`<div class="audit-cards check-findings">
              ${findings.map((f) => _recCard(host, f))}
            </div>`
          : ""
      }
    </div>
  `;
}

function _auditBody(host) {
  // Show the loading state while a run is in flight OR before the first fetch
  // resolves — otherwise the page briefly flashes the "No audit yet" empty
  // state on open, before _loadAudit populates the checklist.
  if (host._auditRunning || !host._auditLoaded) {
    return html`<div class="insight-audit-card">
      <div class="insight-audit-status insight-audit-running">
        <span class="spinner"></span>
        <div>
          <div>${host._t("insights_audit_running", "Running checks…")}</div>
        </div>
      </div>
    </div>`;
  }
  const status = host._auditStatus;
  // Deterministic check catalog: show the full checklist — every check that
  // ran, whether it's clear, and (expanded) what it found.
  const checks = host._auditChecks || [];
  if (checks.length) {
    return html`<div class="check-list">
      ${checks.map((c) => _checkRow(host, c))}
    </div>`;
  }
  if (status === "no_llm") {
    return html`<div class="insight-audit-card">
      <div class="insight-audit-status">
        ${host._t(
          "insights_audit_no_llm",
          "Configure an LLM provider in Settings to get daily home audits.",
        )}
      </div>
    </div>`;
  }
  if (status === "unsupported") {
    return html`<div class="insight-audit-card">
      <div class="insight-audit-status">
        ${host._t(
          "insights_audit_unsupported",
          "Home audits need a cloud LLM provider (Anthropic, Gemini, or OpenAI). A local model can't run them.",
        )}
      </div>
    </div>`;
  }
  if (status === "error") {
    return html`<div class="insight-audit-card">
      <div class="insight-audit-status">
        ${host._t("insights_audit_error", "The last audit failed.")}
        ${
          host._auditError
            ? html`<div class="insight-audit-err">${host._auditError}</div>`
            : ""
        }
      </div>
    </div>`;
  }

  const recs = host._auditRecommendations || [];
  if (status === "ok" && recs.length) {
    return html`<div class="audit-cards">
      ${recs.map((r) => _recCard(host, r))}
    </div>`;
  }
  // Fallback: a model that didn't return structured JSON — render its prose.
  if (status === "ok" && host._auditResponse) {
    return html`
      <div class="insight-audit-card">
        <div
          class="insight-audit-md"
          .innerHTML=${renderMarkdown(host._auditResponse)}
        ></div>
        ${
          host._auditQuickActions && host._auditQuickActions.length
            ? html`<div class="insight-audit-actions">
                ${renderQuickActions(host, host._auditQuickActions, {})}
              </div>`
            : ""
        }
      </div>
    `;
  }
  // A completed audit that found nothing to flag ([] recommendations, no
  // prose): the home is healthy. Distinct from "never ran" so it doesn't read
  // as "No audit yet".
  if (status === "ok") {
    return html`<div class="insight-audit-card">
      <div class="insight-audit-status">
        ${host._t(
          "insights_audit_empty_ok",
          "All clear — the last audit found nothing to fix or improve.",
        )}
      </div>
    </div>`;
  }
  return html`<div class="insight-audit-card">
    <div class="insight-audit-status">
      ${host._t(
        "insights_audit_pending",
        "No audit yet — the first one runs shortly after startup, or run it now.",
      )}
    </div>
  </div>`;
}

export function renderInsights(host) {
  if (host._insightsEnabled === false) {
    return html`
      <div class="scroll-view">
        <div class="page-root">
          <div class="empty-state" style="text-align:center;padding:48px 16px;">
            <ha-icon
              icon="mdi:heart-off-outline"
              style="--mdc-icon-size:40px;opacity:0.4;"
            ></ha-icon>
            <p>
              ${host._t(
                "insights_disabled",
                "Health monitoring is turned off. Enable it in Settings to monitor your home's health.",
              )}
            </p>
          </div>
        </div>
      </div>
    `;
  }

  // Home still booting: devices are reconnecting, so any score would over-count
  // offline devices. Show a spinner instead of a misleading gauge — the panel
  // re-fetches on its own (insights-actions) once the settle grace elapses.
  if (host._auditSettling) {
    return html`
      <div class="scroll-view">
        <div class="page-root">
          <div class="page-header">
            <h1 class="page-h1">${host._t("insights_title", "Health")}</h1>
          </div>
          <div class="insights-settling">
            <span class="spinner"></span>
            <div class="insights-settling-title">
              ${host._t(
                "insights_settling_title",
                "Your home is still starting up",
              )}
            </div>
            <div class="insights-settling-sub">
              ${host._t(
                "insights_settling_sub",
                "We'll run a health check once your devices are back online.",
              )}
            </div>
          </div>
        </div>
      </div>
    `;
  }

  return html`
    <div
      class="scroll-view"
      @scroll=${(e) => syncScoreBar(host, e.currentTarget)}
    >
      <div class="page-root">
        <div class="page-header">
          <h1 class="page-h1">${host._t("insights_title", "Health")}</h1>
          <span class="page-header-spacer"></span>
          <button
            class="filter-row-action"
            ?disabled=${host._auditRunning}
            @click=${() => host._rerunAudit()}
          >
            <ha-icon icon="mdi:refresh" style="--mdc-icon-size:13px;"></ha-icon>
            ${host._t("insights_rerun_audit", "Re-run")}
          </button>
        </div>
        <div class="page-sub">
          ${host._t("insights_last_audit", "Last checked")}:
          ${_relativeTime(host, host._auditGeneratedAt)}
        </div>

        ${renderScoreBreakdown(host, renderHealthGauge(host))}
        ${renderScoreBar(host)} ${_auditBody(host)}
        ${renderDeleteDeviceModal(host)} ${renderAskAgentModal(host)}
      </div>
    </div>
  `;
}
