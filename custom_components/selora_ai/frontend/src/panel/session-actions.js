// Session management actions (prototype-assigned to SeloraAIArchitectPanel)

import { stripEntityMarkers } from "./chat-autocomplete.js";
import { resetProposalDiffState } from "./render-proposal-diff.js";
import { loadHomeSuggestions } from "./home-suggestions.js";
import { isDashboardRecipe } from "./recipe-grid.js";

const PANEL_PREFIX = "/selora-ai";
const VALID_TABS = [
  "chat",
  "automations",
  "scenes",
  "recipes",
  "dashboards",
  "settings",
  "usage",
  "insights",
];

// The HA sidebar link points at the bare /selora-ai path with no tab suffix,
// so returning to the panel from another HA page re-creates it on the default
// chat tab and the URL alone can't restore where the user was. Remember the
// last active tab for the browser session so the round-trip keeps it.
const TAB_STORAGE_KEY = "selora_ai_active_tab";

function _readStoredTab() {
  try {
    return window.sessionStorage.getItem(TAB_STORAGE_KEY);
  } catch {
    return null;
  }
}

function _writeStoredTab(tab) {
  try {
    window.sessionStorage.setItem(TAB_STORAGE_KEY, tab);
  } catch {
    // Storage unavailable (private mode / disabled): tab restore just won't
    // persist — not worth surfacing.
  }
}

// A reload re-creates the panel with no active session, and auto-open would
// land on the most recent conversation rather than the one that was open.
// Remember the open conversation for the browser session the same way.
const SESSION_STORAGE_KEY = "selora_ai_active_session";

export function _rememberActiveSession(sessionId) {
  try {
    if (sessionId)
      window.sessionStorage.setItem(SESSION_STORAGE_KEY, sessionId);
    else window.sessionStorage.removeItem(SESSION_STORAGE_KEY);
  } catch {
    // Storage unavailable: a reload falls back to the latest conversation.
  }
}

function _readStoredSession() {
  try {
    return window.sessionStorage.getItem(SESSION_STORAGE_KEY);
  } catch {
    return null;
  }
}

function _parsePath(pathname) {
  // Returns ``{ tab, subpath }`` where ``subpath`` is whatever
  // follows ``/selora-ai/<tab>/``. Used for slug-aware deep links
  // like ``/selora-ai/recipes/bedtime-routine`` so reloading
  // mid-wizard restores the right view.
  if (!pathname.startsWith(PANEL_PREFIX)) return { tab: null, subpath: "" };
  const rest = pathname.slice(PANEL_PREFIX.length).replace(/^\/+|\/+$/g, "");
  if (!rest) return { tab: "chat", subpath: "" };
  const [head, ...tail] = rest.split("/");
  if (!VALID_TABS.includes(head)) return { tab: null, subpath: "" };
  return { tab: head, subpath: tail.join("/") };
}

function _tabFromPath(pathname) {
  return _parsePath(pathname).tab;
}

export function _setActiveTab(tab) {
  if (!VALID_TABS.includes(tab)) return;
  // Header tab switches go through history.replaceState (no location-changed
  // event), so close any open row menu here too — otherwise a fixed-position
  // burger menu can survive the switch and reappear at its stale coordinates.
  this._closeRowMenus?.();
  this._activeTab = tab;
  _writeStoredTab(tab);
  const target = tab === "chat" ? PANEL_PREFIX : `${PANEL_PREFIX}/${tab}`;
  if (window.location.pathname !== target) {
    const url = new URL(window.location);
    url.pathname = target;
    window.history.replaceState({}, "", url);
  }
}

