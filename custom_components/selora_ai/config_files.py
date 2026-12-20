"""List, read, write and delete files under a few config subfolders, over MCP.

The files a dashboard or theme is made of that no API stores: images and card
files in ``www/`` (served at ``/local/``), theme files, Jinja macros in
``custom_templates/``, YAML dashboards, and blueprints (read-only — importing
one is ``blueprint/save``'s job). Modelled on ha-mcp's file tools.

* **Only these folders**, and only real ones: a path is plain segments
  (letters, digits, ``.``, ``_``, ``-``; no ``..``, no leading dot), checked
  before it is joined; no segment may be a symlink; the resolved path must
  stay in its folder; ``secrets.yaml`` and ``.storage`` never resolve.
* **Text only.** A file that is not UTF-8 is refused on read; writes are text.
* **A replacement needs ``overwrite: true``**, and the previous bytes go to a
  backup first. A delete backs up too. A file's backups are listed and read
  with the file's own path, and written back with ``from_backup`` — the same
  write, so the same confirmation.
* **Code a browser runs (and CSS it applies) is never written to ``www/``** on
  the agent's say-so. Registered as a dashboard resource, it runs in every
  admin's browser with their session. A ``confirmed`` flag would not stop it:
  the agent that writes the file sets the flag too. The exception is a grant a
  person gave this MCP client for one ``www/`` folder (``file_access``); each
  such write is checked (``code_findings``) and recorded for the person.
* Configuration YAML is ``config_yaml``'s: ``configuration.yaml`` and packages
  are not reachable here, so its allowlist and checks cannot be bypassed.
"""

from __future__ import annotations

from datetime import UTC, datetime
import functools
import hashlib
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Final

from . import fs_safety
from .code_findings import analyze, summarize
from .const import DOMAIN
from .helpers import CALLER_CREDENTIAL, sanitize_untrusted_text

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

READ_DIRS: Final = ("www", "themes", "custom_templates", "dashboards", "blueprints")
WRITE_DIRS: Final = ("www", "themes", "custom_templates", "dashboards")

# Served from www/ and executed, rendered as a document, or applied as a
# stylesheet by the browser. CSS counts: registered as a `css` resource it
# styles every page, and `url()` lookups can carry what it reads off the page.
_BROWSER_CODE: Final = frozenset(
    {
        ".js",
        ".mjs",
        ".cjs",
        ".html",
        ".htm",
        ".shtml",
        ".xhtml",
        ".xht",
        ".xml",
        ".xsl",
        ".xslt",
        ".svg",
        ".svgz",
        ".css",
    }
)
# And whatever else the web server would serve as a type browsers render or
# run — it picks the type from the extension, as `mimetypes` does.
_BROWSER_TYPES: Final = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "application/xml",
        "text/xml",
        "image/svg+xml",
        "text/javascript",
        "application/javascript",
        "text/css",
        "application/xslt+xml",
        "text/xsl",
    }
)


def _is_browser_code(name: str) -> bool:
    import mimetypes  # noqa: PLC0415

    suffix = name[name.rfind(".") :].lower() if "." in name else ""
    guessed, _ = mimetypes.guess_type(name)
    return suffix in _BROWSER_CODE or (guessed or "") in _BROWSER_TYPES


_SEGMENT_RE: Final = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
_MAX_DEPTH: Final = 8
_MAX_WRITE_BYTES: Final = 1_000_000
_READ_CHUNK_BYTES: Final = 12_000
_MAX_LISTED: Final = 500
_BACKUP_DIR: Final = ".selora_ai/file_backups"
_BACKUPS_KEPT: Final = 5
# Files the frontend and HA read: readable by the web server like any other.
_PUBLIC_FILE: Final = 0o644


class FileToolError(Exception):
    """A request this module refuses, with the reason to report."""


def _check_no_symlinks(config_dir: Path, rel: str) -> None:
    """Refuse a path any level of which is a symlink.

    A link inside the config folder passes a boundary check while aliasing
    something else (secrets.yaml, .storage). Checked when the path is resolved
    and AGAIN inside each file operation, right before the open or replace, so
    a folder swapped for a link in between is caught. That narrows the race to
    a few system calls without closing it — closing it means descriptor-relative
    traversal throughout. It is not a boundary worth that: swapping a folder for
    a link needs write access to the config folder, which already reaches
    configuration.yaml directly.
    """
    current = config_dir
    for part in rel.split("/"):
        current = current / part
        if current.is_symlink():
            raise FileToolError(f"{rel} goes through a symlink; use the real path.")


async def _async_resolve(
    hass: HomeAssistant, raw: str, *, write: bool, folder_ok: bool = False
) -> tuple[Path, str]:
    """:func:`_resolve` on the executor: the symlink and realpath checks hit the disk."""
    return await hass.async_add_executor_job(
        functools.partial(_resolve, hass, raw, write=write, folder_ok=folder_ok)
    )


