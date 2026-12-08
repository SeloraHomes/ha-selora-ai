"""The dashboard helper: how a recipe's dashboard shows in the browser.

A dashboard recipe declares in ``dashboard.uses`` that its dashboard is a
full screen display (Home Assistant's sidebar and toolbar hidden), keeps
the screen on, brings a wandering browser back after some idle minutes,
and which bundled fonts its card uses. The integration does all of it,
so no card carries its own copy and a fix reaches every dashboard:

- ``frontend/selora-dashboards.js`` (built from
  ``frontend/src/dashboards/``) is added to every Home Assistant page
  with ``frontend.add_extra_js_url``. It does nothing until the browser
  is on a dashboard that asked for something.
- It learns which ones from ``selora_ai/dashboards/display``, answered
  from the recipe install records (``owned_dashboard.display``): every
  recipe dashboard, with its recipe, since the helper also adds a link
  back to the recipe for administrators. Any signed-in person may ask: a
  wall tablet is rarely an administrator, and the answer is only
  dashboard paths, recipe names and these settings.
- Its few words come in the asker's language from the integration's own
  translations, so the helper ships no locale data of its own.
"""

from __future__ import annotations

from functools import lru_cache
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import decorators
import voluptuous as vol

from .const import DOMAIN
from .fonts import FONTS_URL_BASE

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

HELPER_FILE = Path(__file__).parent / "frontend" / "selora-dashboards.js"
HELPER_URL = f"/api/{DOMAIN}/selora-dashboards.js"
TRANSLATIONS_DIR = Path(__file__).parent / "translations"

# The helper's words, as ``common`` keys of the translations.
HELPER_STRINGS = (
    "dashboard_helper_full_screen",
    "dashboard_helper_show_menus",
    "dashboard_helper_recipe_link",
    "dashboard_helper_change",
)
_NO_DISPLAY = {"fullscreen": False, "keep_awake": False, "return_after": 0, "fonts": []}


async def async_display_settings(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """``{url_path: settings}`` for every installed recipe dashboard: what
    it asks the helper for, and the recipe it belongs to."""
    from .recipes.store import get_install_store  # noqa: PLC0415

    out: dict[str, dict[str, Any]] = {}
    for record in await get_install_store(hass).async_list():
        owned = record.owned_dashboard or {}
        url_path, display = owned.get("url_path"), owned.get("display")
        if not url_path:
            continue
        out[str(url_path)] = {
            **_NO_DISPLAY,
            **(display if isinstance(display, dict) else {}),
            "slug": record.slug,
            "title": record.title,
        }
    return out


@lru_cache(maxsize=16)
def _common(language: str) -> dict[str, str]:
    """The ``common`` strings of one translation file (blocking, cached)."""
    try:
        data = json.loads((TRANSLATIONS_DIR / f"{language}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    common = data.get("common") if isinstance(data, dict) else None
    return common if isinstance(common, dict) else {}


@lru_cache(maxsize=1)
def _languages() -> frozenset[str]:
    return frozenset(p.stem for p in TRANSLATIONS_DIR.glob("*.json"))


def helper_strings(language: str | None) -> dict[str, str]:
    """The helper's words in ``language`` (``pt-BR`` falls back to ``pt``,
    anything else to English). Blocking: run in the executor. Only
    language codes with a translation file are read."""
    known = _languages()
    tried = [language or "", (language or "").split("-")[0], "en"]
    files = [_common(code) for code in dict.fromkeys(tried) if code in known]
    out: dict[str, str] = {}
    for key in HELPER_STRINGS:
        out[key] = next((f[key] for f in files if isinstance(f.get(key), str)), "")
    return out


@websocket_api.async_response
@decorators.websocket_command(
    {
        vol.Required("type"): "selora_ai/dashboards/display",
        vol.Optional("language"): vol.All(str, vol.Length(max=16)),
    }
)
async def _ws_display(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    strings = await hass.async_add_executor_job(helper_strings, msg.get("language"))
    connection.send_result(
        msg["id"],
        {
            "dashboards": await async_display_settings(hass),
            "fonts_url": FONTS_URL_BASE,
            "strings": strings,
        },
    )


async def async_setup_dashboard_display(hass: HomeAssistant) -> None:
    """Serve the helper, add it to every page and answer it."""
    websocket_api.async_register_command(hass, _ws_display)
    try:
        mtime = await hass.async_add_executor_job(lambda: HELPER_FILE.stat().st_mtime)
    except OSError:
        _LOGGER.warning("Dashboard helper %s is missing; run the frontend build", HELPER_FILE)
        return

    from homeassistant.components import frontend  # noqa: PLC0415
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

    await hass.http.async_register_static_paths(
        [StaticPathConfig(HELPER_URL, str(HELPER_FILE), False)]
    )
    # The served file is not content-hashed, so its URL changes with it.
    try:
        frontend.add_extra_js_url(hass, f"{HELPER_URL}?v={int(mtime)}")
    except KeyError:
        _LOGGER.debug("Frontend not loaded: dashboard helper not added to its pages")