// Jump from a recipe pill (on an automation/scene row) to the recipe that
// installed it. Switches to the Recipes tab (Dashboards for a recipe that
// owns a dashboard), closes the mobile sidebar, then
// routes through the deep-link opener so a recipe that's in the catalog but
// not yet staged on disk still resolves.
export function _openRecipeFromPill(slug) {
  if (!slug) return;
  const known = [
    ...(this._recipesList?.available || []),
    ...(this._recipesCatalog?.recipes || []),
  ].find((r) => r.slug === slug);
  this._setActiveTab(isDashboardRecipe(known) ? "dashboards" : "recipes");
  this._showSidebar = false;
  this._recipesView = "list";
  this._openRecipeFromDeepLink?.(slug);
}

// URL helper for the recipes wizard. ``slug`` null →
// ``/selora-ai/recipes``; otherwise → ``/selora-ai/recipes/<slug>``
// (``dashboards`` in place of ``recipes`` on the Dashboards page).
//
// We deliberately do NOT encode the current step in the URL. The
// wizard's per-step state (typed inputs, picked device selections,
// install result) lives only in memory — restoring to Step 3 on a
// reload would put the user on a "pick devices" screen with empty
// selections, which is more confusing than restarting at Step 1.
// So reloads always land at Step 1; the URL just records which
// recipe is open. The ``step`` parameter is accepted for call-site
// API compatibility and ignored.
export function _setRecipeWizardUrl(slug) {
  const page = this._activeTab === "dashboards" ? "dashboards" : "recipes";
  const target = slug
    ? `${PANEL_PREFIX}/${page}/${encodeURIComponent(slug)}`
    : `${PANEL_PREFIX}/${page}`;
  const url = new URL(window.location);
  const slugChanged = url.pathname !== target;
  url.pathname = target;
  // Strip any legacy ?step= param so old bookmarks don't sustain
  // the stale-restore behaviour after this change ships.
  url.searchParams.delete("step");
  if (slugChanged) {
    window.history.pushState({}, "", url);
  } else if (url.toString() !== window.location.toString()) {
    window.history.replaceState({}, "", url);
  }
}