def _resolve(
    hass: HomeAssistant, raw: str, *, write: bool, folder_ok: bool = False
) -> tuple[Path, str]:
    """``(path, normalized)`` for an allowed path, or FileToolError.

    Only a listing may name a root folder itself: a write to ``www`` while the
    folder does not exist yet would create a FILE there and block every
    ``/local/`` file after it.
    """
    config_dir = Path(hass.config.config_dir)
    rel = str(raw or "").strip().strip("/")
    parts = rel.split("/") if rel else []
    folders = WRITE_DIRS if write else READ_DIRS
    if not parts or parts[0] not in folders:
        raise FileToolError(
            f"Paths must start with one of: {', '.join(folders)}"
            + (" (blueprints are read-only)." if write else ".")
        )
    if len(parts) < 2 and not folder_ok:
        raise FileToolError(f"Name a file inside {parts[0]}/, e.g. {parts[0]}/example.txt.")
    if len(parts) > _MAX_DEPTH or not all(_SEGMENT_RE.fullmatch(p) for p in parts):
        raise FileToolError(
            "A path is plain names — letters, digits, '.', '_' and '-', no '..', none "
            "starting with a dot."
        )
    _check_no_symlinks(config_dir, rel)
    path = config_dir / rel
    resolved = Path(os.path.realpath(path))
    base = Path(os.path.realpath(config_dir / parts[0]))
    if resolved != base and not str(resolved).startswith(str(base) + os.sep):
        raise FileToolError("That path resolves outside its folder.")
    if resolved.name == "secrets.yaml" or ".storage" in resolved.parts:
        raise FileToolError("That file is not one this tool reads or writes.")
    return path, rel


async def async_list(hass: HomeAssistant, folder: str, pattern: str | None) -> dict[str, Any]:
    """Files and folders under ``folder`` (one level), optionally glob-filtered."""

    def _list(path: Path) -> list[dict[str, Any]]:
        _check_no_symlinks(Path(hass.config.config_dir), folder.strip().strip("/"))
        if not path.is_dir():
            raise FileToolError(f"{folder} is not a folder.")
        entries = []
        for child in sorted(path.iterdir()):
            if child.name.startswith(".") or child.is_symlink():
                continue
            if pattern and not child.match(pattern):
                continue
            stat = child.stat()
            entries.append(
                {
                    "name": child.name,
                    "type": "folder" if child.is_dir() else "file",
                    **({} if child.is_dir() else {"size": stat.st_size}),
                    "modified": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
                }
            )
        return entries

    try:
        path, rel = await _async_resolve(hass, folder, write=False, folder_ok=True)
        entries = await hass.async_add_executor_job(_list, path)
    except FileToolError as exc:
        return {"error": str(exc)}
    result: dict[str, Any] = {"folder": rel, "entries": entries[:_MAX_LISTED]}
    if len(entries) > _MAX_LISTED:
        result["omitted"] = len(entries) - _MAX_LISTED
    return result


