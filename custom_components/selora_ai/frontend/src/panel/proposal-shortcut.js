// Cmd+Enter (Ctrl+Enter off a Mac) presses the Accept & Save of the proposal
// card on the newest reply. Only the newest: a card the conversation has moved
// past is accepted by its button, where the user can see what they agree to.

const IS_MAC =
  typeof navigator !== "undefined" &&
  /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");

/** The shortcut as the user's keyboard spells it, for a button's tooltip. */
export const ACCEPT_SHORTCUT_LABEL = IS_MAC ? "⌘↵" : "Ctrl+Enter";

export function isAcceptShortcut(e) {
  return (
    e.key === "Enter" && !!(e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey
  );
}

/** Whether the key went to a text field, a YAML editor or the like. */
export function isEditableTarget(e) {
  const path = e.composedPath ? e.composedPath() : [e.target];
  return path.some(
    (el) =>
      el &&
      (el.isContentEditable ||
        ["INPUT", "TEXTAREA", "SELECT", "HA-CODE-EDITOR"].includes(el.tagName)),
  );
}

function sceneIsPending(msg) {
  const status = msg.scene_status || (msg.scene_id ? "saved" : undefined);
  return status === "pending" || status === undefined;
}

function automationIsPending(msg) {
  const status = msg.automation_status;
  return status === "pending" || status === undefined || status === null;
}

/**
 * The index of the newest reply when it carries a card waiting to be
 * accepted, else -1.
 */
export function pendingProposalIndex(host) {
  const messages = host._messages || [];
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (msg?.role === "user") return -1;
    if (msg?.role !== "assistant") continue;
    if (msg.automation && automationIsPending(msg)) return i;
    if (msg.scene && sceneIsPending(msg)) return i;
    return -1;
  }
  return -1;
}

/** Accept the newest pending proposal. True when there was one to accept. */
export function acceptPendingProposal(host) {
  if (host._streaming || host._loading || host._acceptingByShortcut) {
    return false;
  }
  const index = pendingProposalIndex(host);
  if (index < 0) return false;
  if ((host._acceptAnimating || {})[index]) return false;
  const msg = host._messages[index];
  const accepting = msg.automation
    ? host._acceptAutomationWithEdits(
        index,
        msg.automation,
        `proposal_${index}`,
      )
    : host._acceptScene(index);
  // A second press while the first save is in flight would be refused by the
  // server as already handled, and show that as an error.
  host._acceptingByShortcut = true;
  Promise.resolve(accepting).finally(() => {
    host._acceptingByShortcut = false;
  });
  return true;
}