export function _checkTabParam() {
  // eslint-disable-next-line prefer-const -- `tab` is reassigned by the restore below
  let { tab, subpath } = _parsePath(window.location.pathname);
  // Once per panel lifetime: if we landed on the bare path (tab === "chat")
  // but the user was last on another tab this session, restore it. Rewriting
  // the URL here lets the normal activation below fire the tab's data load.
  if (!this._tabRestored) {
    this._tabRestored = true;
    if (tab === "chat" && this._activeTab === "chat") {
      const stored = _readStoredTab();
      if (stored && stored !== "chat" && VALID_TABS.includes(stored)) {
        tab = stored;
        const url = new URL(window.location);
        url.pathname = `${PANEL_PREFIX}/${stored}`;
        window.history.replaceState({}, "", url);
      }
    }
  }
  // updated() calls this on every new hass object, so the per-tab data loads
  // below must fire only on the actual tab *activation* — not on every HA
  // state update — or each state change spams the backend (recipes/list,
  // usage stats, grants/tokens) while the tab stays open.
  const tabActivated = tab && tab !== this._activeTab;
  if (tabActivated) {
    this._activeTab = tab;
    if (tab !== "chat") this._showSidebar = false;
  }
  // hass can land AFTER a tab was already activated: on a direct nav or
  // restore to /selora-ai/<tab> via a mount path where `hass` arrives after
  // connectedCallback, the activation above ran the tab's data load with no
  // `this.hass`, the requests failed and were swallowed, and tabActivated is
  // now false so nothing retries — the tab stays empty until the user leaves
  // and returns. Treat the undefined->defined hass transition as a reason to
  // (re)load the active tab's data. Fires at most once per hass arrival, so it
  // doesn't spam the backend on ordinary state updates.
  const hassJustArrived = !!this.hass && !this._hadHass;
  this._hadHass = !!this.hass;
  const shouldLoad = tabActivated || hassJustArrived;
  // Deep-linking to /selora-ai/usage skips the Settings → Usage click that
  // normally triggers the stats load, so kick it off here.
  if (tab === "usage" && shouldLoad) this._loadUsageStats?.();
  // Same for /selora-ai/insights — load audit + health data on direct nav.
  if (tab === "insights" && shouldLoad) this._openInsights?.();
  // Same story for /selora-ai/recipes and /selora-ai/dashboards (one
  // pipeline, two pages) — the user lands directly on the
  // tab without going through the click handler that calls
  // ``_loadRecipesList``. Without this they see an empty list until
  // they hit Refresh.
  if (tab === "recipes" || tab === "dashboards") {
    if (shouldLoad) this._loadRecipesList?.();
    // /selora-ai/recipes/<slug>?step=N deep link: open the wizard
    // for that slug (if not already) and jump to the requested step
    // once detail is loaded. Skip slug ping when the wizard already
    // matches to avoid resetting in-flight state.
    if (subpath) {
      const slug = decodeURIComponent(subpath.split("/")[0] || "");
      // The URL only records which recipe is open, not the wizard
      // step. Reload always lands on Step 1 — per-step state (typed
      // inputs, picked devices, install result) is in-memory and
      // can't be reconstructed from the URL, so restoring to a
      // later step would show a half-empty form.
      if (slug && slug !== this._recipeWizardSlug) {
        this._openRecipeFromDeepLink?.(slug);
      }
    } else if (this._recipesView === "wizard") {
      // URL went back to the bare /recipes path while a wizard was
      // open (browser Back) — close the wizard so state follows URL.
      this._closeRecipeWizard?.();
    }
  }
  // Same for /selora-ai/settings — the grants and MCP token lists are
  // mutable from elsewhere (the approval flow records Always grants
  // server-side; revokes happen on this tab) so we refresh on every
  // activation rather than serving the connectedCallback snapshot.
  if (tab === "settings" && shouldLoad) {
    this._loadApprovalGrants?.();
    this._loadMcpTokens?.();
  }

  // Handle "Create in Chat" from dashboard card
  const params = new URLSearchParams(window.location.search);
  const newAuto = params.get("new_automation");
  if (newAuto) {
    if (this.hass) {
      // hass is ready — create the chat immediately
      this._newAutomationChat(newAuto);
    } else {
      // First panel load — hass not set yet, defer until updated()
      this._pendingNewAutomation = newAuto;
    }
    const url = new URL(window.location);
    url.searchParams.delete("new_automation");
    window.history.replaceState({}, "", url);
  }

  // The home-suggestions notification links here: open the chat home, where
  // the suggestions are, rather than the last conversation. Auto-opening the
  // latest session stays off until then, or it could land after the new one.
  if (params.has("home_suggestions")) {
    this._openingChatHome = true;
    if (this.hass) this._openChatHome();
    else this._pendingChatHome = true;
    const url = new URL(window.location);
    url.searchParams.delete("home_suggestions");
    window.history.replaceState({}, "", url);
  }

  // A setup step handed out over MCP: the link opens a chat holding its card.
  const setupFlow = params.get("setup_flow");
  if (setupFlow) {
    this._openingChatHome = true;
    if (this.hass) this._openSetupFlow(setupFlow);
    else this._pendingSetupFlow = setupFlow;
    const url = new URL(window.location);
    url.searchParams.delete("setup_flow");
    window.history.replaceState({}, "", url);
  }

  // An agent's request for temporary browser-code access: the phone and HA
  // notifications link here, straight to the approval dialog.
  const fileAccess = params.get("file_access");
  if (fileAccess) {
    if (this.hass) this._openFileAccess(fileAccess);
    else this._pendingFileAccess = fileAccess;
    const url = new URL(window.location);
    url.searchParams.delete("file_access");
    window.history.replaceState({}, "", url);
  }

  // An AI app waiting for the owner's approval: the push links here.
  const mcpApproval = params.get("mcp_approval");
  if (mcpApproval) {
    if (this.hass) this._openMcpApproval(mcpApproval);
    else this._pendingMcpApproval = mcpApproval;
    const url = new URL(window.location);
    url.searchParams.delete("mcp_approval");
    window.history.replaceState({}, "", url);
  }
}

