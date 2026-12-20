"""Search, install, update and remove community repositories, in-process.

Two backends hold them, and neither has a service API, only the websocket
commands its own panel sends:

* **the Marketplace**, built into Home Assistant core (``marketplace/*``), and
* **HACS**, the custom integration it grew from (``hacs/*``), on older cores.

Selora runs inside Home Assistant, so it calls the handlers registered for
those commands directly, with a stand-in connection that collects the reply —
the same command table ``helpers.registered_storage_collection`` reads. That is
the panel's protocol, the most stable surface either has, rather than private
Python objects; the commands' schemas still validate every message. Which
backend answers is decided per call by which commands are registered, the
Marketplace first.

* **Only the operations in ``_BACKENDS``.** This is not a generic websocket
  client: an MCP tool picks an operation, never a command name.
* **Installs run as the person asking.** The Marketplace refuses installs from
  a user who has not accepted its first-run warning. That consent is theirs to
  give in the Marketplace, never recorded on their behalf: the caller passes
  the Home Assistant user who pressed the button (or the MCP caller's), and a
  refusal carries :data:`WARNING_NOT_ACCEPTED` so the caller can send them there.
* **Risk by category.** A card or theme is JavaScript/CSS from GitHub that runs
  in every browser — confirmed like an external dashboard resource. An
  integration (or AppDaemon app, python_script) is Python that runs inside
  Home Assistant with full access once it is restarted, and adding a custom
  repository trusts an arbitrary GitHub repo — confirmed with that said
  plainly. Removing runs at once, like other removals over MCP.
* **Everything returned from GitHub is untrusted text** — names, descriptions,
  topics — and is sanitized on the way out.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

from homeassistant.core import Context

from .helpers import CALLER_ID, sanitize_untrusted_text

if TYPE_CHECKING:
    from homeassistant.auth.models import User
    from homeassistant.core import HomeAssistant

Operation = Literal["list", "info", "download", "remove", "add"]


@dataclass(frozen=True)
class _Backend:
    name: str
    commands: dict[Operation, str]


_MARKETPLACE: Final = _Backend(
    "the Marketplace",
    {
        "list": "marketplace/repositories/list",
        "info": "marketplace/repository/info",
        "download": "marketplace/repository/install",
        "remove": "marketplace/repository/uninstall",
        "add": "marketplace/repositories/add",
    },
)
_HACS: Final = _Backend(
    "HACS",
    {
        "list": "hacs/repositories/list",
        "info": "hacs/repository/info",
        "download": "hacs/repository/download",
        "remove": "hacs/repository/remove",
        "add": "hacs/repositories/add",
    },
)
_BACKENDS: Final = (_MARKETPLACE, _HACS)

# A download fetches a release from GitHub; info can refresh one first.
_TIMEOUTS: Final[dict[Operation, float]] = {
    "list": 30.0,
    "info": 60.0,
    "download": 180.0,
    "remove": 60.0,
    "add": 120.0,
}

# Only these run as a person: the Marketplace checks their warning acceptance.
_AS_PERSON: Final[frozenset[Operation]] = frozenset({"download", "add"})

FRONTEND_CATEGORIES: Final = frozenset({"plugin", "theme"})
CATEGORIES: Final = ("integration", "plugin", "theme", "appdaemon", "python_script", "template")
_MAX_RESULTS: Final = 25

# The Marketplace's code for a user who has not accepted its first-run warning.
WARNING_NOT_ACCEPTED: Final = "warning_not_accepted"


class HacsError(Exception):
    """The Marketplace (or HACS) is missing, refused a command, or did not answer.

    ``code`` is the backend's error code when it refused one, e.g.
    :data:`WARNING_NOT_ACCEPTED`.
    """

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class _AdminUser:
    """The caller the backend sees when no person is known."""

    id = "selora_ai_mcp"
    is_admin = True
    is_owner = False
    name = "Selora AI"


class _InProcessConnection:
    """Just enough of ``ActiveConnection`` for a handler to reply to.

    Handlers answer with ``send_message(result_message(...))`` or
    ``send_error``; ``async_response`` reports an exception through
    ``async_handle_exception``. Each settles the one future the caller awaits.
    """

    def __init__(self, reply: asyncio.Future[Any], user: User | _AdminUser) -> None:
        self.user = user
        self._reply = reply

    def context(self, msg: dict[str, Any]) -> Context:
        return Context(user_id=None)

    def send_message(self, message: Any) -> None:
        if self._reply.done() or not isinstance(message, dict):
            return
        if message.get("success", True):
            self._reply.set_result(message.get("result"))
        else:
            error = message.get("error") or {}
            self._reply.set_exception(
                HacsError(
                    str(error.get("message") or "The request was refused."),
                    str(error.get("code") or "") or None,
                )
            )

    def send_result(self, msg_id: int, result: Any | None = None) -> None:
        if not self._reply.done():
            self._reply.set_result(result)

    def send_error(self, msg_id: int, code: str, message: str, *args: Any, **kwargs: Any) -> None:
        if not self._reply.done():
            self._reply.set_exception(HacsError(message, code))

    def async_handle_exception(self, msg: dict[str, Any], err: Exception) -> None:
        if not self._reply.done():
            self._reply.set_exception(HacsError(f"The request failed: {err}"))


def _registered(hass: HomeAssistant) -> dict[str, Any]:
    from homeassistant.components.websocket_api import (  # noqa: PLC0415
        DOMAIN as WEBSOCKET_DOMAIN,
    )

    handlers = hass.data.get(WEBSOCKET_DOMAIN)
    return handlers if isinstance(handlers, dict) else {}


def _backend(hass: HomeAssistant) -> _Backend:
    handlers = _registered(hass)
    for backend in _BACKENDS:
        if backend.commands["list"] in handlers:
            return backend
    raise HacsError(
        "Neither the Marketplace nor HACS is loaded, so community cards, themes and "
        "integrations cannot be managed from here."
    )


def _schema_errors() -> tuple[type[Exception], ...]:
    """What a command's schema raises: voluptuous, or probatio on newer cores."""
    import voluptuous as vol  # noqa: PLC0415

    try:
        import probatio  # noqa: PLC0415
    except ImportError:
        return (vol.Invalid,)
    return (vol.Invalid, probatio.Invalid)