def _read_chunk(
    config_dir: Path, path: Path, rel: str, offset: int, backup: str | None = None
) -> tuple[str, int, int]:
    """``(text, bytes consumed, file size)`` for one chunk from byte ``offset``.

    Reads only the chunk: decoding the whole file to slice 12 KB made paging
    through a large bundle quadratic. An incremental decoder stops short of a
    character the chunk boundary splits, so the next offset is always on a
    character boundary; one that is not is refused.
    """
    import codecs  # noqa: PLC0415

    _check_no_symlinks(config_dir, rel)
    if backup is not None:
        path = fs_safety.backup_path(config_dir, _BACKUP_DIR, rel, backup)
        if not path.exists():
            raise FileToolError(fs_safety.PRUNED.format(rel=rel))
    if path.is_dir():
        raise FileToolError(f"{rel} is a folder; list it instead.")
    if not path.exists():
        raise FileToolError(f"{rel} does not exist.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if offset > size:
            raise FileToolError(f"offset is past the end of {rel} ({size} bytes).")
        handle.seek(offset)
        raw = handle.read(_READ_CHUNK_BYTES)
    at_end = offset + len(raw) >= size
    decoder = codecs.getincrementaldecoder("utf-8")()
    text = decoder.decode(raw, final=at_end)
    pending = len(decoder.getstate()[0])
    return text, len(raw) - pending, size


async def async_read(
    hass: HomeAssistant,
    file: str,
    offset: int = 0,
    *,
    backups: bool = False,
    backup: str | None = None,
) -> dict[str, Any]:
    """A text file's content, one chunk at a time, by byte offset.

    ``backups`` lists the file's backups instead; ``backup`` reads one of them.
    """
    config_dir = Path(hass.config.config_dir)
    try:
        path, rel = await _async_resolve(hass, file, write=False)
        if backups:
            listed = await hass.async_add_executor_job(
                fs_safety.list_backups, config_dir, _BACKUP_DIR, rel
            )
            return {"file": rel, "backups": listed}
        text, consumed, size = await hass.async_add_executor_job(
            _read_chunk, config_dir, path, rel, max(0, int(offset or 0)), backup
        )
    except (FileToolError, fs_safety.UnsafePathError) as exc:
        return {"error": str(exc)}
    except FileNotFoundError:  # removed, or a backup pruned, between check and open
        return {"error": f"{rel} is gone; list it again."}
    except UnicodeDecodeError:
        return {
            "error": (
                f"{rel} is not UTF-8 text here — not a text file, or the offset is not on a "
                "character boundary (use the next_offset a previous read returned)."
            )
        }
    start = max(0, int(offset or 0))
    result: dict[str, Any] = {"file": rel, "size": size, "content": text}
    if backup is not None:
        result["backup"] = sanitize_untrusted_text(backup, 200)
    if start + consumed < size:
        result["next_offset"] = start + consumed
    return result


def _is_served_browser_code(rel: str) -> bool:
    return rel.startswith("www/") and _is_browser_code(rel)


def _is_precompressed(rel: str) -> bool:
    """A ``www/`` file the static server may send in place of its base name.

    aiohttp serves ``card.js.br`` for ``card.js`` to a browser that accepts
    brotli, typed from ``card.js``: what runs would be a file nobody reviewed.
    """
    import mimetypes  # noqa: PLC0415

    return rel.startswith("www/") and mimetypes.guess_type(rel)[1] is not None


def _access_manager(hass: HomeAssistant) -> Any:
    return hass.data.get(DOMAIN, {}).get("file_access")


def _browser_code_refusal(hass: HomeAssistant, rel: str) -> str:
    """Why a browser-code write was refused, and what this caller can do."""
    credential = CALLER_CREDENTIAL.get()
    manager = _access_manager(hass)
    if credential is None or manager is None:
        return (
            "This file is code a browser runs when it is loaded from /local/, so "
            "Selora does not write it. Install the card from HACS, or show the user "
            "the code to add themselves."
        )
    if pending := manager.pending_for(credential, rel):
        return (
            f"This file is code a browser runs. Access to {pending['folder']} was asked "
            "for and is waiting for the user: ask them to approve it from the "
            "notification or the Selora AI panel, then retry."
        )
    return (
        "This file is code a browser runs when it is loaded from /local/, so Selora "
        "does not write it on its own. Ask the user for temporary access with "
        "selora_request_file_access (folder: the www/ subfolder this file goes in), "
        "or install the card from HACS."
    )


async def async_write(
    hass: HomeAssistant,
    file: str,
    content: str | None,
    *,
    overwrite: bool = False,
    from_backup: str | None = None,
) -> dict[str, Any]:
    """Create a text file, or replace one with ``overwrite``, backing it up.

    ``from_backup`` writes one of the file's own backups back instead of
    ``content``: a deleted file is made again, a replaced one needs
    ``overwrite`` like any other replacement.
    """
    if from_backup is not None:
        if content is not None:
            return {"error": "Pass content or from_backup, not both."}
    elif not isinstance(content, str):
        return {"error": "content must be text."}
    elif len(content.encode("utf-8")) > _MAX_WRITE_BYTES:
        return {"error": f"content is over {_MAX_WRITE_BYTES // 1_000_000} MB."}
    try:
        path, rel = await _async_resolve(hass, file, write=True)
    except FileToolError as exc:
        return {"error": str(exc)}
    if _is_precompressed(rel):
        return {
            "written": False,
            "file": rel,
            "error": (
                "Compressed copies (.br, .gz) are not written to www/: a browser can "
                "be served one in place of the file it asked for. Write the plain file."
            ),
        }
    grant: dict[str, Any] | None = None
    if _is_served_browser_code(rel):
        manager = _access_manager(hass)
        grant = manager.grant_for(CALLER_CREDENTIAL.get(), rel) if manager else None
        if grant is None:
            return {"written": False, "file": rel, "error": _browser_code_refusal(hass, rel)}
        if not manager.has_room(grant, rel):
            return {
                "written": False,
                "file": rel,
                "error": (
                    "This access has recorded as many files as it can; ask for a new "
                    "access to write more."
                ),
            }

    config_dir = Path(hass.config.config_dir)

    def _write() -> dict[str, Any]:
        _check_no_symlinks(config_dir, rel)
        if path.is_dir():
            raise FileToolError(f"{rel} is a folder.")
        text = (
            fs_safety.read_backup(config_dir, _BACKUP_DIR, rel, from_backup)
            if from_backup is not None
            else content or ""
        )
        old = fs_safety.read_exact(path)
        if old is not None and not overwrite:
            raise FileToolError(f"{rel} exists. Pass overwrite=true to replace it.")
        saved = (
            fs_safety.backup(config_dir, _BACKUP_DIR, rel, old, _BACKUPS_KEPT)
            if old is not None
            else None
        )
        if not fs_safety.replace_if_unchanged(path, old, text, new_mode=_PUBLIC_FILE):
            raise FileToolError(f"{rel} changed while it was being written; nothing was written.")
        return {
            "created": old is None,
            "backup": saved,
            "size": len(encoded := text.encode("utf-8")),
            "sha256": hashlib.sha256(encoded).hexdigest() if grant is not None else None,
            "findings": analyze(text) if grant is not None else [],
        }

    try:
        outcome = await hass.async_add_executor_job(_write)
    except (FileToolError, fs_safety.UnsafePathError) as exc:
        return {"error": str(exc), "written": False}
    except UnicodeDecodeError:
        return {"error": f"{rel} is not a text file; it cannot be replaced here.", "written": False}
    result: dict[str, Any] = {
        "written": True,
        "file": rel,
        "size": outcome["size"],
        "created": outcome["created"],
    }
    if outcome["backup"]:
        result["backup"] = outcome["backup"]
    if rel.startswith("www/"):
        result["url"] = "/local/" + rel.removeprefix("www/")
    if grant is not None:
        findings = outcome["findings"]
        await _access_manager(hass).async_record_write(
            grant,
            rel,
            "created" if outcome["created"] else "replaced",
            outcome["size"],
            findings,
            sha256=outcome["sha256"],
        )
        result["review"] = {
            "summary": summarize(findings),
            "findings": findings,
            "note": (
                "The user sees these findings. Remove anything flagged that the card "
                "does not need — network calls, token reads, eval."
            ),
        }
        result["access_expires_at"] = grant["expires_at"]
    return result


def _content_fingerprint(text: str) -> str:
    """What a delete was shown: the file's exact contents, hashed."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def async_delete(
    hass: HomeAssistant, file: str, *, confirmed: bool, fingerprint: str | None = None
) -> dict[str, Any]:
    """Delete a text file, backing it up first; unconfirmed, say what would go.

    A confirmed delete needs *fingerprint*, the preview's: a file edited since it
    was shown is kept. With confirmations off, neither is needed.
    """
    from .command_policy_options import resolve_command_policy_options  # noqa: PLC0415

    try:
        path, rel = await _async_resolve(hass, file, write=True)
    except FileToolError as exc:
        return {"error": str(exc)}
    config_dir = Path(hass.config.config_dir)

    def _current() -> str:
        _check_no_symlinks(config_dir, rel)
        if path.is_dir():
            raise FileToolError(f"{rel} is a folder; only files are deleted here.")
        old = fs_safety.read_exact(path)
        if old is None:
            raise FileToolError(f"{rel} does not exist.")
        return old

    def _delete() -> str:
        old = _current()
        if fingerprint and _content_fingerprint(old) != fingerprint:
            raise FileToolError(
                f"{rel} has changed since it was shown; nothing was deleted. Preview again."
            )
        saved = fs_safety.backup(config_dir, _BACKUP_DIR, rel, old, _BACKUPS_KEPT)
        if not fs_safety.replace_if_unchanged(path, old, None):
            raise FileToolError(f"{rel} changed while it was being deleted; it was kept.")
        return saved

    # A yes is to the contents that were shown: without their fingerprint a
    # confirmed delete is previewed again, as an unconfirmed one is.
    preview = resolve_command_policy_options(hass).approval_required and not (
        confirmed and fingerprint
    )
    try:
        if preview:
            old = await hass.async_add_executor_job(_current)
        else:
            saved = await hass.async_add_executor_job(_delete)
    except (FileToolError, fs_safety.UnsafePathError) as exc:
        return {"error": str(exc)}
    except UnicodeDecodeError:
        return {"error": f"{rel} is not a text file; it cannot be deleted here."}
    if preview:
        return {
            "requires_confirmation": True,
            "file": sanitize_untrusted_text(rel, 200),
            "size_bytes": len(old.encode("utf-8")),
            "lines": old.count("\n") + (0 if old.endswith("\n") or not old else 1),
            "fingerprint": _content_fingerprint(old),
            "note": f"A copy is kept in {_BACKUP_DIR}/, so it can be written back.",
            "reason": (
                "Ask the user; once they agree, call again with confirmed=true and "
                "this fingerprint."
            ),
        }
    manager = _access_manager(hass)
    if (
        _is_served_browser_code(rel)
        and manager is not None
        and (grant := manager.grant_for(CALLER_CREDENTIAL.get(), rel))
    ):
        await manager.async_record_write(grant, rel, "deleted", 0, [])
    return {"deleted": True, "file": sanitize_untrusted_text(rel, 200), "backup": saved}