export async function _openSetupFlow(flowId) {
  try {
    const { session_id } = await this.hass.callWS({
      type: "selora_ai/integration_setup_open",
      flow_id: flowId,
      ...(this.hass.language ? { language: this.hass.language } : {}),
    });
    this._setActiveTab("chat");
    await this._openSession(session_id);
  } catch (err) {
    this._showToast?.(err?.message || String(err), "error");
  } finally {
    this._openingChatHome = false;
  }
}

// -------------------------------------------------------------------------
// Data loaders
// -------------------------------------------------------------------------

export async function _openChatHome() {
  // The chat home always opens on the top suggestions.
  this._homeSuggestionPage = 0;
  this._homeSuggestionsTurned = false;
  try {
    await this._newSession();
  } finally {
    this._openingChatHome = false;
  }
}

export async function _loadSessions() {
  // Only for the chat home, where they show: each read scans the whole
  // registry, and the sessions reload after every turn. Returning there
  // reloads them, so a suggestion acted on in chat drops out.
  if (!this._messages?.length) loadHomeSuggestions(this);
  try {
    const sessions = await this.hass.callWS({
      type: "selora_ai/get_sessions",
    });
    this._sessions = sessions || [];
    // Auto-open the conversation that was open before a reload, else the
    // most recent one, if no active session and on chat tab. The stored one
    // is opened by id, not looked up in the list: a new chat has no messages
    // yet, so the list leaves it out and a reload would land on the latest.
    if (
      !this._activeSessionId &&
      !this._openingChatHome &&
      this._activeTab === "chat"
    ) {
      const stored = _readStoredSession();
      if (stored) await this._openSession(stored);
      if (!this._activeSessionId && this._sessions.length > 0) {
        await this._openSession(this._sessions[0].id);
      }
    }
  } catch (err) {
    console.error("Failed to load sessions", err);
  }
}

export async function _openSession(sessionId) {
  try {
    const session = await this.hass.callWS({
      type: "selora_ai/get_session",
      session_id: sessionId,
    });
    this._activeSessionId = session.id;
    this._guide = session.guide
      ? { ...session.guide, sessionId: session.id }
      : null;
    this._messages = session.messages || [];
    this._deviceDetail = null;
    this._deviceDetailLoading = false;
    this._newAutomationMode = false;
    resetProposalDiffState(this);
    // Restore in-flight OR interrupted background turns that the
    // backend hasn't persisted. session.messages only contains pairs
    // that reached ``done``, so anything still streaming (or that
    // stalled / errored / disconnected while the user was looking at
    // another conversation) is missing from the server snapshot.
    //
    // Splice every matching entry's user + assistant bubbles back
    // onto _messages in the order they were sent. Re-attaching the
    // SAME object references means a still-live stream's token
    // mutations keep landing on bubbles the UI is now rendering, and
    // an interrupted bubble keeps its Retry affordance.
    //
    // Re-raise the busy flags only if a stream is genuinely still
    // running; interrupted entries leave the composer idle so the
    // user can retry. _loading is only true while the live stream
    // hasn't emitted its first token (no content yet).
    const sessionEntries = [...(this._streams || [])].filter(
      (e) =>
        e.sessionId === session.id &&
        (e.assistantMsg?._streaming || e.assistantMsg?._interrupted),
    );
    if (sessionEntries.length > 0) {
      const tail = [];
      for (const e of sessionEntries) {
        if (e.userMsg) tail.push(e.userMsg);
        tail.push(e.assistantMsg);
      }
      this._messages = [...this._messages, ...tail];
      const liveEntry = sessionEntries.find((e) => e.assistantMsg?._streaming);
      if (liveEntry) {
        this._loading = !liveEntry.assistantMsg.content;
        this._streaming = true;
      } else {
        this._loading = false;
        this._streaming = false;
      }
    } else {
      // Any in-flight turn from a previous session keeps streaming in
      // the background; its event handlers check session match before
      // touching these flags again, so resetting here is safe and
      // prevents the Stop button / disabled composer from carrying
      // over into this view.
      this._loading = false;
      this._streaming = false;
    }
    this._setActiveTab("chat");
    if (this.narrow) this._showSidebar = false;
  } catch (err) {
    console.error("Failed to open session", err);
  }
}