async def _acting_user(hass: HomeAssistant, user_id: str | None) -> User | _AdminUser:
    """The Home Assistant user a request runs as: ``user_id``, else the MCP
    caller, else the stand-in (whom the Marketplace never lets install)."""
    for candidate in (user_id, CALLER_ID.get()):
        if candidate and (user := await hass.auth.async_get_user(candidate)) is not None:
            return user
    return _AdminUser()


async def _call(
    hass: HomeAssistant, operation: Operation, *, user_id: str | None = None, **fields: Any
) -> Any:
    """Send one allowlisted operation to the loaded backend and wait for its reply."""
    if operation not in _TIMEOUTS:
        raise HacsError(f"{operation} is not an operation Selora sends.")
    backend = _backend(hass)
    command = backend.commands[operation]
    registered = _registered(hass).get(command)
    if not registered:
        raise HacsError(f"{backend.name} does not offer that operation here.")
    handler, schema = registered
    msg: dict[str, Any] = {"id": 1, "type": command, **fields}
    if schema is not None:
        try:
            msg = schema(msg)
        except _schema_errors() as exc:
            raise HacsError(f"{backend.name} would refuse that request: {exc}") from exc
    user = await _acting_user(hass, user_id) if operation in _AS_PERSON else _AdminUser()
    reply: asyncio.Future[Any] = hass.loop.create_future()
    handler(hass, _InProcessConnection(reply, user), msg)
    try:
        return await asyncio.wait_for(reply, _TIMEOUTS[operation])
    except TimeoutError as exc:
        raise HacsError(f"{backend.name} did not answer {command} in time.") from exc


def _clean(text: Any, limit: int = 300) -> str:
    return sanitize_untrusted_text(str(text or ""), limit)


def _summary(repo: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(repo.get("id") or ""),
        "full_name": _clean(repo.get("full_name"), 120),
        "name": _clean(repo.get("name"), 120),
        "category": str(repo.get("category") or ""),
        "description": _clean(repo.get("description")),
        "installed": bool(repo.get("installed")),
        **(
            {"installed_version": _clean(repo.get("installed_version"), 40)}
            if repo.get("installed")
            else {}
        ),
        "available_version": _clean(repo.get("available_version"), 40),
        "pending_upgrade": bool(repo.get("pending_upgrade")),
        "stars": int(repo.get("stars") or 0),
        "custom": bool(repo.get("custom")),
    }


