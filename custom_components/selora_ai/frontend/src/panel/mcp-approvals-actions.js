// Approving risky MCP calls from a phone: the websocket calls behind the
// settings switches and the approval dialog (render-mcp-approvals.js). Mixed
// into the panel.
//
// The owner chooses which kinds of action an AI app must have approved; a push
// deep-links to `?mcp_approval=<request_id>` (session-actions.js). Changing the
// kinds and answering need a real login session: the backend refuses a
// long-lived token, so an agent holding one cannot approve itself or turn this
// off. Every call is built field by field, never from a spread.

export const MCP_APPROVALS_EVENT = "selora_ai_mcp_approvals_updated";

export async function _loadMcpApprovals() {
  if (!this.hass) return;
  try {
    const result = await this.hass.callWS({
      type: "selora_ai/mcp_approvals/get",
    });
    this._mcpApprovals = {
      categories: Array.isArray(result?.categories) ? result.categories : [],
      enabled: Array.isArray(result?.enabled) ? result.enabled : [],
      minutes: Number(result?.minutes) || 10,
      requests: Array.isArray(result?.requests) ? result.requests : [],
    };
  } catch (_err) {
    // A non-admin, or a backend that predates the command: nothing to show.
    this._mcpApprovals = {
      categories: [],
      enabled: [],
      minutes: 10,
      requests: [],
    };
  }
}

export function _ensureMcpApprovalsSubscription() {
  if (this._mcpApprovalsUnsub || this._mcpApprovalsSubPending) return;
  if (!this.hass?.connection) return;
  this._mcpApprovalsSubPending = true;
  this.hass.connection
    .subscribeEvents(() => this._loadMcpApprovals(), MCP_APPROVALS_EVENT)
    .then((unsub) => {
      this._mcpApprovalsSubPending = false;
      if (!this.isConnected) {
        try {
          unsub();
        } catch (_e) {
          /* best-effort */
        }
        return;
      }
      this._mcpApprovalsUnsub = unsub;
    })
    .catch(() => {
      this._mcpApprovalsSubPending = false;
    });
}

export function _dropMcpApprovalsSubscription() {
  if (this._mcpApprovalsUnsub) {
    try {
      this._mcpApprovalsUnsub();
    } catch (_e) {
      /* best-effort */
    }
  }
  this._mcpApprovalsUnsub = null;
  this._mcpApprovalsSubPending = false;
}

export function _openMcpApproval(id) {
  this._mcpApprovalDialog = { id: String(id), gone: false };
  this._loadMcpApprovals();
}

export function _closeMcpApproval() {
  if (this._mcpApprovalsBusy) return;
  this._mcpApprovalDialog = null;
}

function _errorText(host, err) {
  if (err?.code === "login_session_required") {
    return host._t(
      "mcp_approval_login_required",
      "Do this from the Home Assistant app or a browser where you are signed in — not with an access token.",
    );
  }
  return err?.message || String(err);
}

export async function _setMcpApprovalKind(category, on) {
  if (this._mcpApprovalsBusy || !this._mcpApprovals) return;
  const current = new Set(this._mcpApprovals.enabled);
  if (on) current.add(String(category));
  else current.delete(String(category));
  const categories = this._mcpApprovals.categories.filter((c) =>
    current.has(c),
  );
  this._mcpApprovalsBusy = true;
  try {
    const result = await this.hass.callWS({
      type: "selora_ai/mcp_approvals/set",
      categories,
    });
    this._mcpApprovals = {
      ...this._mcpApprovals,
      enabled: Array.isArray(result?.enabled) ? result.enabled : categories,
    };
  } catch (err) {
    this._showToast?.(_errorText(this, err), "error");
  } finally {
    this._mcpApprovalsBusy = false;
    this._loadMcpApprovals();
  }
}

export async function _decideMcpApproval(requestId, approve) {
  if (this._mcpApprovalsBusy) return;
  this._mcpApprovalsBusy = true;
  try {
    await this.hass.callWS({
      type: "selora_ai/mcp_approvals/decide",
      request_id: String(requestId),
      approve: Boolean(approve),
    });
    this._mcpApprovalDialog = null;
    this._showToast?.(
      approve
        ? this._t("mcp_approval_allowed_toast", "Allowed")
        : this._t("mcp_approval_denied_toast", "Not allowed"),
      "success",
    );
  } catch (err) {
    if (err?.code === "not_found" || err?.code === "expired") {
      // Answered elsewhere or lapsed: the dialog says so.
      this._mcpApprovalDialog = { id: String(requestId), gone: true };
    } else {
      this._showToast?.(_errorText(this, err), "error");
    }
  } finally {
    this._mcpApprovalsBusy = false;
    this._loadMcpApprovals();
  }
}
