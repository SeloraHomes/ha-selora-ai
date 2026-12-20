# The compact MCP tool catalog

`tools/list` gives every tool's schema, about 44k tokens. Claude defers tools it
is not using, so that costs it nothing; a small model, an app that caps its tool
count or one that inlines every schema pays it each turn and chooses worse among
so many. A client connecting to `…/api/selora_ai/mcp?tools=compact`
(`mcp_server/catalog.py`, shown under the MCP URL in Settings) gets about 3k:

- **`PINNED`**: the tools most turns need, in full, so the common path takes no
  search. Keep it short; each one is paid on every turn.
- **`selora_search_tools`**: BM25 over description and parameters, plus a boost
  for a word in the tool's name (a long description otherwise buries the tool
  whose name says exactly what was asked). A hit is a summary, a one-line
  parameter list and `call_with`; naming tools in `tools` returns their full
  schema. It only ever sees the credential's own tools.
- **Three proxies**, `selora_call_{read,write,delete}_tool`, one per kind of
  effect, so a client's permission policy still tells a read from a removal
  (`lane()`: read by `is_read_tool`, delete by a `delete_`/`remove_` name).
  A proxy runs only its own lane and is listed only when the credential has a
  tool in it.

Rules:

- **A proxy is unwrapped where the request comes in** (`http.py`, after the
  2026-07-28 header check, which names the proxy), so the timeout, admission,
  phone approval and the form all see the real tool and arguments. A form's
  retry carries the same envelope and unwraps to the same call, so its signed
  state still matches.
- **Every tool stays callable by name** on either address, and the search tool
  and proxies on both, so a client holding an old list keeps working.
- **Off by default**, as in ha-mcp: an app with its own tool search does better
  with the full list. The address carries the choice, not the credential, so
  one token serves both kinds of app.
- **A new search miss becomes a case** in `test_search_ranks_the_tool_a_person_means_near_the_top`
  before the scoring or `_SYNONYMS` changes.