async def _all_repositories(hass: HomeAssistant, category: str | None) -> list[dict[str, Any]]:
    fields = {"categories": [category]} if category else {}
    result = await _call(hass, "list", **fields)
    return [r for r in result or [] if isinstance(r, dict)]


async def _resolve(hass: HomeAssistant, ref: str) -> dict[str, Any]:
    """The repository named by id or ``owner/repo`` (case-insensitive)."""
    ref = str(ref or "").strip()
    if not ref:
        raise HacsError("Name the repository by its id or owner/repo, from a search.")
    for repo in await _all_repositories(hass, None):
        if str(repo.get("id")) == ref or str(repo.get("full_name") or "").lower() == ref.lower():
            return repo
    raise HacsError(
        f"{_backend(hass).name} knows no repository '{_clean(ref, 120)}'. Search for it, "
        "or add it as a custom repository first."
    )


async def async_find_repository(hass: HomeAssistant, ref: str) -> dict[str, Any]:
    """The repository named by id or ``owner/repo``, for a caller that must
    check what it is before installing it (a recipe pinning an integration).

    Raises :class:`HacsError` when no backend is loaded or it does not know
    the repository. ``domain`` is the integration domain read from the
    repository's manifest; empty for other categories, or when none was reported.
    """
    repo = await _resolve(hass, ref)
    return {
        "id": str(repo.get("id") or ""),
        "full_name": _clean(repo.get("full_name"), 120),
        "category": str(repo.get("category") or ""),
        "domain": str(repo.get("domain") or ""),
        "installed": bool(repo.get("installed")),
        "installed_version": _clean(repo.get("installed_version"), 40),
    }


async def async_search(
    hass: HomeAssistant, query: str | None, category: str | None, installed_only: bool
) -> dict[str, Any]:
    """Repositories matching ``query``, installed ones first, then by stars."""
    if category and category not in CATEGORIES:
        return {"error": f"category must be one of {', '.join(CATEGORIES)}."}
    try:
        repos = await _all_repositories(hass, category)
    except HacsError as exc:
        return {"error": str(exc)}
    terms = [t for t in str(query or "").lower().split() if t]

    def _matches(repo: dict[str, Any]) -> bool:
        haystack = (
            " ".join(str(repo.get(k) or "") for k in ("full_name", "name", "description")).lower()
            + " "
            + " ".join(str(t) for t in repo.get("topics") or []).lower()
        )
        return all(t in haystack for t in terms)

    hits = [r for r in repos if _matches(r) and (not installed_only or r.get("installed"))]
    hits.sort(key=lambda r: (not r.get("installed"), -int(r.get("stars") or 0)))
    result: dict[str, Any] = {"repositories": [_summary(r) for r in hits[:_MAX_RESULTS]]}
    if len(hits) > _MAX_RESULTS:
        result["omitted"] = len(hits) - _MAX_RESULTS
    return result


async def async_info(hass: HomeAssistant, ref: str) -> dict[str, Any]:
    """One repository's details, as the backend reports them."""
    try:
        repo = await _resolve(hass, ref)
        info = await _call(hass, "info", repository_id=str(repo["id"]))
    except HacsError as exc:
        return {"error": str(exc)}
    info = info if isinstance(info, dict) else {}
    releases = [_clean(r, 40) for r in (info.get("releases") or [])[:10]]
    return {
        **_summary({**repo, **info}),
        "authors": [_clean(a, 60) for a in (info.get("authors") or [])[:10]],
        "topics": [_clean(t, 40) for t in (info.get("topics") or [])[:20]],
        "releases": releases,
        "homeassistant": _clean(info.get("homeassistant"), 20),
    }


def _risk_note(category: str) -> str:
    if category in FRONTEND_CATEGORIES:
        return (
            "This installs third-party code from GitHub that every browser opening a "
            "dashboard will run."
        )
    return (
        "This installs third-party Python from GitHub that runs INSIDE Home Assistant "
        "with full access to the home once Home Assistant restarts."
    )