// Returns true when a fresh session was created server-side, false on failure.
// Callers that MUST target a brand-new conversation (e.g. _askInNewChat) check
// this and skip sending on failure, so a transient WS error can't append the
// message to whatever session was previously active.
// `guide` ({icon, title, subtitle, banner}) opens the conversation with a
// heading: a guide started from a home suggestion says what it sets up.
export async function _newSession({ guide } = {}) {
  try {
    const { session_id } = await this.hass.callWS({
      type: "selora_ai/new_session",
      ...(guide ? { guide } : {}),
    });
    this._activeSessionId = session_id;
    this._guide = guide ? { ...guide, sessionId: session_id } : null;
    // Clear any active sidebar search — a brand-new empty session has no
    // content to match, so a stale query would hide the conversation the
    // user just started.
    this._sessionSearch = "";
    this._messages = [];
    this._deviceDetail = null;
    this._deviceDetailLoading = false;
    this._newAutomationMode = false;
    resetProposalDiffState(this);
    this._loading = false;
    this._streaming = false;
    this._setActiveTab("chat");
    this._welcomeKey = (this._welcomeKey || 0) + 1;
    await this._loadSessions();
    if (this.narrow) this._showSidebar = false;
    return true;
  } catch (err) {
    console.error("Failed to create session", err);
    this._showToast(
      this._t(
        "session_toast_new_session_failed",
        "Failed to start a new conversation:",
      ) +
        " " +
        (err?.message || err),
      "error",
    );
    return false;
  }
}

// Opens a fresh chat session pre-tuned for "I want to create an
// automation" — sets a transient mode flag so the welcome copy and
// composer placeholder invite the user to describe what they want,
// while still benefiting from entity autocomplete. Cleared on send
// in _sendMessage.
export async function _startNewAutomationChat() {
  try {
    const { session_id } = await this.hass.callWS({
      type: "selora_ai/new_session",
    });
    this._activeSessionId = session_id;
    this._sessionSearch = "";
    this._messages = [];
    resetProposalDiffState(this);
    this._input = "";
    this._autocompleteSelections = [];
    this._newAutomationMode = true;
    this._welcomeKey = (this._welcomeKey || 0) + 1;
    this._setActiveTab("chat");
    if (this.narrow) this._showSidebar = false;
    this._loadSessions();

    // Focus the composer so the user can type immediately.
    this.requestUpdate();
    await this.updateComplete;
    const ta = this.shadowRoot?.querySelector(".composer-textarea");
    if (ta) ta.focus();
  } catch (err) {
    console.error("Failed to start new automation chat", err);
    this._showToast(
      this._t(
        "session_toast_new_automation_chat_failed",
        "Failed to start a new automation chat:",
      ) +
        " " +
        (err?.message || err),
      "error",
    );
  }
}

// Legacy deep-link path: `?new_automation=<name>` on the panel URL or
// the dashboard "Create in Chat" card. When a name is provided we
// pre-fill and auto-send so the existing entry point keeps working.
export async function _newAutomationChat(name) {
  if (!name || !name.trim()) return;
  const trimmed = name.trim();
  try {
    const { session_id } = await this.hass.callWS({
      type: "selora_ai/new_session",
    });
    await this.hass
      .callWS({
        type: "selora_ai/rename_session",
        session_id,
        title: trimmed,
      })
      .catch(() => {});

    // Switch to chat and fire the message immediately — the user
    // already validated their intent in the dialog, so a second
    // "press send" step is just friction. Set _input then call
    // _sendMessage synchronously: _sendMessage clears _input before
    // the next render, so the composer never paints the prefilled
    // text (avoids a flash of the prompt being cropped in the
    // single-line textarea).
    this._activeSessionId = session_id;
    this._sessionSearch = "";
    this._messages = [];
    resetProposalDiffState(this);
    this._input = `Create a new automation called "${trimmed}".`;
    this._setActiveTab("chat");
    if (this.narrow) this._showSidebar = false;

    // Load updated data in parallel with the streamed reply.
    this._loadAutomations();
    this._loadSessions();

    await this._sendMessage();
  } catch (err) {
    console.error("Failed to create automation chat session", err);
  }
}

