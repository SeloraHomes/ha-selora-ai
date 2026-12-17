# MCP call limits

How many tool calls an MCP client may make, and run at once
(`mcp_server/http.py`, `mcp_server/admission.py`).

- **Never limit an authenticated client by IP.** Remote calls come through the
  Pangolin tunnel, so one address carries every app in the home. Before auth the
  MCP endpoint has only a per-IP flood guard (600 a minute) and the auth-failure
  limit. After auth, tool calls are limited per credential (120 a minute,
  `_credential_key`). That is the same key a grant binds to, so a client can't
  get more by renaming itself.
- **Concurrency is per app**: the credential plus the client's self-reported
  name (`clients.recall`). Each app gets 3 reads and 1 change in flight, under a
  cap of 8 shared by all apps. An app's queued calls wait in its own lane, never
  on a shared slot, so one agent can't starve another app or an installer's
  support session.
- **A refusal is a tool result** (`{"error", "retry_after"}`), never a 429. A
  model can read a tool result and wait; a 429 looks like a broken server.
  `initialize`, `ping` and `tools/list` are never limited per credential.
- **The wait for a slot isn't charged to the tool.** `_dispatch` moves the
  request deadline forward by the time spent queued. Otherwise a config YAML
  edit that queued would be cut off before its rollback.
- **Reads vs changes** is `access.is_read_tool`: `_READ_ONLY_TOOLS` plus
  `_ADMIN_READ_TOOLS`. An unknown tool counts as a change. A new admin-tier tool
  that only reads goes in `_ADMIN_READ_TOOLS`. `test_mcp_admission.py` refuses
  a `get_`/`list_`/`find_`/`search_`/`read_`/`check_` tool that isn't a read.
- One change at a time per app stops one agent's edits from racing each other.
  Two apps can still overwrite each other's edits; a read-version check on full
  replacements is the fix for that, not a tighter lane.