def _removal_note(category: str) -> str:
    """What uninstalling a repository of *category* takes away."""
    if category in FRONTEND_CATEGORIES:
        return (
            "This deletes its files; a dashboard card or theme that uses it stops "
            "showing until it is installed again."
        )
    return "This deletes its files; whatever it adds to Home Assistant goes after the next restart."


def _needs_confirmation(hass: HomeAssistant, confirmed: bool) -> bool:
    from .command_policy_options import resolve_command_policy_options  # noqa: PLC0415

    return not confirmed and resolve_command_policy_options(hass).approval_required


def _error(exc: HacsError, **extra: Any) -> dict[str, Any]:
    return {"error": str(exc), **({"code": exc.code} if exc.code else {}), **extra}


async def async_download(
    hass: HomeAssistant,
    ref: str,
    version: str | None,
    *,
    confirmed: bool,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Install a repository, or update it to ``version`` / its latest release,
    as ``user_id`` (else the MCP caller)."""
    try:
        repo = await _resolve(hass, ref)
    except HacsError as exc:
        return _error(exc)
    category = str(repo.get("category") or "")
    summary = _summary(repo)
    if _needs_confirmation(hass, confirmed):
        # `installed` stays the repository's real state (an update starts
        # from installed); requires_confirmation is what says nothing ran.
        return {
            **summary,
            "requires_confirmation": True,
            "reason": f"{_risk_note(category)} Ask the user; once they agree, call again "
            "with confirmed=true.",
        }
    fields: dict[str, Any] = {"repository": str(repo["id"])}
    if version:
        fields["version"] = str(version)
    try:
        await _call(hass, "download", user_id=user_id, **fields)
    except HacsError as exc:
        return _error(exc, **summary)
    result: dict[str, Any] = {**summary, "installed": True}
    if category == "plugin":
        result["note"] = "It is registered as a dashboard resource; reload the browser to use it."
    elif category == "theme":
        result["note"] = "Select it under the user's profile, or set it with frontend.set_theme."
    else:
        result["note"] = (
            "Home Assistant must be restarted before it loads: call selora_restart_home_assistant."
        )
    return result


async def async_remove(hass: HomeAssistant, ref: str, *, confirmed: bool) -> dict[str, Any]:
    """Uninstall a repository's files (the backend keeps knowing the repository)."""
    try:
        repo = await _resolve(hass, ref)
        if not repo.get("installed"):
            return {"error": f"{_clean(repo.get('full_name'), 120)} is not installed."}
        category = str(repo.get("category") or "")
        if _needs_confirmation(hass, confirmed):
            return {
                **_summary(repo),
                "requires_confirmation": True,
                "note": _removal_note(category),
                "reason": "Ask the user; once they agree, call again with confirmed=true.",
            }
        await _call(hass, "remove", repository=str(repo["id"]))
    except HacsError as exc:
        return _error(exc)
    result: dict[str, Any] = {"removed": True, **_summary({**repo, "installed": False})}
    if category not in FRONTEND_CATEGORIES:
        result["note"] = "Restart Home Assistant to unload it."
    return result


async def async_add_repository(
    hass: HomeAssistant, repository: str, category: str, *, confirmed: bool
) -> dict[str, Any]:
    """Add a custom GitHub repository so it can be installed."""
    repository = str(repository or "").strip()
    if (
        repository.count("/") != 1
        or not all(repository.split("/"))
        or any(c.isspace() for c in repository)
    ):
        return {"error": "repository must be 'owner/repo', e.g. 'thomasloven/lovelace-card-mod'."}
    if category not in CATEGORIES:
        return {"error": f"category must be one of {', '.join(CATEGORIES)}."}
    if _needs_confirmation(hass, confirmed):
        return {
            "added": False,
            "requires_confirmation": True,
            "repository": _clean(repository, 120),
            "reason": (
                "A custom repository is not reviewed: it trusts whoever controls "
                f"{_clean(repository, 120)} on GitHub, and installing from it later is "
                "another confirmation. Ask the user; once they agree, call again with "
                "confirmed=true."
            ),
        }
    try:
        await _call(hass, "add", repository=repository, category=category)
    except HacsError as exc:
        return _error(exc)
    return {"added": True, "repository": _clean(repository, 120), "category": category}