// Companion to _startNewAutomationChat: ask the LLM to invent a
// concrete automation idea tailored to the user's home, then drop it
// into the composer so the user can tweak entities (with
// autocomplete) before sending. We deliberately stop short of
// auto-sending — an AI-conjured suggestion deserves a quick human
// glance, and editing it is the whole reason we sit in the composer
// instead of firing the chat outright.
export async function _suggestAutomationIdea() {
  if (this._suggestingAutomation) return;
  this._suggestingAutomation = true;
  try {
    const result = await this.hass.callWS({
      type: "selora_ai/chat",
      message:
        "Suggest one specific, useful automation for my smart home based on the devices I actually have. " +
        "Reply with ONE plain-English sentence describing the automation as an instruction I could send back to you — " +
        "something like 'Turn off the kitchen lights when nobody is in the kitchen for 10 minutes.' " +
        "Use the human-friendly device names only. " +
        "Do not include quotes, lists, explanations, YAML, or any [[entity:…]] / [[entities:…]] markers — just the instruction.",
      ...(this.hass?.language ? { language: this.hass.language } : {}),
    });
    // The LLM sometimes appends `[[entities:…]]` markers (it's been
    // prompted to use them in normal chat). Strip them so the user
    // sees a clean instruction in the composer — when they hit send,
    // the regular send path will re-attach markers for any entities
    // they confirmed via autocomplete.
    const suggestion = stripEntityMarkers(result?.response || "")
      .trim()
      .replace(/^["']|["']$/g, "")
      .replace(/\s+/g, " ");
    if (suggestion) {
      this._input = suggestion;
      // The render sizes the textarea to the suggestion
      // (fitComposerToValue); focus it once it is there.
      this.requestUpdate();
      await this.updateComplete;
      const ta = this.shadowRoot?.querySelector(".composer-textarea");
      if (ta) {
        ta.focus();
        ta.setSelectionRange(suggestion.length, suggestion.length);
      }
    } else {
      this._showToast(
        this._t(
          "session_toast_ai_no_suggestion",
          "AI didn't return a suggestion — try again.",
        ),
        "warning",
      );
    }
    // The /chat WS call spins up a throwaway session for the
    // one-shot prompt; clean it up so the sidebar doesn't fill with
    // empty stubs.
    if (result?.session_id && result.session_id !== this._activeSessionId) {
      this.hass
        .callWS({
          type: "selora_ai/delete_session",
          session_id: result.session_id,
        })
        .catch(() => {});
      this._loadSessions();
    }
  } catch (err) {
    console.error("Failed to suggest automation", err);
    this._showToast(
      this._t(
        "session_toast_suggest_failed",
        "Failed to generate a suggestion — check LLM config.",
      ),
      "error",
    );
  } finally {
    this._suggestingAutomation = false;
  }
}

export function _deleteSession(sessionId, evt) {
  evt.stopPropagation();
  this._swipedSessionId = null;
  this._deleteConfirmSessionId = sessionId;
}

export function _onSessionTouchStart(e, id) {
  const touch = e.touches[0];
  this._touchStartX = touch.clientX;
  this._touchStartY = touch.clientY;
  this._touchSessionId = id;
  this._touchSwiping = false;
}

export function _onSessionTouchMove(e, id) {
  if (!this._touchStartX) return;
  const dx = this._touchStartX - e.touches[0].clientX;
  const dy = Math.abs(e.touches[0].clientY - this._touchStartY);
  if (!this._touchSwiping && dy > 10 && dy > Math.abs(dx)) {
    this._touchStartX = null;
    return;
  }
  if (dx > 10) {
    this._touchSwiping = true;
    e.preventDefault();
    const el = e.currentTarget;
    el.parentElement.classList.add("reveal-delete");
    const clamped = Math.min(Math.max(dx, 0), 80);
    el.style.transform = `translateX(-${clamped}px)`;
    el.style.transition = "none";
  }
}

export function _onSessionTouchEnd(e, id) {
  if (!this._touchSwiping) {
    this._touchStartX = null;
    return;
  }
  e.preventDefault();
  const el = e.currentTarget;
  el.style.transition = "";
  el.style.transform = "";
  const dx = this._touchStartX - e.changedTouches[0].clientX;
  this._touchStartX = null;
  this._touchSwiping = false;
  if (dx > 40) {
    this._swipedSessionId = this._swipedSessionId === id ? null : id;
  } else {
    this._swipedSessionId =
      this._swipedSessionId === id ? null : this._swipedSessionId;
  }
}

export async function _confirmDeleteSession() {
  const sessionId = this._deleteConfirmSessionId;
  if (!sessionId) return;
  this._deleteConfirmSessionId = null;
  try {
    await this.hass.callWS({
      type: "selora_ai/delete_session",
      session_id: sessionId,
    });
    _pruneStreamsForSession.call(this, sessionId);
    if (this._activeSessionId === sessionId) {
      this._activeSessionId = null;
      this._messages = [];
      resetProposalDiffState(this);
    }
    await this._loadSessions();
  } catch (err) {
    console.error("Failed to delete session", err);
  }
}

// Cancel any live subscription for a deleted session and drop its
// entries from _streams. Without this, an interrupted or still-
// streaming background turn would survive the delete: _openSession
// for the now-deleted id couldn't re-render it (no such session) but
// the entry would keep consuming memory, and a still-live stream
// would keep emitting events nothing in the UI listens for.
function _pruneStreamsForSession(sessionId) {
  if (!this._streams) return;
  for (const e of [...this._streams]) {
    if (e.sessionId !== sessionId) continue;
    try {
      e.teardown();
    } catch (_) {
      /* best-effort */
    }
    try {
      e.cancel();
    } catch (_) {
      /* best-effort */
    }
    this._streams.delete(e);
  }
}

export function _toggleSessionSelection(sessionId) {
  this._selectedSessionIds = {
    ...this._selectedSessionIds,
    [sessionId]: !this._selectedSessionIds[sessionId],
  };
}

export function _toggleSelectAllSessions() {
  const allSelected = this._sessions.every(
    (s) => this._selectedSessionIds[s.id],
  );
  if (allSelected) {
    this._selectedSessionIds = {};
  } else {
    const selected = {};
    this._sessions.forEach((s) => {
      selected[s.id] = true;
    });
    this._selectedSessionIds = selected;
  }
}

export function _requestBulkDeleteSessions() {
  const count = Object.values(this._selectedSessionIds).filter(Boolean).length;
  if (count === 0) return;
  this._deleteConfirmSessionId = "__bulk__";
}

export async function _confirmBulkDeleteSessions() {
  this._deleteConfirmSessionId = null;
  const ids = Object.entries(this._selectedSessionIds)
    .filter(([, v]) => v)
    .map(([id]) => id);
  for (const id of ids) {
    try {
      await this.hass.callWS({
        type: "selora_ai/delete_session",
        session_id: id,
      });
      _pruneStreamsForSession.call(this, id);
      if (this._activeSessionId === id) {
        this._activeSessionId = null;
        this._messages = [];
        resetProposalDiffState(this);
      }
    } catch (err) {
      console.error("Failed to delete session", id, err);
    }
  }
  this._selectedSessionIds = {};
  this._selectChatsMode = false;
  await this._loadSessions();
}
