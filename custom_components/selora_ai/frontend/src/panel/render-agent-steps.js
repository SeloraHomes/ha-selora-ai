import { html } from "lit";
import { keyed } from "lit/directives/keyed.js";

// Agent-activity timeline — the PostHog-style "what's happening" rail shown
// ABOVE an assistant reply (not crammed inside the answer card). Steps arrive
// over the chat stream as {type:"step"} events (see __init__._emit_step /
// agent_steps.py), are accumulated on the message as msg.steps, and restored
// on session reload.
//
// Each step: { id, kind, label, status, detail?, icon? }
//   kind:   tool | draft | validate | correct | info | done | error
//   status: active | done | warn | error

const STATUS_ICON = {
  active: "mdi:loading",
  done: "mdi:check-circle-outline",
  warn: "mdi:alert-circle-outline",
  error: "mdi:close-circle-outline",
};

// Fallback glyph by kind when a step carries no explicit icon and its status
// doesn't dictate one.
const KIND_ICON = {
  tool: "mdi:cog-outline",
  draft: "mdi:pencil-outline",
  validate: "mdi:shield-check-outline",
  correct: "mdi:autorenew",
  info: "mdi:information-outline",
};

const STATUS_SEVERITY = { done: 0, active: 1, warn: 2, error: 3 };

function _stepColor(status) {
  // Only attention states get colour. Completed/neutral steps stay in the
  // secondary text colour so the timeline reads as a quiet trail.
  if (status === "warn") return "var(--warning-color, #f59e0b)";
  if (status === "error") return "var(--error-color, #ef4444)";
  return "var(--secondary-text-color)";
}

function _stepIcon(step) {
  // Attention states own the glyph (spinner / alert) regardless of the step's
  // own icon, so a warning still reads as a warning.
  if (step.status === "active") return STATUS_ICON.active;
  if (step.status === "warn") return STATUS_ICON.warn;
  if (step.status === "error") return STATUS_ICON.error;
  // Otherwise prefer the backend-supplied per-tool icon (magnifier for a
  // search, eye for a state read…), falling back to a kind icon.
  return step.icon || KIND_ICON[step.kind] || STATUS_ICON.done;
}

// Collapse repeats: the model often calls the same read tool across several
// rounds ("Listed your devices" ×3). Keep one row per (kind+label), in
// first-seen order, carrying the most severe status seen for that key so a
// later warning isn't hidden by an earlier success.
function _dedupeSteps(steps) {
  const byKey = new Map();
  for (const step of steps) {
    if (!step || !step.label) continue;
    const key = `${step.kind || ""}::${step.label}`;
    const prev = byKey.get(key);
    if (!prev) {
      byKey.set(key, { ...step });
      continue;
    }
    if (
      (STATUS_SEVERITY[step.status] ?? 0) > (STATUS_SEVERITY[prev.status] ?? 0)
    ) {
      prev.status = step.status;
      if (step.detail) prev.detail = step.detail;
    }
  }
  return [...byKey.values()];
}

// Render a message's activity timeline, or "" when it has none.
//
// Most people don't care which reads the model made, so the timeline is
// folded behind a one-line summary ("4 steps") once the reply has words to
// show. Until then the steps ARE the progress (the turn would otherwise sit on
// three dots and land all at once), so a reply still waiting for its first
// token shows the step it is on, one line replaced in place as the next one
// starts. A step still running after the fold (a later tool round) names
// itself on the summary line with a spinner, and a warning or an error tints
// the summary so the fold never hides one.
export function renderAgentSteps(host, msg) {
  const steps = msg?.steps;
  if (!Array.isArray(steps) || steps.length === 0) return "";
  const items = _dedupeSteps(steps);
  if (items.length === 0) return "";
  // The live line reads the steps in arrival order: deduping keeps a repeated
  // step at its FIRST position, so after A, B, A it would still name B.
  if (msg._streaming && !msg.content) {
    return _renderCurrent(
      msg,
      steps.filter((s) => s?.label),
    );
  }
  // One template for both fold states, so lit keeps the summary's element
  // across a toggle: its chevron turns instead of the line re-entering.
  return html`${_renderSummary(host, msg, items)}${
    msg._stepsOpen ? _renderTimeline(items) : ""
  }`;
}

// The step a waiting reply is on: the one running, else the latest.
function _currentStep(items) {
  for (let i = items.length - 1; i >= 0; i--) {
    if (items[i].status === "active") return items[i];
  }
  return items[items.length - 1];
}

