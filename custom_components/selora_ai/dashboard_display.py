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
  from the recipe install records (``owned_dashboard.display``). Any
  signed-in person may ask: a wall tablet is rarely an administrator,
  and the answer is only dashboard paths and these settings.
"""

from __future__ import annotations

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


async def async_display_settings(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """``{url_path: settings}`` for every installed recipe dashboard that
    asks the helper for something."""
    from .recipes.store import get_install_store  # noqa: PLC0415

    out: dict[str, dict[str, Any]] = {}
    for record in await get_install_store(hass).async_list():
        owned = record.owned_dashboard or {}
        url_path, display = owned.get("url_path"), owned.get("display")
        if url_path and isinstance(display, dict) and any(display.values()):
            out[str(url_path)] = dict(display)
    return out


@websocket_api.async_response
@decorators.websocket_command({vol.Required("type"): "selora_ai/dashboards/display"})
async def _ws_display(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    connection.send_result(
        msg["id"],
        {"dashboards": await async_display_settings(hass), "fonts_url": FONTS_URL_BASE},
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
