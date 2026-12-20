# Files over MCP

`selora_list_files` / `selora_read_file` / `selora_write_file` /
`selora_delete_file` (`config_files.py`, handlers in `mcp_server/files.py`) reach
the files no API stores: `www/` (served at `/local/`), `themes/`,
`custom_templates/`, `dashboards/`, and `blueprints/` read-only. Modelled on
ha-mcp's file tools. All four are admin-only.

- **Configuration YAML is not reachable here.** `configuration.yaml` and
  packages belong to `config_yaml` (`config-yaml.md`), whose allowlist,
  preview and configuration check a raw write would bypass.
- **Paths are plain segments**, checked before joining (`_SEGMENT_RE`: no `..`,
  no leading dot, max depth), no segment may be a symlink, the resolved path
  must stay in its folder, and `secrets.yaml` / `.storage` never resolve. The
  symlink check runs again inside each file operation, right before the open or
  replace; a folder swapped for a link in between is caught. The race is
  narrowed, not closed — closing it means descriptor-relative traversal, and
  swapping a folder needs write access to the config folder, which already
  reaches `configuration.yaml`.
- **Browser code is never written to `www/`** (`.js`, `.mjs`, `.html`,
  `.svg` …, and `.css` — registered as a `css` resource it styles every page,
  and `url()` lookups can carry what it reads off the page). Registered as a
  dashboard resource it runs in every admin's browser with their session, and
  a `confirmed` flag would not guard it: the agent that writes the file sets
  the flag too. The one exception is a grant a person gave this MCP client
  for one `www/` subfolder (`file-access.md`). `selora_add_dashboard_resource` adds a `/local/` path because
  the file there came from HACS or the user, never from this tool.
  - **Decided by extension AND by the type the web server would serve**
    (`_is_browser_code`): `.xht`, `.xml`, `.xsl` render as documents that run
    script in Home Assistant's origin, and a hand-kept list missed them.
- **Text only, 1 MB per write.** Reads go by BYTE offset and read only the
  chunk (decoding the whole file per page made paging quadratic); an
  incremental decoder stops short of a split character, so `next_offset` is
  always on a character boundary.
- **Only a listing names a root folder.** A write to `www` while the folder is
  missing would create a FILE there and block every `/local/` file after it.
- **A delete previews first** (`requires_confirmation`, with the file's size,
  line count and `fingerprint`, a hash of its contents) and runs on
  `confirmed=true`, like every removal over MCP, so a form or phone approval
  covers it. The confirmed call must bring the preview's fingerprint (without
  it, it is previewed again), and a file edited since it was shown is kept:
  size and lines alone let a same-length edit through.
- **Replacing needs `overwrite: true`; replace and delete back up first**
  (`.selora_ai/file_backups/`, last 5 per file). New files are 0644 — the web
  server and HA read them.
- **The write machinery is `fs_safety.py`**, shared with `config_yaml`:
  exclusive creation, `mkstemp` + compare-then-`os.replace`, exact-byte reads,
  "missing" kept distinct from "empty", symlink-free backup folders (created
  tolerating a concurrent creator, then checked to be real directories), and backup
  names percent-encoded from the path (`a__b` and `a/b` must not share a
  history — pruning one deleted the other's backups). A file's backups are
  matched by EXACT name, never by glob: `a.*.bak` also matches `a.txt`'s.
- **Backups are reached only through the file they belong to.** `backups=true`
  lists them, `backup` reads one, and `from_backup` writes one back. That
  write is an ordinary write: browser code is refused, and replacing a file
  needs `overwrite`. A reference that is not one of that
  file's own listed backups is refused (`fs_safety.backup_path`), so a
  backup reference reaches nothing else.