// One line for a reply still waiting for words. When the step changes, the
// label it replaces is wiped off left to right while the new one is written
// in behind it. Each label is keyed, so lit makes an element per label and
// its animation plays once; the outgoing label is remembered on the message
// so it can be drawn leaving.
function _renderCurrent(msg, items) {
  const label = _currentStep(items).label;
  if (msg._liveLabel !== label) {
    msg._liveLabelPrev = msg._liveLabel;
    msg._liveLabel = label;
  }
  const prev = msg._liveLabelPrev;
  return html`
    <div class="agent-steps-live" aria-live="polite">
      <ha-icon
        icon=${STATUS_ICON.active}
        class="agent-step-spin"
        style="--mdc-icon-size:16px;"
      ></ha-icon>
      <span class="agent-steps-live-text">
        ${
          prev
            ? keyed(
                `out:${prev}`,
                html`<span class="agent-steps-live-out" aria-hidden="true"
                  >${prev}</span
                >`,
              )
            : ""
        }
        ${keyed(
          `in:${label}`,
          html`<span class="agent-steps-live-in${prev ? " after-out" : ""}"
            >${label}</span
          >`,
        )}
      </span>
    </div>
  `;
}

function _worstStatus(items) {
  let worst = "done";
  for (const step of items) {
    if ((STATUS_SEVERITY[step.status] ?? 0) > (STATUS_SEVERITY[worst] ?? 0)) {
      worst = step.status;
    }
  }
  return worst;
}

function _summaryIcon(running, worst) {
  if (running) return STATUS_ICON.active;
  if (worst === "warn" || worst === "error") return STATUS_ICON[worst];
  return STATUS_ICON.done;
}

function _renderSummary(host, msg, items) {
  const open = !!msg._stepsOpen;
  const running = items.find((s) => s.status === "active");
  const worst = _worstStatus(items);
  const attention = worst === "warn" || worst === "error";
  const fallback = `${items.length} steps`;
  const count = host._tn
    ? host._tn("chat_steps_summary", items.length, fallback)
    : fallback;
  const toggle = () => {
    msg._stepsOpen = !open;
    host.requestUpdate?.();
  };
  return html`
    <button
      type="button"
      class="agent-steps-summary"
      aria-expanded=${open ? "true" : "false"}
      @click=${toggle}
      style="display:inline-flex;align-items:center;gap:6px;align-self:flex-start;margin:2px 2px ${
        open ? "7px" : "10px"
      };padding:0;border:0;background:none;cursor:pointer;font:inherit;font-size:12px;line-height:1.3;color:${_stepColor(
        worst,
      )};opacity:${attention ? 1 : 0.9};"
    >
      <ha-icon
        icon=${_summaryIcon(running, worst)}
        class=${running ? "agent-step-spin" : ""}
        style="--mdc-icon-size:16px;"
      ></ha-icon>
      <span>${count}${running ? ` · ${running.label}` : ""}</span>
      <ha-icon
        class="agent-steps-chevron"
        icon="mdi:chevron-down"
        style="--mdc-icon-size:14px;"
      ></ha-icon>
    </button>
  `;
}

// The timeline itself. A thin vertical rail connects the icon nodes so it
// reads as a process trail. Opened from the summary, the rows cascade in one
// after another.
function _renderTimeline(items) {
  const lastIndex = items.length - 1;
  return html`
    <div
      class="agent-steps"
      style="display:flex;flex-direction:column;gap:7px;margin:2px 2px 10px;"
    >
      ${items.map((step, i) => {
        const color = _stepColor(step.status);
        const spinning = step.status === "active";
        const emphasised = step.status === "warn" || step.status === "error";
        // A plain flex row with align-items:center lets flexbox centre the
        // icon against the text line directly — robust to ha-icon's internal
        // SVG box and font metrics, where a fixed-height wrapper drifted. A
        // relatively-positioned icon cell carries a thin connector to the
        // next node (absolute, so it never disturbs the centring).
        const showRail = i !== lastIndex;
        return html`
          <div
            class="agent-step"
            style="display:flex;align-items:center;gap:9px;--i:${i};"
            title=${step.detail || ""}
          >
            <div
              style="position:relative;width:16px;height:16px;flex-shrink:0;display:flex;align-items:center;justify-content:center;"
            >
              ${
                showRail
                  ? html`<span
                      class="agent-step-rail"
                      style="position:absolute;left:50%;top:15px;height:11px;width:1px;background:var(--divider-color);transform:translateX(-50%);"
                    ></span>`
                  : ""
              }
              <ha-icon
                icon=${_stepIcon(step)}
                class=${spinning ? "agent-step-spin" : ""}
                style="--mdc-icon-size:16px;color:${color};"
              ></ha-icon>
            </div>
            <span
              style="font-size:12px;line-height:1.3;color:${
                emphasised ? color : "var(--secondary-text-color)"
              };${emphasised ? "" : "opacity:0.9;"}"
              >${step.label}</span
            >
          </div>
        `;
      })}
    </div>
  `;
}
