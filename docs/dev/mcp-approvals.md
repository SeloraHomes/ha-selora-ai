# Approving risky MCP calls from a phone

An owner can choose kinds of action that an AI app may only do once they
approve it from a Home Assistant login (`mcp_approvals.py`, websocket in
`websocket/mcp_approvals.py`, panel in `panel/render-mcp-approvals.js`). Off by
default, as in ha-mcp: nobody is pinged until they opt in. The form in the app
(`mcp-confirmations.md`) is only as honest as the app; this is for owners who
don't want to rely on that.

- **Four kinds** (`category_of`): installing code (HACS, apps, blueprints,
  dashboard resources, `update.install`, which downloads a new version of an
  integration, app or firmware), unlocking and opening (unlocking or opening a
  lock, disarming an alarm, any cover service but closing and stopping on a
  garage door or gate — tilt and position can open one, and so can
  `homeassistant.turn_on`/`toggle`, which core maps to opening a cover; locking
  and arming make the home safer and are never asked), removing things (files
  and HACS downloads included), restarting. Only a
  call that would RUN is gated: a confirmed one, or any one once the owner turned
  confirmations off (`approval_required`), since those run unconfirmed. Previews
  and everyday changes never ping a phone. The phone replaces the confirmation
  a tool asks for, so what a tool runs without asking (a local or HACS dashboard
  resource, locking a door) is not gated even in a gated kind.
- **Checked in `_jsonrpc_dispatch`** on every confirmed `tools/call`, in both
  protocol eras, so no path to a tool skips it; a form's accept reaches the tool
  through it too. An app without forms gets `requires_phone_approval` and calls
  again once approved; an app with forms gets a form that only goes on or
  cancels (no tick: the phone is the approval).
- **Only a login session decides or changes the kinds.** `decide` and `set` are
  admin-only and refuse a long-lived token (`login_session_required`), as file
  access does: an agent holding the owner's token could otherwise approve its
  own request or switch this off.
- **One approval covers that kind from that app for `GRANT_MINUTES` (10)**,
  bound to the credential (`CallerCredential.key`), so a burst of related
  removals is one tap. Turning a kind off drops its grants.
- **A refusal holds** until the request would have lapsed: asking again is
  answered "not allowed" without buzzing the phones. At most 6 requests per
  credential an hour; a pending one is returned, not re-sent.
- **Notifications** reuse file access's push (`admin_push.py`): every active
  admin's companion app plus a persistent notification, linking to
  `/selora-ai?mcp_approval=<id>`, cleared when answered or lapsed. Over MCP,
  `persistent_notification` calls on a `selora_mcp_approval*` id are refused.
- **A scene is what it sets** (`unsecured_by`, `unsecured_by_scenes`): one
  storing a lock as unlocked, an alarm as disarmed, or a garage door or gate
  as anything but fully closed (a stored position or tilt wins over its state,
  as core reproduces it) unlocks or opens it with no service naming it. So
  `scene.turn_on` (or `homeassistant.turn_on`), `scene.apply` and
  `selora_activate_scene` on such a scene are high risk, confirmed, and in
  the unlocking and opening kind. Only scenes Home Assistant stores can be
  read; an integration's scene keeps its contents on the device and counts
  as safe, since asking before every hub lighting preset would get in the way
  of ordinary use. A script, automation or button can do anything — those
  are confirmed as unknown reach, never in a kind. A garage door wired as a
  switch has no device class to tell it apart. The request names what the
  scene unlocks or opens after the scene, since that is what is being asked.
- **In memory.** Requests and grants end with a restart or reload (the next
  call asks again), and unloading takes their notifications down; only the
  chosen kinds are stored. An approval lasting minutes does not
  need to survive one, unlike file access, whose agent may restart on purpose.
- **An installer's support session is exempt**: the homeowner lent the hub to
  them as an admin, and the pushes would land on the homeowner's phone mid-install.
- **The request reads as Home Assistant names things** (`async_summarize`): the
  service by its own translated name ("Disarm alarm", not `alarm_disarm`), each
  target by its name and area from the registries, at most `_MAX_TARGETS` then
  "and N more"; devices and integrations by their names; a file, repository or
  URL as the app sent it. The exact call (`describe`) is folded under
  "Technical details". "Execute command (entity id: lock.front_door; service:
  lock.unlock)" was the whole dialog, and people approve what they can read.
  The phone notification reads the summary too (`readable`), so a service's
  `data` (an alarm code) never reaches a lock screen.
- **What the app sent stays a value, set apart as its request**: every
  string is escaped, and the summary names only what the call already
  targets, never why — that would be Selora vouching for it.
