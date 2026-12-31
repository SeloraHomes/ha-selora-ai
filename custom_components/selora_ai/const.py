"""Constants for the Selora AI integration."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

DOMAIN = "selora_ai"

# The Home Health sensor's unique id. Its entity id is NOT fixed: it follows the
# hub device's name when the entity was first registered ("Selora AI Hub" on
# older homes, "Selora AI" since), and the homeowner can rename it. Anything
# that needs the sensor looks it up by this.
HOME_HEALTH_UNIQUE_ID = "selora_ai_hub_home_health"

# ── Dispatcher Signals ───────────────────────────────────────────────
SIGNAL_DEVICES_UPDATED = f"{DOMAIN}_devices_updated"
SIGNAL_ACTIVITY_LOG = f"{DOMAIN}_activity_log"
SIGNAL_LLM_USAGE = f"{DOMAIN}_llm_usage"

# HA event fired for every LLM call, for audit / Logbook visibility.
EVENT_LLM_USAGE = f"{DOMAIN}_llm_usage"

# HA event fired when an LLM backend returns 429 (rate limit / quota).
# Payload: {"provider": str, "retry_after": int|None, "message": str}.
# The panel listens for this and surfaces a red-particle alert.
EVENT_LLM_QUOTA_EXCEEDED = f"{DOMAIN}_quota_exceeded"
# Default cool-down (seconds) used when the upstream response carries no
# Retry-After header. Long enough that users notice the alert; short
# enough that the next legitimate request clears it.
DEFAULT_QUOTA_BACKOFF_SECONDS = 60

# ── LLM Usage Sensors ────────────────────────────────────────────────

# ── Integration Discovery Database ──────────────────────────────────


class DiscoveryMethod(Enum):
    """How HA discovers this integration."""

    AUTO = "auto"  # SSDP / mDNS / USB — zero config
    CLOUD = "cloud"  # Requires account credentials
    MANUAL = "manual"  # User must provide host/IP
    PROTOCOL = "protocol"  # Protocol bridge (Zigbee, Z-Wave, Matter)


class IntegrationSource(Enum):
    """Where the integration comes from."""

    CORE = "core"  # Built into HA
    HACS = "hacs"  # Community store


class DeviceCategory(Enum):
    """Broad device categories for grouping."""

    LIGHTING = "lighting"
    TV = "tv"
    SPEAKER = "speaker"
    MEDIA = "media"
    APPLIANCE = "appliance"
    THERMOSTAT = "thermostat"
    CAMERA = "camera"
    SECURITY = "security"
    LOCK = "lock"
    VACUUM = "vacuum"
    CAR = "car"
    ENERGY = "energy"
    IOT = "iot"
    PROTOCOL = "protocol"
    IRRIGATION = "irrigation"
    MOWER = "mower"
    GAMING = "gaming"


@dataclass(frozen=True)
class IntegrationInfo:
    """Metadata about a known smart-home integration."""

    domain: str
    name: str
    category: DeviceCategory
    discovery: DiscoveryMethod
    source: IntegrationSource = IntegrationSource.CORE
    brands: tuple[str, ...] = ()
    notes: str = ""


# ~85 known integrations Selora AI can discover / recommend
KNOWN_INTEGRATIONS: dict[str, IntegrationInfo] = {
    i.domain: i
    for i in [
        # ── Lighting ──────────────────────────────────────────────────
        IntegrationInfo(
            "hue", "Philips Hue", DeviceCategory.LIGHTING, DiscoveryMethod.AUTO, brands=("Philips",)
        ),
        IntegrationInfo(
            "lifx", "LIFX", DeviceCategory.LIGHTING, DiscoveryMethod.AUTO, brands=("LIFX",)
        ),
        IntegrationInfo(
            "nanoleaf",
            "Nanoleaf",
            DeviceCategory.LIGHTING,
            DiscoveryMethod.AUTO,
            brands=("Nanoleaf",),
        ),
        IntegrationInfo(
            "wiz", "WiZ", DeviceCategory.LIGHTING, DiscoveryMethod.AUTO, brands=("WiZ", "Philips")
        ),
        IntegrationInfo(
            "tplink",
            "TP-Link Kasa/Tapo",
            DeviceCategory.LIGHTING,
            DiscoveryMethod.AUTO,
            brands=("TP-Link",),
        ),
        IntegrationInfo(
            "lutron_caseta",
            "Lutron Caseta",
            DeviceCategory.LIGHTING,
            DiscoveryMethod.AUTO,
            brands=("Lutron",),
        ),
        IntegrationInfo(
            "yeelight",
            "Yeelight",
            DeviceCategory.LIGHTING,
            DiscoveryMethod.AUTO,
            brands=("Yeelight", "Xiaomi"),
        ),
        IntegrationInfo(
            "elgato",
            "Elgato Key Light",
            DeviceCategory.LIGHTING,
            DiscoveryMethod.AUTO,
            brands=("Elgato",),
        ),
        IntegrationInfo(
            "twinkly", "Twinkly", DeviceCategory.LIGHTING, DiscoveryMethod.AUTO, brands=("Twinkly",)
        ),
        IntegrationInfo(
            "tradfri",
            "IKEA TRADFRI",
            DeviceCategory.LIGHTING,
            DiscoveryMethod.AUTO,
            brands=("IKEA",),
        ),
        IntegrationInfo(
            "cync", "GE Cync", DeviceCategory.LIGHTING, DiscoveryMethod.CLOUD, brands=("GE", "Cync")
        ),
        # ── TVs ───────────────────────────────────────────────────────
        IntegrationInfo(
            "samsungtv", "Samsung TV", DeviceCategory.TV, DiscoveryMethod.AUTO, brands=("Samsung",)
        ),
        IntegrationInfo(
            "webostv", "LG webOS TV", DeviceCategory.TV, DiscoveryMethod.AUTO, brands=("LG",)
        ),
        IntegrationInfo(
            "braviatv", "Sony Bravia TV", DeviceCategory.TV, DiscoveryMethod.AUTO, brands=("Sony",)
        ),
        IntegrationInfo("roku", "Roku", DeviceCategory.TV, DiscoveryMethod.AUTO, brands=("Roku",)),
        IntegrationInfo(
            "apple_tv", "Apple TV", DeviceCategory.TV, DiscoveryMethod.AUTO, brands=("Apple",)
        ),
        IntegrationInfo(
            "vizio", "Vizio SmartCast", DeviceCategory.TV, DiscoveryMethod.AUTO, brands=("Vizio",)
        ),
        IntegrationInfo(
            "androidtv_remote",
            "Android TV Remote",
            DeviceCategory.TV,
            DiscoveryMethod.AUTO,
            brands=("Google", "Sony", "Nvidia", "Xiaomi"),
        ),
        # ── Speakers / Media ──────────────────────────────────────────
        IntegrationInfo(
            "cast",
            "Google Cast / Chromecast",
            DeviceCategory.SPEAKER,
            DiscoveryMethod.AUTO,
            brands=("Google",),
        ),
        IntegrationInfo(
            "sonos", "Sonos", DeviceCategory.SPEAKER, DiscoveryMethod.AUTO, brands=("Sonos",)
        ),
        IntegrationInfo(
            "bang_olufsen",
            "Bang & Olufsen",
            DeviceCategory.SPEAKER,
            DiscoveryMethod.AUTO,
            brands=("Bang & Olufsen",),
        ),
        IntegrationInfo(
            "denonavr",
            "Denon AVR",
            DeviceCategory.SPEAKER,
            DiscoveryMethod.AUTO,
            brands=("Denon", "Marantz"),
        ),
        IntegrationInfo(
            "heos", "Denon HEOS", DeviceCategory.SPEAKER, DiscoveryMethod.AUTO, brands=("Denon",)
        ),
        IntegrationInfo(
            "yamaha_musiccast",
            "Yamaha MusicCast",
            DeviceCategory.SPEAKER,
            DiscoveryMethod.AUTO,
            brands=("Yamaha",),
        ),
        IntegrationInfo(
            "plex",
            "Plex Media Server",
            DeviceCategory.MEDIA,
            DiscoveryMethod.AUTO,
            brands=("Plex",),
        ),
        IntegrationInfo(
            "kodi", "Kodi", DeviceCategory.MEDIA, DiscoveryMethod.AUTO, brands=("Kodi",)
        ),
        IntegrationInfo(
            "harmony",
            "Logitech Harmony",
            DeviceCategory.MEDIA,
            DiscoveryMethod.AUTO,
            brands=("Logitech",),
        ),
        IntegrationInfo(
            "alexa_devices",
            "Alexa Media Player",
            DeviceCategory.SPEAKER,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Amazon",),
        ),
        IntegrationInfo(
            "dlna_dmr", "DLNA Media Renderer", DeviceCategory.MEDIA, DiscoveryMethod.AUTO
        ),
        IntegrationInfo(
            "spotify", "Spotify", DeviceCategory.MEDIA, DiscoveryMethod.CLOUD, brands=("Spotify",)
        ),
        IntegrationInfo(
            "music_assistant",
            "Music Assistant",
            DeviceCategory.MEDIA,
            DiscoveryMethod.AUTO,
            source=IntegrationSource.HACS,
        ),
        # ── Appliances ────────────────────────────────────────────────
        IntegrationInfo(
            "smartthings",
            "Samsung SmartThings",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            brands=("Samsung",),
        ),
        IntegrationInfo(
            "home_connect",
            "Home Connect (Bosch/Siemens)",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            brands=("Bosch", "Siemens"),
        ),
        IntegrationInfo(
            "miele", "Miele", DeviceCategory.APPLIANCE, DiscoveryMethod.CLOUD, brands=("Miele",)
        ),
        IntegrationInfo(
            "whirlpool",
            "Whirlpool",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            brands=("Whirlpool", "Maytag", "KitchenAid"),
        ),
        IntegrationInfo(
            "lg_thinq",
            "LG ThinQ",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("LG",),
        ),
        IntegrationInfo(
            "ge_home",
            "GE Home (SmartHQ)",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("GE",),
        ),
        IntegrationInfo(
            "dyson_local",
            "Dyson",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Dyson",),
        ),
        IntegrationInfo(
            "anova",
            "Anova Sous Vide",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            brands=("Anova",),
        ),
        IntegrationInfo(
            "meater",
            "MEATER Thermometer",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.CLOUD,
            brands=("MEATER",),
        ),
        IntegrationInfo(
            "switchbot",
            "SwitchBot",
            DeviceCategory.APPLIANCE,
            DiscoveryMethod.AUTO,
            brands=("SwitchBot",),
        ),
        # ── Thermostats / Climate ─────────────────────────────────────
        IntegrationInfo(
            "ecobee", "ecobee", DeviceCategory.THERMOSTAT, DiscoveryMethod.CLOUD, brands=("ecobee",)
        ),
        IntegrationInfo(
            "nest",
            "Google Nest",
            DeviceCategory.THERMOSTAT,
            DiscoveryMethod.CLOUD,
            brands=("Google", "Nest"),
        ),
        # ── Cameras / Security ────────────────────────────────────────
        IntegrationInfo(
            "ring",
            "Ring",
            DeviceCategory.SECURITY,
            DiscoveryMethod.CLOUD,
            brands=("Ring", "Amazon"),
        ),
        IntegrationInfo(
            "unifiprotect",
            "UniFi Protect",
            DeviceCategory.CAMERA,
            DiscoveryMethod.AUTO,
            brands=("Ubiquiti",),
        ),
        IntegrationInfo(
            "reolink", "Reolink", DeviceCategory.CAMERA, DiscoveryMethod.AUTO, brands=("Reolink",)
        ),
        IntegrationInfo(
            "blink",
            "Blink",
            DeviceCategory.SECURITY,
            DiscoveryMethod.CLOUD,
            brands=("Blink", "Amazon"),
        ),
        IntegrationInfo(
            "simplisafe",
            "SimpliSafe",
            DeviceCategory.SECURITY,
            DiscoveryMethod.CLOUD,
            brands=("SimpliSafe",),
        ),
        IntegrationInfo(
            "frigate",
            "Frigate NVR",
            DeviceCategory.CAMERA,
            DiscoveryMethod.MANUAL,
            source=IntegrationSource.HACS,
            brands=("Frigate",),
        ),
        IntegrationInfo(
            "eufy_security",
            "Eufy Security",
            DeviceCategory.SECURITY,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Eufy", "Anker"),
        ),
        # ── Locks ─────────────────────────────────────────────────────
        IntegrationInfo(
            "august",
            "August / Yale",
            DeviceCategory.LOCK,
            DiscoveryMethod.CLOUD,
            brands=("August", "Yale"),
        ),
        # ── Vacuums ───────────────────────────────────────────────────
        IntegrationInfo(
            "roomba",
            "iRobot Roomba",
            DeviceCategory.VACUUM,
            DiscoveryMethod.AUTO,
            brands=("iRobot",),
        ),
        IntegrationInfo(
            "roborock",
            "Roborock",
            DeviceCategory.VACUUM,
            DiscoveryMethod.CLOUD,
            brands=("Roborock",),
        ),
        IntegrationInfo(
            "sharkiq", "Shark IQ", DeviceCategory.VACUUM, DiscoveryMethod.CLOUD, brands=("Shark",)
        ),
        IntegrationInfo(
            "ecovacs",
            "Ecovacs Deebot",
            DeviceCategory.VACUUM,
            DiscoveryMethod.CLOUD,
            brands=("Ecovacs",),
        ),
        # ── Cars ──────────────────────────────────────────────────────
        IntegrationInfo(
            "tesla_fleet", "Tesla", DeviceCategory.CAR, DiscoveryMethod.CLOUD, brands=("Tesla",)
        ),
        IntegrationInfo(
            "bmw_connected_drive",
            "BMW Connected Drive",
            DeviceCategory.CAR,
            DiscoveryMethod.CLOUD,
            brands=("BMW",),
        ),
        IntegrationInfo(
            "volvo", "Volvo On Call", DeviceCategory.CAR, DiscoveryMethod.CLOUD, brands=("Volvo",)
        ),
        IntegrationInfo(
            "subaru",
            "Subaru STARLINK",
            DeviceCategory.CAR,
            DiscoveryMethod.CLOUD,
            brands=("Subaru",),
        ),
        IntegrationInfo(
            "mbapi2020",
            "Mercedes-Benz",
            DeviceCategory.CAR,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Mercedes-Benz",),
        ),
        IntegrationInfo(
            "fordpass",
            "Ford",
            DeviceCategory.CAR,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Ford",),
        ),
        IntegrationInfo(
            "kia_uvo",
            "Kia / Hyundai",
            DeviceCategory.CAR,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Kia", "Hyundai"),
        ),
        IntegrationInfo(
            "polestar_api",
            "Polestar",
            DeviceCategory.CAR,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Polestar",),
        ),
        # ── Energy ────────────────────────────────────────────────────
        IntegrationInfo(
            "powerwall",
            "Tesla Powerwall",
            DeviceCategory.ENERGY,
            DiscoveryMethod.AUTO,
            brands=("Tesla",),
        ),
        IntegrationInfo(
            "enphase_envoy",
            "Enphase Envoy",
            DeviceCategory.ENERGY,
            DiscoveryMethod.AUTO,
            brands=("Enphase",),
        ),
        IntegrationInfo(
            "tesla_wall_connector",
            "Tesla Wall Connector",
            DeviceCategory.ENERGY,
            DiscoveryMethod.AUTO,
            brands=("Tesla",),
        ),
        IntegrationInfo(
            "sense",
            "Sense Energy Monitor",
            DeviceCategory.ENERGY,
            DiscoveryMethod.CLOUD,
            brands=("Sense",),
        ),
        IntegrationInfo(
            "solaredge",
            "SolarEdge",
            DeviceCategory.ENERGY,
            DiscoveryMethod.CLOUD,
            brands=("SolarEdge",),
        ),
        IntegrationInfo(
            "wallbox",
            "Wallbox EV Charger",
            DeviceCategory.ENERGY,
            DiscoveryMethod.CLOUD,
            brands=("Wallbox",),
        ),
        IntegrationInfo(
            "easee",
            "Easee EV Charger",
            DeviceCategory.ENERGY,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Easee",),
        ),
        IntegrationInfo(
            "emporia_vue",
            "Emporia Vue",
            DeviceCategory.ENERGY,
            DiscoveryMethod.CLOUD,
            brands=("Emporia",),
        ),
        IntegrationInfo(
            "iotawatt",
            "IoTaWatt",
            DeviceCategory.ENERGY,
            DiscoveryMethod.AUTO,
            brands=("IoTaWatt",),
        ),
        IntegrationInfo(
            "solar_forecast", "Forecast.Solar", DeviceCategory.ENERGY, DiscoveryMethod.CLOUD
        ),
        IntegrationInfo("opower", "Opower (Utility)", DeviceCategory.ENERGY, DiscoveryMethod.CLOUD),
        # ── IoT Platforms ─────────────────────────────────────────────
        IntegrationInfo(
            "shelly", "Shelly", DeviceCategory.IOT, DiscoveryMethod.AUTO, brands=("Shelly",)
        ),
        IntegrationInfo(
            "esphome", "ESPHome", DeviceCategory.IOT, DiscoveryMethod.AUTO, brands=("ESPHome",)
        ),
        # ── Protocols ─────────────────────────────────────────────────
        IntegrationInfo(
            "zha",
            "Zigbee Home Automation",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.PROTOCOL,
            notes="Requires Zigbee coordinator USB stick",
        ),
        IntegrationInfo(
            "zwave_js",
            "Z-Wave JS",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.PROTOCOL,
            notes="Requires Z-Wave USB stick + Z-Wave JS server",
        ),
        IntegrationInfo(
            "matter",
            "Matter",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.PROTOCOL,
            notes="Requires Matter server (built into HAOS)",
        ),
        IntegrationInfo(
            "homekit_controller",
            "HomeKit Controller",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.AUTO,
            notes="Imports HomeKit accessories into HA",
        ),
        # ── Irrigation ────────────────────────────────────────────────
        IntegrationInfo(
            "rainmachine",
            "RainMachine",
            DeviceCategory.IRRIGATION,
            DiscoveryMethod.AUTO,
            brands=("RainMachine",),
        ),
        IntegrationInfo(
            "rachio", "Rachio", DeviceCategory.IRRIGATION, DiscoveryMethod.CLOUD, brands=("Rachio",)
        ),
        # ── Mowers ────────────────────────────────────────────────────
        IntegrationInfo(
            "husqvarna_automower",
            "Husqvarna Automower",
            DeviceCategory.MOWER,
            DiscoveryMethod.CLOUD,
            brands=("Husqvarna",),
        ),
        # ── Gaming ────────────────────────────────────────────────────
        IntegrationInfo(
            "xbox", "Xbox", DeviceCategory.GAMING, DiscoveryMethod.CLOUD, brands=("Microsoft",)
        ),
        IntegrationInfo(
            "playstation_network",
            "PlayStation Network",
            DeviceCategory.GAMING,
            DiscoveryMethod.CLOUD,
            brands=("Sony",),
        ),
        # ── Printers / Scanners ────────────────────────────────────
        IntegrationInfo(
            "ipp",
            "IPP Printer",
            DeviceCategory.IOT,
            DiscoveryMethod.AUTO,
            notes="Internet Printing Protocol — auto-discovered via mDNS",
        ),
        IntegrationInfo(
            "brother",
            "Brother Printer",
            DeviceCategory.IOT,
            DiscoveryMethod.AUTO,
            brands=("Brother",),
        ),
        IntegrationInfo(
            "hp_ips", "HP Instant Ink", DeviceCategory.IOT, DiscoveryMethod.AUTO, brands=("HP",)
        ),
        # ── Network / System ───────────────────────────────────────
        IntegrationInfo(
            "bluetooth",
            "Bluetooth",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.AUTO,
            notes="Core Bluetooth adapter",
        ),
        IntegrationInfo(
            "upnp",
            "UPnP/IGD",
            DeviceCategory.IOT,
            DiscoveryMethod.AUTO,
            notes="Router port mapping",
        ),
        IntegrationInfo(
            "dhcp",
            "DHCP Discovery",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.AUTO,
            notes="Passive network device discovery",
        ),
        IntegrationInfo(
            "usb",
            "USB Discovery",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.AUTO,
            notes="USB device auto-detection",
        ),
        IntegrationInfo(
            "ssdp",
            "SSDP Discovery",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.AUTO,
            notes="Simple Service Discovery Protocol",
        ),
        IntegrationInfo(
            "zeroconf",
            "Zeroconf/mDNS",
            DeviceCategory.PROTOCOL,
            DiscoveryMethod.AUTO,
            notes="mDNS service discovery",
        ),
        IntegrationInfo(
            "network",
            "Network",
            DeviceCategory.IOT,
            DiscoveryMethod.AUTO,
            notes="Network adapter configuration",
        ),
        # ── Plugs / Outlets ────────────────────────────────────────
        IntegrationInfo(
            "tuya",
            "Tuya / Smart Life",
            DeviceCategory.IOT,
            DiscoveryMethod.CLOUD,
            brands=("Tuya",),
            notes="Covers many white-label smart plugs/switches",
        ),
        IntegrationInfo(
            "meross",
            "Meross",
            DeviceCategory.IOT,
            DiscoveryMethod.CLOUD,
            source=IntegrationSource.HACS,
            brands=("Meross",),
        ),
        IntegrationInfo(
            "wemo", "Belkin WeMo", DeviceCategory.IOT, DiscoveryMethod.AUTO, brands=("Belkin",)
        ),
        IntegrationInfo(
            "myq",
            "MyQ Garage",
            DeviceCategory.IOT,
            DiscoveryMethod.CLOUD,
            brands=("Chamberlain", "LiftMaster"),
        ),
    ]
}

# ── Config Entry Types ──────────────────────────────────────────────
CONF_ENTRY_TYPE = "entry_type"
ENTRY_TYPE_LLM = "llm_config"
ENTRY_TYPE_DEVICE = "device_onboarding"

# ── Background Services ─────────────────────────────────────────────
CONF_COLLECTOR_ENABLED = "collector_enabled"
CONF_COLLECTOR_MODE = "collector_mode"
CONF_COLLECTOR_START_TIME = "collector_start_time"
CONF_COLLECTOR_END_TIME = "collector_end_time"
CONF_COLLECTOR_INTERVAL = "collector_interval"
CONF_AUTO_PURGE_STALE = "auto_purge_stale"
DEFAULT_AUTO_PURGE_STALE = False
CONF_COLLECTOR_MAX_SKIP_HOURS = "collector_max_skip_hours"
DEFAULT_COLLECTOR_MAX_SKIP_HOURS = 12

CONF_DISCOVERY_ENABLED = "discovery_enabled"
CONF_DISCOVERY_MODE = "discovery_mode"
CONF_DISCOVERY_START_TIME = "discovery_start_time"
CONF_DISCOVERY_END_TIME = "discovery_end_time"
CONF_DISCOVERY_INTERVAL = "discovery_interval"

MODE_CONTINUOUS = "continuous"
MODE_SCHEDULED = "scheduled"

DEFAULT_COLLECTOR_ENABLED = True
DEFAULT_COLLECTOR_MODE = MODE_CONTINUOUS
DEFAULT_COLLECTOR_INTERVAL = 14400  # 4 hours in seconds
DEFAULT_COLLECTOR_START_TIME = "09:00"
DEFAULT_COLLECTOR_END_TIME = "17:00"

DEFAULT_DISCOVERY_ENABLED = True
DEFAULT_DISCOVERY_MODE = MODE_CONTINUOUS
DEFAULT_DISCOVERY_INTERVAL = 14400  # 4 hours in seconds

# ── Telemetry (anonymous, opt-in) ───────────────────────────────────
# Counters for how often the integration repairs LLM output. OFF by
# default — only emitted after the user enables the toggle in settings.
# Payloads carry counters/enums only (repair type, provider, model,
# version); never entity ids, friendly names, prompt, or response text.
CONF_TELEMETRY_ENABLED = "telemetry_enabled"
DEFAULT_TELEMETRY_ENABLED = False
# Whether the user has been shown the one-time consent banner. Set once
# the user accepts or declines so the banner never re-nags.
CONF_TELEMETRY_PROMPT_SEEN = "telemetry_prompt_seen"
DEFAULT_TELEMETRY_PROMPT_SEEN = False
# Predicting the user's next chat message after a turn (shown as the empty
# composer's placeholder). Unset means the provider decides: on for hosted
# models, off for Ollama, whose every extra call is local compute. Selora AI
# Local cannot write free prose, so it never predicts.
CONF_NEXT_PROMPT_ENABLED = "next_prompt_enabled"
# A Frigate server Selora AI reaches directly, for a home whose Frigate has no
# Frigate integration entry (on a Selora hub that entry is the connection).
# Stored in the entry's data with the other credentials; see frigate/client.py.
CONF_FRIGATE_URL = "frigate_url"
CONF_FRIGATE_USERNAME = "frigate_username"
CONF_FRIGATE_PASSWORD = "frigate_password"
# What the user knows Frigate as. The model keeps Frigate's own name, since the
# tools describe Frigate's config and API, so every Frigate tool it is offered
# (chat and MCP) ends with this, or its replies said "Frigate" to a user whose
# panel says Selora Vision everywhere.
FRIGATE_PRODUCT_NAME = "Selora Vision"
FRIGATE_NAME_NOTE = (
    f" The user knows Frigate as {FRIGATE_PRODUCT_NAME} (powered by Frigate): "
    f"call it {FRIGATE_PRODUCT_NAME}."
)
# Optional endpoint override (epic #56 wants configurable endpoints).
CONF_TELEMETRY_ENDPOINT = "telemetry_endpoint"
TELEMETRY_STORE_VERSION = 1
# PostHog single-event capture endpoint + project key. The key is a
# PUBLISHABLE (write-only) ingest token — PostHog ships it in client
# apps by design; it can submit events but never read them. Not a
# secret, so embedding it client-side is expected.
DEFAULT_TELEMETRY_ENDPOINT = "https://us.i.posthog.com/i/v0/e/"
TELEMETRY_PROJECT_KEY = (
    "phc_9iP1kTUxX09C8uz2DM9IEux55IRW1nTqdvspaWIrTjG"  # gitleaks:allow pragma: allowlist secret
)
TELEMETRY_EVENT_REPAIR = "llm_output_repaired"
TELEMETRY_EVENT_SNAPSHOT = "home_snapshot"
# Period rollup of user activity counters (automations created/refined,
# chat messages, suggestions accepted, LLM token totals, …). Accumulated
# locally and flushed on the same cadence as the snapshot.
TELEMETRY_EVENT_ACTIVITY = "usage_activity"
# How often the home-inventory snapshot is re-sent after the startup one.
TELEMETRY_SNAPSHOT_INTERVAL_HOURS = 24
# Delay before the startup snapshot so registries/recorder are populated.
TELEMETRY_SNAPSHOT_STARTUP_DELAY = 120
DEFAULT_DISCOVERY_START_TIME = "00:00"
DEFAULT_DISCOVERY_END_TIME = "23:59"

# ── Device Selection ───────────────────────────────────────────────
CONF_SELECTED_DEVICES = "selected_devices"

# ── LLM Provider ────────────────────────────────────────────────────
CONF_LLM_PROVIDER = "llm_provider"
LLM_PROVIDER_ANTHROPIC = "anthropic"
LLM_PROVIDER_OLLAMA = "ollama"
LLM_PROVIDER_OPENAI = "openai"
LLM_PROVIDER_OPENROUTER = "openrouter"
LLM_PROVIDER_GEMINI = "gemini"
LLM_PROVIDER_SELORA_CLOUD = "selora_cloud"
LLM_PROVIDER_SELORA_LOCAL = "selora_local"
LLM_PROVIDER_NONE = "none"
DEFAULT_LLM_PROVIDER = LLM_PROVIDER_SELORA_CLOUD

# ── Anthropic (Claude API) ──────────────────────────────────────────
CONF_ANTHROPIC_API_KEY = "anthropic_api_key"
CONF_ANTHROPIC_MODEL = "anthropic_model"

DEFAULT_ANTHROPIC_HOST = "https://api.anthropic.com"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
ANTHROPIC_API_VERSION = "2023-06-01"

# ── Ollama (Local LLM) ──────────────────────────────────────────────
# Talks OpenAI-compatible chat completions (/v1/chat/completions) via
# OpenAICompatibleProvider:
#   https://docs.ollama.com/api/openai-compatibility
CONF_OLLAMA_HOST = "ollama_host"
CONF_OLLAMA_MODEL = "ollama_model"

DEFAULT_OLLAMA_HOST = "http://host.docker.internal:11434"
DEFAULT_OLLAMA_MODEL = "llama4"

# ── OpenAI (GPT API) ───────────────────────────────────────────────
CONF_OPENAI_API_KEY = "openai_api_key"
CONF_OPENAI_MODEL = "openai_model"

DEFAULT_OPENAI_HOST = "https://api.openai.com"
DEFAULT_OPENAI_MODEL = "gpt-5.4"

# ── OpenRouter (multi-vendor aggregator, OpenAI-compatible) ─────────
CONF_OPENROUTER_API_KEY = "openrouter_api_key"
CONF_OPENROUTER_MODEL = "openrouter_model"

DEFAULT_OPENROUTER_HOST = "https://openrouter.ai/api"
DEFAULT_OPENROUTER_MODEL = "anthropic/claude-sonnet-4.5"

# App-attribution headers recommended by OpenRouter.
# https://openrouter.ai/docs/app-attribution
OPENROUTER_APP_REFERER = "https://selorahomes.com/selora-ai"
OPENROUTER_APP_TITLE = "Selora AI"
# Comma-separated, lowercase, hyphen-separated category slugs.
OPENROUTER_APP_CATEGORIES = "personal-agent"

# ── Google Gemini ──────────────────────────────────────────────────
CONF_GEMINI_API_KEY = "gemini_api_key"
CONF_GEMINI_MODEL = "gemini_model"

DEFAULT_GEMINI_HOST = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"

# ── Selora AI Local (Selora hub via llama-server, OpenAI-compatible) ─
# v0.4.2+ deployment: the SeloraHub runs llama-server with one base
# model (Qwen3-1.7B Q4_K_M) plus four LoRA adapters loaded as slots
# 0-3 (command, automation, answer, clarification). The integration
# routes per request by (a) naming the right LoRA slot in the request's
# ``lora`` field and (b) capping output tokens per intent so a
# 50-token answer doesn't consume the model's whole 1024-token window.
CONF_SELORA_LOCAL_HOST = "selora_local_host"

DEFAULT_SELORA_LOCAL_HOST = "http://localhost:8080"

# Selora AI Local: which runtime is serving the model. ``llama``
# (default) is the SeloraHub llama-server path — one base model, a
# per-request LoRA choice in the request's ``lora`` field. ``ollama-unified``
# is an Ollama daemon serving ONE self-routing model (base plus a
# single merged multi-task adapter) for every intent: the model infers
# the intent from the request, so there is no slot to toggle and no
# /lora-adapters endpoint to discover.
CONF_SELORA_LOCAL_BACKEND = "selora_local_backend"
SELORA_LOCAL_BACKEND_LLAMA = "llama"
SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED = "ollama-unified"
DEFAULT_SELORA_LOCAL_BACKEND = SELORA_LOCAL_BACKEND_LLAMA
# Every runtime the provider can be pointed at, in the order the setup
# form offers them. Anything rendering a choice reads this instead of
# repeating the values, so adding a runtime is a one-line change here
# rather than a hunt for the places that spell it out.
SELORA_LOCAL_BACKENDS: tuple[str, ...] = (
    SELORA_LOCAL_BACKEND_LLAMA,
    SELORA_LOCAL_BACKEND_OLLAMA_UNIFIED,
)

# The model id a SeloraHub's llama-server reports in GET /v1/models when it
# serves the fused self-routing build instead of the base and its adapters
# (Selora OS starts it with ``--alias`` set to this). It is how the llama
# backend learns which prompt the model was trained on, so it is a contract
# with the OS: the integration and the OS update on separate schedules, and
# only an explicit name keeps either side from guessing.
SELORA_LOCAL_UNIFIED_MODEL_ALIAS = "selora-unified"

# Model FAMILY (no version) for the ollama-unified backend. The
# concrete tag is resolved at runtime — never written down here — in
# priority order:
#   1. the config entry's CONF_SELORA_LOCAL_OLLAMA_MODEL, which a
#      benchmark run uses to drive a candidate tag without publishing
#      over the shipped one, else
#   2. the best ``selora-qwen:<tag>`` the host reports from
#      GET /api/tags (see providers/ollama_unified.py for the order),
#      else
#   3. the bare family, which Ollama resolves to :latest.
# The older per-specialist models are named ``selora-qwen-<intent>``,
# so the family plus its colon already tells them apart; nothing needs
# to carry their prefix around.
SELORA_LOCAL_OLLAMA_UNIFIED_MODEL_FAMILY = "selora-qwen"
# Optional per-entry override for the ollama-unified model name/tag.
CONF_SELORA_LOCAL_OLLAMA_MODEL = "selora_local_ollama_model"

# Selora AI Local: maps a LLMClient call kind (set via
# provider.set_call_kind) to the specialist intent name. The intent
# name is then resolved to a LoRA slot via the discovery map built
# from GET /lora-adapters at startup. Specific to Selora AI Local —
# Selora Cloud and other providers have no per-kind routing.
SELORA_LOCAL_KIND_TO_INTENT: dict[str, str] = {
    "suggestions": "automation",
    "command": "command",
    "chat": "command",
    "chat_command": "command",
    "chat_automation": "automation",
    "chat_answer": "answer",
    "chat_clarification": "clarification",
    "chat_utilities": "utilities",
    "chat_tool_round": "command",
    "session_title": "answer",
    "health_check": "command",
    "raw": "command",
}
SELORA_LOCAL_DEFAULT_INTENT = "command"

# Selora AI Local: per-kind output token caps. Hub max_seq is 1024
# (input + output combined); leaving the OpenAI default of 1024
# starves the prompt and the engine RSTs the connection. The values
# below match the slim v0.4.2+ output schemas. answer and clarification
# were originally sized for single-state replies; category-listing
# prompts ("what lights are on?", "what locks do I have?") enumerate
# multiple friendly_names in `r` and pack the `q` array — those
# routinely exceeded the old 50 / 40 token caps and got truncated
# mid-sentence. A full automation YAML payload still needs ~400.
SELORA_LOCAL_MAX_TOKENS_BY_KIND: dict[str, int] = {
    "chat_command": 128,
    "chat_automation": 400,
    "chat_answer": 192,
    "chat_clarification": 128,
    "chat_utilities": 320,
    "chat": 192,
    "chat_tool_round": 128,
    "command": 128,
    "suggestions": 400,
    "session_title": 32,
    "health_check": 8,
    "raw": 192,
}
SELORA_LOCAL_DEFAULT_MAX_TOKENS = 192

# Selora AI Local: substrings used to map a loaded LoRA's gguf
# filename back to a specialist intent during slot discovery. e.g.
# the v0.4.2 file ``selora-v044-automation.f16.gguf`` matches
# "automation" → intent "automation". The order does not matter
# — first hit wins per slot.
SELORA_LOCAL_LORA_FILENAME_KEYWORDS: tuple[str, ...] = (
    "command",
    "automation",
    "answer",
    "clarification",
    "utilities",
)

# Endpoint paths
ANTHROPIC_MESSAGES_ENDPOINT = "/v1/messages"

# ── MQTT (future) ────────────────────────────────────────────────────
# Reaction-based behavior capture (Matthew, Mar 4).
# MQTT listening for point-in-time event pre-classification.
# TODO: implement mqtt_listener.py
CONF_MQTT_ENABLED = "mqtt_enabled"
DEFAULT_MQTT_ENABLED = False  # Off until implemented

# ── LLM Pricing ──────────────────────────────────────────────────────
# Approximate USD cost per million tokens, used for the cost-estimate
# sensor. Treated as best-effort: providers update prices and our table
# may lag. Looked up by exact model id; matches "anthropic/<id>" too so
# OpenRouter routes resolve. Models not listed contribute 0 to cost
# (call count and token totals are still tracked).
#
# Anthropic prices sourced from https://platform.claude.com/docs/en/about-claude/pricing
# (last verified 2026-04-28). Users can override via the panel for
# enterprise / negotiated pricing.
#
# Format: provider_type -> {model_id: (input_per_million, output_per_million)}
LLM_PRICING_USD_PER_MTOK: dict[str, dict[str, tuple[float, float]]] = {
    "anthropic": {
        # Opus 4.5+ is priced at the new tier ($5 / $25).
        "claude-opus-4-7": (5.0, 25.0),
        "claude-opus-4-6": (5.0, 25.0),
        "claude-opus-4-5": (5.0, 25.0),
        # Opus 4 / 4.1 retain the legacy tier ($15 / $75).
        "claude-opus-4-1": (15.0, 75.0),
        "claude-opus-4": (15.0, 75.0),
        # Sonnet 3.7 (deprecated) and 4.x share the same tier.
        "claude-sonnet-4-6": (3.0, 15.0),
        "claude-sonnet-4-5": (3.0, 15.0),
        "claude-sonnet-4": (3.0, 15.0),
        "claude-sonnet-3-7": (3.0, 15.0),
        # Haiku family.
        "claude-haiku-4-5": (1.0, 5.0),
        "claude-haiku-4-5-20251001": (1.0, 5.0),
        "claude-haiku-3-5": (0.80, 4.0),
        "claude-haiku-3": (0.25, 1.25),
    },
    "openai": {
        "gpt-5.5": (5.0, 30.0),
        "gpt-5.4": (2.5, 15.0),
        "gpt-5": (1.25, 10.0),
        "gpt-5-mini": (0.25, 2.0),
        "gpt-4o": (2.5, 10.0),
        "gpt-4o-mini": (0.15, 0.6),
        "o1": (15.0, 60.0),
        "o3": (2.0, 8.0),
        "o4-mini": (1.10, 4.40),
    },
    "gemini": {
        "gemini-2.5-pro": (1.25, 10.0),
        "gemini-2.5-flash": (0.30, 2.50),
        "gemini-2.5-flash-lite": (0.10, 0.40),
        "gemini-2.0-flash": (0.10, 0.40),
    },
    "openrouter": {
        # OpenRouter passes vendor pricing through; we approximate via
        # the underlying model name. Exact billing comes from OpenRouter.
        "anthropic/claude-sonnet-4.5": (3.0, 15.0),
        "anthropic/claude-sonnet-4-6": (3.0, 15.0),
        "anthropic/claude-opus-4-7": (5.0, 25.0),
        "openai/gpt-5.5": (5.0, 30.0),
        "openai/gpt-5.4": (2.5, 15.0),
        "openai/gpt-5": (1.25, 10.0),
    },
    # Ollama is local — no cost.
    "ollama": {},
    # Selora AI Local runs on-device — no cost.
    "selora_local": {},
}

# User-supplied pricing overrides live in the config entry's options under
# this key. Shape: {provider: {model: [input_per_million, output_per_million]}}.
# An entry takes precedence over the built-in table; missing entries fall
# through to the defaults above.
CONF_LLM_PRICING_OVERRIDES = "llm_pricing_overrides"


# ── Household profile ("soul/memory") ───────────────────────────────
# Free-form, user-authored context about the home — members, preferences,
# notes, known issues, patterns, conflicts — injected into the LLM system
# prompt so replies and generated automations/scenes/suggestions reflect
# the real household. Lives in the config entry's options. It is
# user-authored free text that reaches the model, so it is sanitized and
# hard-capped; the cloud cap keeps per-call token cost bounded and the
# local cap respects the ~1024-token on-device engine.
CONF_HOUSEHOLD_PROFILE = "household_profile"
DEFAULT_HOUSEHOLD_PROFILE = ""
HOUSEHOLD_PROFILE_MAX_CHARS = 2000
HOUSEHOLD_PROFILE_LOCAL_MAX_CHARS = 250


# ── LLM Timeout ─────────────────────────────────────────────────────
DEFAULT_LLM_TIMEOUT = 120  # seconds — per-request timeout for LLM calls
# Heavier ceiling for the hourly home-analysis cycle. The full snapshot
# prompt is large and reasoning models on cloud providers routinely take
# 2-3 minutes end-to-end; the chat-tier 120 s ceiling cuts them short.
ANALYSIS_LLM_TIMEOUT = 300
# Tighter cap for the cheap GET /models calls used during config-flow
# validation. Spending up to 2 minutes inside an interactive setup form is
# user-hostile; 15 s is plenty for a model-list call to a healthy upstream
# and short enough that a misconfigured key/network surfaces quickly.
HEALTH_CHECK_TIMEOUT = 15

# ── Context Window Discovery ────────────────────────────────────────
# Local backends serve whatever window they were started with, and the
# integration has no way to know it without asking: llama-server takes
# it from `-c` at launch, Ollama from the Modelfile / OLLAMA_CONTEXT_LENGTH.
# Providers that can ask do so in async_refresh_capabilities and cache the
# answer for this long. The number only changes when the server is
# restarted or a Modelfile is edited, so a short TTL would just add a
# round-trip to every panel load (get_config refreshes capabilities);
# 15 minutes still picks a change up inside one session. Matches
# AIGATEWAY_CAPABILITIES_TTL_S, which exists for the same reason.
CONTEXT_WINDOW_PROBE_TTL_S = 900.0

# ── Cloud Gateway Sampling ──────────────────────────────────────────
# Sampling temperature for the gateway providers (Selora Cloud, OpenRouter)
# that route to arbitrary backing models. Those gateways can land on cheap,
# weak models that, left at the API default (~1.0),
# drift hard on structured turns — malformed tool-call/suggestion JSON,
# hallucinated entity_ids. A low temperature is the single biggest reliability
# lever; 0.2 keeps prose replies natural while making JSON near-deterministic.
# The local provider pins its own 0.0 and is unaffected.
CLOUD_LLM_TEMPERATURE = 0.2

# ── Tool Calling ────────────────────────────────────────────────────
# Max LLM round trips per chat turn. The final round withholds tools so the
# model commits a text answer (automation YAML is parsed from that terminal
# block) instead of spending the round on another read and dead-ending in the
# "couldn't complete the analysis" exhaustion path. Multi-entity automations
# (e.g. doorbell → look up trigger entity, speaker, and the existing
# automation, then emit) need the read headroom this allows — 8 leaves ~7
# tool-gathering turns after the final tool-less commit round. Small models
# that orient with several serial reads (see `_tool_strategy_recipe`) were
# dead-ending at 6.
MAX_TOOL_CALL_ROUNDS = 8
MAX_TOOL_RESULT_CHARS = 16000  # Truncate tool results to prevent token explosion

# ── Backend chat-stream guards ──────────────────────────────────────
# Bound the SERVER side of architect_chat_stream so a hung provider, a
# runaway-rambling model, or a panel that disconnected without
# unsubscribing can't drain the LLM connection forever and inflate
# HA's heap.
#   * idle timeout — long enough to survive the slow prefill on
#     low-context backends (Vega 8 cold prefill ≈ 16 s).
#   * byte cap — well above any normal chat reply (cloud answers
#     ~2–8 KB, automation envelopes peak around 30 KB), well below
#     the point where a runaway loop becomes a memory problem.
#   * tool-grace — bounded wait for an in-flight tool task on
#     stream cancel/close, so a service call that already
#     dispatched gets a chance to record itself in the call log
#     before we cancel the coroutine.
STREAM_IDLE_TIMEOUT_S = 30.0
# Automation generation legitimately takes longer to first-token on
# cloud providers — DeepSeek + SageMaker cold-start plus the
# heavy-reasoning prompt routinely exceed the 30 s default for chat.
# Pre-classified automation turns get this looser watchdog so the
# default chat timeout still catches the genuinely-hung cases.
STREAM_AUTOMATION_IDLE_TIMEOUT_S = 90.0
# Plain chat on a cloud provider still has a first-token latency the
# local backends don't (no keepalive until tool work starts, and the
# request is proxied through Selora Connect / OpenRouter). 30 s is tight
# enough that a momentarily-busy instance trips it before the first
# token lands — give cloud chat turns a slightly looser floor while
# keeping the strict default for local providers, which keepalive.
STREAM_CLOUD_IDLE_TIMEOUT_S = 45.0
STREAM_MAX_BYTES = 256 * 1024
STREAM_TOOL_KEEPALIVE_S = 15.0
STREAM_TOOL_CANCEL_GRACE_S = 2.0
# Sentinel chunk yielded by the LLM client to keep the watchdog quiet
# during slow tool work. Picked so a provider that emits raw user text
# (including arbitrary Unicode and isolated NULs) cannot collide.
STREAM_KEEPALIVE = "\x00\x01selora-keepalive\x01\x00"
# Prefix marking a stream chunk as a structured agent-activity step (the
# PostHog-style "what's happening" timeline) rather than bubble text. The
# remainder of the chunk after this prefix is the step's JSON payload. Same
# NUL-delimited shape as STREAM_KEEPALIVE so raw provider text can't collide.
STREAM_STEP_PREFIX = "\x00\x01selora-step\x01"
# Sentinel chunk telling the consumer to DISCARD the bubble text streamed so
# far — the reply is being replaced (see CHAT_PROSE_BUDGET_CHARS). Same
# NUL-delimited shape as STREAM_KEEPALIVE so raw provider text can't collide.
STREAM_RESET = "\x00\x01selora-reset\x01\x00"
# Ceiling on a conversational answer's prose, in characters (~600 words).
# Past it the stream is abandoned and the model rewrites the answer as a short
# plan: a ten-page how-to is the failure, not a long answer worth waiting for,
# and every token past the point it should have stopped is paid for. Proposal
# and command blocks are exempt — a long automation is legitimate.
CHAT_PROSE_BUDGET_CHARS = 3500
# The same ceiling for a "how can I…?" turn, whose answer is a direction and
# a question back (`_HOWTO_DIRECTIVE`), not instructions.
CHAT_HOWTO_BUDGET_CHARS = 1200
# Output cap for the condensing round: the plan is ~150 words, so this bounds
# a model that ignores the instruction a second time.
CHAT_CONDENSE_MAX_TOKENS = 1024
# Shown when the stream completes cleanly but the answer-path reply is
# blank (provider returned an empty / whitespace-only completion) and
# there is no structural payload to render. Without this, the "done"
# event carries an empty response and the panel paints a blank assistant
# bubble — indistinguishable from a silent hang.
STREAM_EMPTY_RESPONSE_MESSAGE = (
    "I didn't get a response that time. Please try again, or rephrase if it keeps happening."
)

# ── Chat image attachments ──────────────────────────────────────────
# Screenshots dropped/pasted into the composer. The panel downscales to
# ≤ CHAT_ATTACHMENT_MAX_EDGE_PX before encoding, so a normal attachment
# is well under 1 MB — the byte caps defend against a client that skips
# the downscale. HA's websocket keeps aiohttp's default 4 MiB
# max_msg_size, and a frame past that closes the CONNECTION before any
# handler validation runs — so the per-image and total budgets must
# keep the whole JSON frame (message text + base64 + framing) under
# 4 MiB. Caps are enforced server-side in the chat handlers as a
# backstop and mirrored in the panel, where they actually prevent the
# oversized frame from ever being sent.
CHAT_ATTACHMENT_MAX_COUNT = 4
CHAT_ATTACHMENT_MAX_B64_BYTES = 2 * 1024 * 1024  # per image, base64 length
CHAT_ATTACHMENT_MAX_TOTAL_B64_BYTES = 3 * 1024 * 1024  # per message, base64 length
CHAT_ATTACHMENT_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})
CHAT_ATTACHMENT_MAX_EDGE_PX = 1568  # matches cloud-vision downscale targets

# ── Data Collection ──────────────────────────────────────────────────
DEFAULT_PUSH_INTERVAL = 3600  # 1 hour — how often we collect + analyze
CONF_PUSH_INTERVAL = "push_interval"

# Entity domains & exclude patterns — canonical definitions live in
# entity_capabilities.py; re-exported here for backward compatibility.
from .entity_capabilities import (  # noqa: E402, F401
    COLLECTOR_DOMAINS,
    DOMAIN_PROFILES,
    SCENE_CAPABLE_DOMAINS,
)

LIGHT_ENTITY_EXCLUDE_PATTERNS = DOMAIN_PROFILES["light"].exclude_patterns

# Domain-specific entity attributes included in snapshots for state-aware
# LLM responses (brightness, temperature, battery, etc.).
ENTITY_SNAPSHOT_ATTRS = frozenset(
    {
        "brightness",
        "color_temp",
        "temperature",
        "current_temperature",
        "target_temperature",
        "hvac_mode",
        "battery_level",
        "battery",
        "volume_level",
        "media_title",
        "source",
        "percentage",
        "preset_mode",
        "current_position",
    }
)

# Also in snapshots, for Selora AI Local's entity lines, which were trained on
# them; cloud prompts render only ENTITY_SNAPSHOT_ATTRS. ``temperature_unit``
# is the unit of a weather entity's ``temperature``.
ENTITY_SNAPSHOT_LOCAL_ATTRS = frozenset({"device_class", "unit_of_measurement", "temperature_unit"})
# Snapshot attribute: calendars or to-do lists a schedule question did not fetch.
SCHEDULE_ENTITIES_OMITTED = "schedule_entities_omitted"

# ── Relevance Scoring ────────────────────────────────────────────────
MIN_RELEVANCE_SCORE = 0.3  # Suggestions below this are filtered out
RELEVANCE_WEIGHT_CROSS_DEVICE = 0.30  # Connects multiple devices/domains
RELEVANCE_WEIGHT_ACTIVITY = 0.25  # Trigger entity has recent state changes
# State changes per entity that maps to a perfect activity score (1.0).
# Entities with fewer changes score proportionally lower.
ACTIVITY_HIGH_THRESHOLD = 50
RELEVANCE_WEIGHT_COVERAGE = 0.20  # Covers entities not in existing automations
RELEVANCE_WEIGHT_CATEGORY = 0.10  # Safety/security/energy bonus
RELEVANCE_WEIGHT_COMPLEXITY = 0.05  # Has conditions, multiple actions, etc.
RELEVANCE_WEIGHT_CATEGORY_LINK = 0.10  # Cross-category pairing quality (#79)

# ── Category Link Weights (#79) ─────────────────────────────────────
# Defines how well entity domain pairs work together in automations.
# 1.0 = strong natural link, 0.0 = nonsensical pairing.
# Pairs not listed default to DEFAULT_CATEGORY_LINK_WEIGHT.
DEFAULT_CATEGORY_LINK_WEIGHT = 0.3

# Keyed by frozenset of (trigger_domain, action_domain) → weight.
# Use frozenset so order doesn't matter (A→B == B→A).
CATEGORY_LINK_WEIGHTS: dict[frozenset[str], float] = {
    # ── Strong links — natural automation pairings ───────────────
    frozenset({"binary_sensor", "light"}): 1.0,  # motion → lights
    frozenset({"binary_sensor", "lock"}): 1.0,  # door sensor → lock
    frozenset({"binary_sensor", "cover"}): 0.9,  # sensor → blinds
    frozenset({"binary_sensor", "fan"}): 0.8,  # sensor → fan
    frozenset({"binary_sensor", "switch"}): 0.8,  # sensor → switch
    frozenset({"sensor", "climate"}): 1.0,  # temp sensor → HVAC
    frozenset({"sensor", "fan"}): 0.8,  # humidity → fan
    frozenset({"sensor", "light"}): 0.7,  # lux → lights
    frozenset({"sensor", "cover"}): 0.7,  # lux → blinds
    frozenset({"person", "light"}): 0.9,  # presence → lights
    frozenset({"person", "lock"}): 0.9,  # presence → lock
    frozenset({"person", "climate"}): 0.9,  # presence → HVAC
    frozenset({"person", "cover"}): 0.7,  # presence → blinds
    frozenset({"device_tracker", "light"}): 0.9,  # tracker → lights
    frozenset({"device_tracker", "lock"}): 0.9,  # tracker → lock
    frozenset({"device_tracker", "climate"}): 0.9,  # tracker → HVAC
    # ── Moderate links ───────────────────────────────────────────
    frozenset({"light", "switch"}): 0.6,  # light ↔ switch
    frozenset({"climate", "humidifier"}): 0.8,  # HVAC ↔ humidifier
    frozenset({"climate", "fan"}): 0.7,  # HVAC ↔ fan
    frozenset({"media_player", "light"}): 0.6,  # media → movie mode
    frozenset({"lock", "light"}): 0.7,  # lock → arrival lights
    frozenset({"cover", "light"}): 0.6,  # blinds ↔ lights
    frozenset({"vacuum", "person"}): 0.7,  # vacuum when away
    frozenset({"vacuum", "device_tracker"}): 0.7,
    # ── Weak / nonsensical links — penalized ─────────────────────
    frozenset({"vacuum", "lock"}): 0.2,
    frozenset({"media_player", "climate"}): 0.2,
    frozenset({"media_player", "lock"}): 0.1,
    frozenset({"vacuum", "climate"}): 0.1,
    frozenset({"water_heater", "light"}): 0.2,
    frozenset({"water_heater", "media_player"}): 0.1,
}

# ── LLM Suggestion Limits ───────────────────────────────────────────
DEFAULT_MAX_SUGGESTIONS = 3  # Max automation suggestions per analysis cycle
DEFAULT_MIN_SUGGESTIONS = 3  # Floor: always allow at least this many
DEFAULT_MAX_SUGGESTIONS_CEILING = 10  # Ceiling: never exceed this many
DEFAULT_DEVICES_PER_SUGGESTION = 5  # Scaling factor: 1 extra suggestion per N uncovered devices

# Output-token budget for the analysis call, scaled to the number of
# suggestions requested. The send_request default (1024) truncates the JSON
# array mid-object once several suggestions are emitted, and parse_suggestions
# silently drops the malformed tail — so a higher max_suggestions could yield
# FEWER parsed results. Each suggestion's JSON automation runs ~150-250 tokens;
# 512 leaves headroom for multi-trigger/condition/action objects, plus a base
# for the array envelope. At the ceiling (10): 256 + 5120 = 5376 tokens.
ANALYSIS_OUTPUT_BASE_TOKENS = 256
ANALYSIS_OUTPUT_TOKENS_PER_SUGGESTION = 512

# ── Automation Cap ──────────────────────────────────────────────────
# Dynamic cap on background-suggested automations: 1.5 × number of devices.
# User-created automations are never capped.
AUTOMATIONS_PER_DEVICE = 1.5
# Minimum floor so fresh installs or small homes still get suggestions.
AUTOMATION_CAP_FLOOR = 5
# Hard ceiling to prevent unbounded growth on very large installs.
AUTOMATION_CAP_CEILING = 200
# Automations that haven't triggered in this many days are stale candidates.
AUTOMATION_STALE_DAYS = 5

# ── Automation Creation ──────────────────────────────────────────────
# Prefix for auto-created automation IDs (easy to find/filter).
AUTOMATION_ID_PREFIX = "selora_ai_"

# Label attached to every automation Selora creates. Replaces the
# older "[Selora AI]" text prefix that was being stuffed into the
# description / alias and occasionally doubled up. Detected via the
# automation's ``labels`` list in YAML (and HA's label registry).
# Detection still falls back to AUTOMATION_ID_PREFIX or the legacy
# "[Selora AI]" prefix so pre-label automations remain identifiable.
SELORA_AI_LABEL_ID = "selora_ai"
SELORA_AI_LABEL_NAME = "Selora AI"

# ── Scene Creation ───────────────────────────────────────────────────
# Prefix for auto-created scene IDs (easy to find/filter). The id is what
# marks a scene as Selora's; it carries the Selora AI label as well.
SCENE_ID_PREFIX = "selora_ai_"
# What scene names used to start with in scenes.yaml before the label. Only
# stripped now: on read, from a name handed back, and once from the file
# (scene_utils.async_migrate_scene_name_prefix).
SCENE_LEGACY_NAME_PREFIX = "[Selora AI] "
# Seconds after setup before that one-time rename runs: scene.reload needs
# the scene integration loaded.
SCENE_NAME_MIGRATION_DELAY = 90

# ── Protected Domains (never removed by reset) ──────────────────────
PROTECTED_DOMAINS = {
    "homeassistant",
    "automation",
    "frontend",
    "backup",
    "sun",
    "shopping_list",
    "google_translate",
    "radio_browser",
    "persistent_notification",
    "recorder",
    "logger",
    "system_log",
    "default_config",
    "config",
    "person",
    "zone",
    "script",
    "scene",
    "group",
    "template",
    "webhook",
    "conversation",
    "assist_pipeline",
    "cloud",
    "mobile_app",
    "tag",
    "blueprint",
    "ffmpeg",
    "met",
    "bluetooth",
    "dhcp",
    "ssdp",
    "zeroconf",
    "usb",
    "network",  # core system discovery
    DOMAIN,  # never remove ourselves
}

# ── Side Panel ──────────────────────────────────────────────────────
PANEL_NAME = "selora-ai"
PANEL_TITLE = "Selora AI"
PANEL_ICON = "mdi:apple-keyboard-command"
PANEL_PATH = "selora-ai"
# The pictures a guided conversation's opening heading may carry, by name; the
# panel maps each to its file in frontend/images.
SESSION_GUIDE_BANNERS = ("frigate",)

# ── HA Recorder ──────────────────────────────────────────────────────
# Historical data source (SQLite) for pattern detection.
# https://www.home-assistant.io/integrations/recorder/
DEFAULT_RECORDER_LOOKBACK_DAYS = 7
CONF_RECORDER_LOOKBACK_DAYS = "recorder_lookback_days"

# Hard ceiling on the number of state-change records the collector
# materialises into a HomeSnapshot per cycle. ``get_significant_states``
# returns *every* change for *every* entity inside the lookback window;
# on a 200-entity install with a busy week this can be tens of
# thousands of dicts, all held in Python heap for the duration of the
# LLM analysis call (up to ``ANALYSIS_LLM_TIMEOUT`` = 300 s).
# 5 000 records is enough for the analyzer to spot daily / weekly
# rhythms while keeping the snapshot well under the limits of every
# supported provider, and well under any user's memory budget.
DEFAULT_RECORDER_HISTORY_MAX_RECORDS = 5000

# Batch size for the recorder query itself. The cap above bounds the
# RESULT list, but a single ``get_significant_states(entity_ids=<all>,
# start=Nd)`` materialises the full N-day × entity-count state-change
# blob inside the recorder thread BEFORE returning — on low-RAM hosts
# with high entity counts that's where HA OOMs. Splitting the query
# into chunks of this many entity_ids caps the peak working set of any
# single recorder fetch.
DEFAULT_RECORDER_QUERY_BATCH_SIZE = 100

# ── Automation Lifecycle ──────────────────────────────────────────────
AUTOMATION_STORE_KEY = "selora_ai_automations"
# Maximum number of historical versions retained per automation. Older
# versions are dropped on append. Lineage entries are retained separately so
# the audit trail (who/when/why) is not lost even when the YAML body is
# evicted.
MAX_VERSIONS_PER_AUTOMATION = 20
# How long, and how many, deleted automations' records are kept so a restore
# from a delete's returned copy picks its history back up.
RETIRED_AUTOMATION_DAYS = 30
MAX_RETIRED_AUTOMATIONS = 50

# ── Recently deleted (trash.py) ─────────────────────────────────────
TRASH_STORE_KEY = f"{DOMAIN}.trash"
TRASH_STORE_VERSION = 1
# The same window as the retired history above, so a restore within it always
# gets the automation's versions back.
TRASH_DAYS = RETIRED_AUTOMATION_DAYS
TRASH_MAX_PER_KIND = MAX_RETIRED_AUTOMATIONS

# ── Scene Lifecycle ─────────────────────────────────────────────────
SCENE_STORE_KEY = "selora_ai_scenes"
# Every kept version of each scenes.yaml scene (version_store.SCENE).
SCENE_VERSION_STORE_KEY = "selora_ai_scene_versions"

# ── Pattern Detection ────────────────────────────────────────────────
PATTERN_STORE_KEY = "selora_ai_patterns"
DEFAULT_PATTERN_INTERVAL = 900  # 15 minutes
CONF_ENRICHMENT_INTERVAL = "enrichment_interval"
DEFAULT_ENRICHMENT_INTERVAL = 21600  # 6 hours
CONF_PATTERN_ENABLED = "pattern_detection_enabled"

# Debounce window (seconds) for purging stale entity references from the
# pattern/suggestion caches after a device/entity/integration is removed.
# Removing an integration cascades into many entity-registry removals; batching
# them collapses the cleanup into a single store write.
STALE_CACHE_PURGE_DELAY = 5

# HA label that, when applied to an entity / device / area, marks it off-limits
# for proactive suggestions. The integration auto-creates the label on first
# setup and exposes WS commands to tag/untag from the Selora panel — but the
# label registry is the single source of truth, so applying it from HA's
# native UI (entity / device / area pages, or Settings → Labels) is fully
# equivalent.
SELORA_EXCLUDE_LABEL_NAME = "Selora exclude"
SELORA_EXCLUDE_LABEL_ID = "selora_exclude"
PATTERN_HISTORY_MAX_PER_ENTITY = 500
PATTERN_HISTORY_RETENTION_DAYS = 14
# Global ceiling on the total number of state-change records held in
# pattern_store across ALL entities. The per-entity cap above bounds
# each ring buffer, but with 200 entities at full ring buffer the
# store would hold 100 000 records — persisted to disk every 50
# events and loaded back into memory at startup. The global cap keeps
# the file (and the heap representation) bounded regardless of how
# many entities the user tracks. 20 000 records ≈ ~2 MB on disk and
# is roughly 40 active entities at full per-entity capacity.
PATTERN_HISTORY_MAX_TOTAL = 20000
PATTERN_MAX_PATTERNS = 500
PATTERN_MAX_SUGGESTIONS = 200
PATTERN_MAX_DELETED_HASHES = 1000

# ── Pattern Suggestion Quality Gate ──────────────────────────────────
# Cap on pattern-derived proactive suggestions, scaled to home size.
PATTERN_SUGGESTION_DEVICES_PER = 15  # ~1 suggestion slot per N devices
PATTERN_SUGGESTION_FLOOR = 3  # small homes still get a few
PATTERN_SUGGESTION_CEILING = 15  # never exceed on very large homes
# Minimum LLM quality score (0-100) a candidate must meet to be surfaced.
PATTERN_SUGGESTION_MIN_SCORE = 60
# LLM scoring-call timeout (seconds). Background generation can afford the full
# window; the on-demand websocket path runs inside a tight interactive budget,
# so it uses a shorter timeout to guarantee the confidence-ranking fallback
# fires (and its results are saved) before the caller's deadline cancels it.
SUGGESTION_SCORING_TIMEOUT = 30
SUGGESTION_SCORING_TIMEOUT_INTERACTIVE = 10
# Durable status for patterns the LLM quality gate judged non-sensical. Kept
# distinct from the causality-guardrail "rejected" status because save_pattern
# reactivates "rejected" on re-detection — a semantic non-sequitur (e.g. a
# camera driving an unrelated room) won't become sensible with more data, so it
# must survive rescans rather than be re-scored every cycle.
PATTERN_STATUS_QUALITY_REJECTED = "quality_rejected"

PATTERN_TYPE_TIME_BASED = "time_based"
PATTERN_TYPE_CORRELATION = "correlation"
PATTERN_TYPE_SEQUENCE = "sequence"

# Master off-switch for the proactive pattern-suggestion pipeline (detection →
# generation → "improvement" cards). Disabled: pattern suggestions infer intent
# from statistical co-occurrence, which is non-deterministic and produced noise
# (a motion sensor "causing" unrelated devices). The detection/generation code
# is kept but left idle; suggestions are rebuilt deterministically via the
# Insights check catalog. Flip to True (or delete this gate) when that lands.
PATTERN_SUGGESTIONS_ENABLED = False

# ── Insights: Layer 1 health monitoring ──────────────────────────────
# Deterministic, LLM-free observability over what HA itself can see
# (entities, devices, integrations). Runs off the shared state_changed tap
# plus a periodic aggregation tick. See health_monitor.py / health_store.py.
HEALTH_STORE_KEY = "selora_ai_health"
CONF_INSIGHTS_ENABLED = "insights_enabled"
CONF_INSIGHTS_INTERVAL = "insights_interval"
DEFAULT_INSIGHTS_INTERVAL = 900  # 15 min — health aggregation + insight pass
# Floor for the scan interval. A cleared/zero/negative/non-numeric value would
# otherwise reach ``async_track_time_interval`` and raise while creating the
# timer, aborting Insights startup — leaving Health shown as on but never
# scanning. Values below this fall back to the default.
MIN_INSIGHTS_INTERVAL = 60

# Detector thresholds
# Availability flapping: N available<->unavailable transitions inside the
# rolling window flags the entity as flapping.
HEALTH_FLAP_WINDOW_SECS = 900
HEALTH_FLAP_MIN_TRANSITIONS = 6
# Unavailable continuously for longer than this raises a signal.
HEALTH_UNAVAILABLE_GRACE_SECS = 300
# Offline continuously for longer than this and the device reads as gone for
# good — a decommissioned bulb, a returned speaker — rather than merely unplugged
# for the evening. The offline finding then offers to delete it (confirmed, and
# only when the owning integration actually supports device removal). Long
# enough that a holiday-length outage or a router swap can't surface the offer.
HEALTH_OFFLINE_REMOVABLE_SECS = 7 * 24 * 3600
# A media device (TV, speaker, streamer) reads ``unavailable`` whenever it is
# off or asleep, so its outage is not a fault: it is listed as standby, at no
# cost to the score, and only once it has been dark this long — a TV switched
# off for the evening isn't worth a line, a speaker silent for a whole day may
# have fallen off the network.
HEALTH_STANDBY_REPORT_SECS = 24 * 3600
# "Silent": an entity whose observed update cadence has lapsed. Flag when the
# age since last update exceeds baseline_cadence * multiplier, never under the
# floor. Most integrations only write a measurement when its value changes, so a
# steady reading looks exactly like a dead sensor: the floor has to outlast a
# night (illuminance at its minimum, a plug drawing 0 W) or every such sensor
# goes silent each evening and recovers each morning, swinging the score daily.
HEALTH_SILENT_MULTIPLIER = 6.0
HEALTH_SILENT_MIN_SECS = 24 * 3600
# Battery level (%) at or below this raises a battery_low signal.
HEALTH_BATTERY_LOW_PCT = 15

# Storage bounds
HEALTH_MAX_SIGNALS = 500
HEALTH_SIGNAL_RETENTION_DAYS = 30  # prune resolved signals older than this

# Signal kinds
HEALTH_KIND_UNAVAILABLE = "unavailable"
HEALTH_KIND_FLAPPING = "flapping"
HEALTH_KIND_SILENT = "silent"
HEALTH_KIND_STALE = "stale"
HEALTH_KIND_BATTERY_LOW = "battery_low"
HEALTH_KIND_INTEGRATION_ERROR = "integration_error"

# Severities (shared by signals and insights)
HEALTH_SEVERITY_INFO = "info"
HEALTH_SEVERITY_WARNING = "warning"
HEALTH_SEVERITY_CRITICAL = "critical"

# Health issue events (health_events.py): the Health view's device problems,
# announced on the bus for notification automations. Payload: HealthIssue.
EVENT_HEALTH_ISSUE_RAISED = "selora_ai_health_issue_raised"
EVENT_HEALTH_ISSUE_CLEARED = "selora_ai_health_issue_cleared"
# An issue is raised once a later audit still finds it at least this long after
# it first appeared, and cleared once it has been gone that long. Below the
# default scan interval, so the next scan confirms; one scan alone never does.
HEALTH_EVENT_CONFIRM_SECS = 600
HEALTH_ISSUES_UNIQUE_ID = "selora_ai_hub_health_issues"
HEALTH_PROBLEM_UNIQUE_ID = "selora_ai_hub_health_problem"
# Score bands the panel's gauge draws green (health-gauge.js): the home is
# healthy overall, so the Health problem entity stays off.
HEALTH_GOOD_BANDS = frozenset({"A", "B"})

# ── Insights: Layer 2 advisor ────────────────────────────────────────
INSIGHT_KIND_ISSUE = "issue"
INSIGHT_KIND_FIX = "fix"
INSIGHT_KIND_IMPROVEMENT = "improvement"
INSIGHT_MAX_STORED = 200

# ── Insights: export handoff to the Selora OS host ────────────────────
# The integration NEVER talks to Connect. It publishes an atomically-written,
# checksummed artifact under <config>/selora_ai/insights/; the Selora OS host
# copies it VM->host and owns the upload. Immutable numbered artifacts +
# atomic manifest pointer make the host's copy race-free by construction.
# v2 added the full home roster (integrations/devices/entities/automations)
# so the host + Connect can render "what's running, what's not" — not just
# the exception signals.
INSIGHTS_EXPORT_SCHEMA_VERSION = 2
# Safety ceiling on entity rows in the roster. gzip absorbs a big home, but a
# pathological install shouldn't produce an unbounded artifact. Truncation is
# logged (never silent) and flagged in the envelope's collection block.
INSIGHTS_ROSTER_MAX_ENTITIES = 5000
# Integrations whose entities/devices are inherently transient — BLE beacons and
# presence advertisements that HA materializes per detected device. They go
# "unavailable" simply when out of range, and are often not even the user's
# devices (a passing car's TPMS, a neighbour's tag). The health monitor excludes
# them from offline-device detection; the roster flags each such device
# (RosterDevice.transient) so consumers can drop them from the "needs attention"
# tally and the default device view.
#
# Scope is deliberately *presence/proximity* integrations, which materialize a
# device per advertisement they happen to hear. Passive BLE **sensor** readers
# (``ble_monitor`` and friends) are excluded on purpose: they expose permanent
# household hardware — Xiaomi/ATC thermometers, plant sensors, SwitchBot meters —
# whose devices the user does want in the attention tally, so a dead battery
# surfaces instead of being silently filtered out.
TRANSIENT_INTEGRATIONS = frozenset(
    {
        "ibeacon",
        "private_ble_device",
        "bluetooth_le_tracker",
        "bermuda",
    }
)
# Path parts under hass.config.config_dir.
INSIGHTS_EXPORT_PATH_PARTS = ("selora_ai", "insights")
INSIGHTS_EXPORT_ARTIFACT_DIR = "exports"
INSIGHTS_EXPORT_MANIFEST_NAME = "manifest.json"
# Marker the HOST drops into the export dir to opt in. Absent -> the
# integration writes nothing (self-hosted installs stay clean; the
# integration can't otherwise detect it's running on Selora OS).
INSIGHTS_EXPORT_MARKER_NAME = ".export_enabled"
INSIGHTS_EXPORT_TMP_PREFIX = ".tmp-"
CONF_INSIGHTS_EXPORT_CADENCE = "insights_export_cadence_seconds"
DEFAULT_INSIGHTS_EXPORT_CADENCE = 900
CONF_INSIGHTS_EXPORT_RETENTION = "insights_export_retention"
DEFAULT_INSIGHTS_EXPORT_RETENTION = 3
# Host treats "manifest not advancing past next_expected_at + grace" as a
# health signal ("HA up but Selora AI silent"). Grace = N * cadence.
INSIGHTS_EXPORT_STALE_GRACE_MULTIPLIER = 2

CONFIDENCE_HIGH = 0.75
CONFIDENCE_MEDIUM = 0.50

# ── Causality Guardrails ─────────────────────────────────────────────
# Maximum allowed standard deviation of delay (seconds) for a correlation
# to be considered causal. High variance suggests coincidence.
CAUSALITY_MAX_DELAY_STDDEV = 60.0
# Minimum ratio of directional consistency (A→B vs B→A) to treat as causal.
CAUSALITY_MIN_DIRECTIONALITY = 0.65
# Extra penalty multiplier applied when directionality is below the minimum.
# Ensures bidirectional (common-cause) patterns are penalised harder than the
# raw ratio alone would achieve.
CAUSALITY_DIRECTIONALITY_PENALTY = 0.8

# How long a dismissed suggestion suppresses re-surfacing of the same pattern
DISMISSAL_SUPPRESSION_WINDOW_DAYS = 7

SIGNAL_PROACTIVE_SUGGESTIONS = f"{DOMAIN}_proactive_suggestions"
SIGNAL_SCENE_DELETED = f"{DOMAIN}_scene_deleted"
SIGNAL_SCENE_REFRESHED = f"{DOMAIN}_scene_refreshed"
SIGNAL_SCENE_RESTORED = f"{DOMAIN}_scene_restored"
# Fired after Insights startup and after each health scan so the Home Health
# sensor refreshes immediately (its store is wired after the sensor platform is
# forwarded, so it would otherwise read a falsely-healthy 100 until its poll).
SIGNAL_INSIGHTS_UPDATED = f"{DOMAIN}_insights_updated"

# ── Selora Connect (OAuth 2.0) ────────────────────────────────────────
CONF_SELORA_CONNECT_ENABLED = "selora_connect_enabled"
CONF_SELORA_CONNECT_URL = "selora_connect_url"
CONF_SELORA_INSTALLATION_ID = "selora_installation_id"
CONF_SELORA_JWT_KEY = "selora_jwt_key"  # base64-encoded per-installation derived key
CONF_SELORA_MCP_URL = (
    "selora_mcp_url"  # MCP endpoint URL (e.g. https://mcp-xxx.selorabox.com/api/selora_ai/mcp)
)
SELORA_JWT_ALGORITHM = "HS256"
DEFAULT_SELORA_CONNECT_URL = "https://connect.selorahomes.com"
SELORA_JWT_ISSUER = DEFAULT_SELORA_CONNECT_URL  # default; overridden by entry data
SELORA_JWT_MAX_SIZE = 8192  # bytes — reject tokens larger than this before decode
SELORA_JWT_LEEWAY_SECONDS = 30  # clock skew tolerance for exp/nbf
SELORA_ADMIN_ROLES = frozenset({"owner", "member"})
SELORA_JWT_WRITE_SCOPE = "mcp:write"  # presence in JWT scope claim grants write access

# ── Selora Connect credentials, per feature ───────────────────────────
#
# Each remote-access feature Connect provisions carries its OWN Pangolin
# resource with its OWN ``key_epoch``, so each derives its OWN signing key and
# is validated under its OWN audience and scope prefix. A feature that borrowed
# another's shape would have its credentials derived from another feature's key
# at another feature's epoch: rotating that epoch, or disabling that feature,
# would silently revoke this one — which is precisely the coupling a separate
# resource is bought to avoid.
#
# The two must therefore REJECT each other's tokens, and there are three
# independent reasons a cross-path token fails: a different derived key fails
# the signature, a different audience fails ``jwt.decode``, and a different
# scope prefix fails the grant check. All three are load-bearing — the audience
# and scope checks are what still refuse an Alexa token on the MCP path if
# Connect ever derives both from one secret.
SELORA_JWT_AUDIENCE_MCP = "selora-mcp"
SELORA_JWT_SCOPE_PREFIX_MCP = "mcp:"
SELORA_JWT_AUDIENCE_ALEXA = "selora-alexa"
SELORA_JWT_SCOPE_PREFIX_ALEXA = "alexa:"

# The Alexa credential block, delivered into the config entry by Selora OS
# (and by Connect's alexa-auth-config on the linking path). It arrives whole or
# not at all — the OS treats a block missing any member as unusable and injects
# nothing — so an absent set means Alexa is not linked, and a partial one is
# not a shape this has to reconstruct.
#
# The audience and scope travel WITH the key rather than being compiled in, so
# the three cannot drift apart across a fleet that updates at its own pace: a
# hub holding last release's audience against this release's key would reject
# every directive while looking perfectly configured. The constants below stay
# as the fallback for an entry provisioned before these keys existed.
#
# The issuer is the one that cannot be inferred. Connect mints ``iss`` with
# exactly this value and it is NOT ``CONF_SELORA_CONNECT_URL``: a hub whose
# config arrived over a different hostname would refuse every directive while
# holding a perfectly correct key, and the failure would look like a bad key.
CONF_SELORA_ALEXA_JWT_KEY = "selora_alexa_jwt_key"
CONF_SELORA_ALEXA_AUDIENCE = "selora_alexa_audience"
CONF_SELORA_ALEXA_SCOPE = "selora_alexa_scope"
CONF_SELORA_ALEXA_ISSUER = "selora_alexa_issuer"

# ── Selora AI Gateway (LLM via OAuth) ───────────────────────────────
# OAuth-protected LLM provider hosted by Selora. The flow:
#   1. User clicks "Selora AI Cloud" → opens consent popup at Connect's
#      /oauth/aigw/authorize. The integration sends no install_id;
#      Connect picks the home from the signed-in user (auto when
#      there's exactly one Selora Hub, picker when 2+, free plan
#      otherwise).
#   2. After approval, Connect redirects back with a code; we exchange
#      it for a short-lived RS256 JWT (access_token) and an opaque
#      refresh token. Tokens are stored in the config entry.
#   3. The provider sends `Authorization: Bearer <jwt>` to Connect's
#      OpenAI-compatible AI Gateway proxy. Quota and any installation
#      binding live in the JWT — no client-supplied header, no `model`
#      in the body (the gateway picks and overwrites it server-side).
#      Refresh runs in-line when the access token nears expiry.
CONF_AIGATEWAY_ACCESS_TOKEN = "aigateway_access_token"  # short-lived RS256 JWT
CONF_AIGATEWAY_REFRESH_TOKEN = "aigateway_refresh_token"  # opaque "aigw_..." token
CONF_AIGATEWAY_EXPIRES_AT = "aigateway_expires_at"  # unix timestamp (float)
CONF_AIGATEWAY_USER_EMAIL = "aigateway_user_email"  # for display, not auth
CONF_AIGATEWAY_USER_ID = "aigateway_user_id"  # for display, not auth
CONF_AIGATEWAY_CLIENT_ID = "aigateway_client_id"  # public OAuth client id (== redirect_uri)

AIGATEWAY_OAUTH_SCOPE = "ai-gateway"
AIGATEWAY_AUTHORIZE_PATH = "/oauth/aigw/authorize"
AIGATEWAY_TOKEN_PATH = "/oauth/aigw/token"
AIGATEWAY_CHAT_COMPLETIONS_PATH = "/api/v1/ai-gateway/v1/chat/completions"
# Capability advertisement for the server-side-routed model (vision support
# etc.). The gateway picks the chat model from admin config, so the client
# can't know its capabilities statically — it asks. A gateway that predates
# the endpoint 404s → treated as "no vision".
AIGATEWAY_CAPABILITIES_PATH = "/api/v1/ai-gateway/v1/capabilities"
# Typed answers to fixed questions (OpenAI's /v1/decisions, passed through):
# a probability per question, no generated text. Offered only when the
# capabilities answer says supports_decisions.
AIGATEWAY_DECISIONS_PATH = "/api/v1/ai-gateway/v1/decisions"
# A decision gates a chat turn, so it gets a short leash: past this the turn
# goes on without it rather than waiting on it.
AIGATEWAY_DECISIONS_TIMEOUT_S = 3.0
# Re-ask at most this often; the admin model changes rarely and get_config
# fires on every panel load.
AIGATEWAY_CAPABILITIES_TTL_S = 900.0
# After a failed capabilities fetch: soon, but not on every panel load.
AIGATEWAY_CAPABILITIES_RETRY_S = 60.0
# Refresh the access token if fewer than this many seconds remain. Generous
# enough that long-running requests don't get a 401 mid-flight.
AIGATEWAY_REFRESH_LEEWAY_SECONDS = 120

# ── Selora MCP Tokens (local API keys) ───────────────────────────────
MCP_TOKEN_STORE_KEY = f"{DOMAIN}.mcp_tokens"
MCP_TOKEN_STORE_VERSION = 1
# The AI apps that connected over MCP lately, for the Health tab's "Ask <app>".
MCP_SEEN_APPS_STORE_KEY = f"{DOMAIN}.mcp_seen_apps"
MCP_SEEN_APPS_STORE_VERSION = 1
MCP_SEEN_APPS_DAYS = 30
MCP_SEEN_APPS_MAX = 10
MCP_TOKEN_PREFIX = "smt_"
MCP_TOKEN_MAX_COUNT = 50
MCP_TOKEN_PERMISSION_READ_ONLY = "read_only"
MCP_TOKEN_PERMISSION_ADMIN = "admin"
MCP_TOKEN_PERMISSION_CUSTOM = "custom"
MCP_TOKEN_VALID_PERMISSIONS = frozenset(
    {MCP_TOKEN_PERMISSION_READ_ONLY, MCP_TOKEN_PERMISSION_ADMIN, MCP_TOKEN_PERMISSION_CUSTOM}
)

# ── Command Approval Store ───────────────────────────────────────────
# Persistent allowlist of services the user has approved for chat-driven
# execution. Services not in the SAFE allowlist (light, switch, scene…)
# but classified as REVIEW (tts, notify, lock.unlock, script, …) prompt
# the user once and can be granted persistently from here. See
# llm_client.command_policy and approval_store.
APPROVAL_STORE_KEY = f"{DOMAIN}.command_approvals"
APPROVAL_STORE_VERSION = 1

# Risk levels surfaced on command_approval bubbles.
APPROVAL_RISK_LOW = "low"
APPROVAL_RISK_MEDIUM = "medium"
APPROVAL_RISK_HIGH = "high"
APPROVAL_VALID_RISK_LEVELS = frozenset(
    {APPROVAL_RISK_LOW, APPROVAL_RISK_MEDIUM, APPROVAL_RISK_HIGH}
)

# Grant scopes the user can choose from in the approval card.
APPROVAL_SCOPE_ONCE = "once"
APPROVAL_SCOPE_SESSION = "session"
APPROVAL_SCOPE_ALWAYS = "always"
APPROVAL_SCOPE_DENY = "deny"
APPROVAL_VALID_SCOPES = frozenset(
    {
        APPROVAL_SCOPE_ONCE,
        APPROVAL_SCOPE_SESSION,
        APPROVAL_SCOPE_ALWAYS,
        APPROVAL_SCOPE_DENY,
    }
)


# ── Command policy overrides (evaluation harnesses) ─────────────────
# Two entry options that relax the command-execution policy. Both
# default to ON (fully enforced) and nothing in the shipped UI sets
# them — they exist so an automated harness can measure the MODEL
# rather than the policy layer in front of it.
#
# Without them the benchmark cannot distinguish a working model from a
# stub that refuses everything: every case needing a real state change
# is answered by the approval card or the allowlist rejection, so a
# scripted "I am not going to do that" scores identically to a GPU
# serving the real weights on the identical set of cases.
#
# They are deliberately absent from ``strings.json``, the options flow
# and the settings panel. A homeowner turning these on from a UI would
# be removing the reason an unattended unlock asks first; a harness
# setting them in ``config_entry_options`` has already accepted that.
#
# Neither switches off ``_BLOCKED_SERVICES`` (``homeassistant.stop``,
# ``python_script.exec``, …) or the remote ``media_content_id`` guard.
# Those are a denylist and an SSRF check, not the safe-command
# allowlist, and no dataset case needs them.

# When False, a REVIEW-bucket call (lock.*, alarm_*, vacuum.*, tts.*, a
# cover whose device_class is garage/door/gate) executes immediately
# instead of being held behind a ``command_approval`` card. Shape
# validation still runs — only the "wait for a human" step is dropped.
CONF_COMMAND_APPROVAL_REQUIRED = "command_approval_required"
DEFAULT_COMMAND_APPROVAL_REQUIRED = True

# When False, the curated safe-command tables stop bounding which
# services may run: a domain with no entry (``todo``), a verb with no
# entry (``media_player.select_source``), and a data key outside the
# per-service set are all accepted, and the entity snapshot stops being
# restricted to COLLECTOR_DOMAINS so the model can see and target the
# entities those services act on.
CONF_COMMAND_ALLOWLIST_ENABLED = "command_allowlist_enabled"
DEFAULT_COMMAND_ALLOWLIST_ENABLED = True

# When False, ``_convert_slim_shape`` stops consulting its deterministic
# overrides and the local model's own text is what gets parsed.
#
# Those overrides are a reliability net under a 1.7B and the right thing
# to ship — nothing here suggests moving the default. What they also do
# is answer BEFORE the model's text is read, from the user's sentence
# alone, so a responder that never acts still turns the vacuum on. A
# control stub took 76.7% of assist-mini that way (30 cases, seed 1729),
# failing only on `lock` and `valve` — the two domains with no handler in
# ``providers/selora_local/commands/``. The correlation with handler
# coverage was total, which is the finding: with the net in place the
# benchmark scores the net, so a retrain could regress badly and most
# domains would not move.
#
# Named for the MECHANISM, not for commands. The override tuple opens
# with question handlers (``_maybe_state_filter_envelope``,
# ``_maybe_single_state_envelope``, ``_maybe_measurement_value_envelope``,
# ``_maybe_calendar_question_envelope``), so the questions dataset is
# very likely in the same position — unmeasured as yet. One switch
# covers both, and a narrower name would misdescribe half of what it
# turns off.
CONF_COMMAND_HANDLERS_ENABLED = "command_handlers_enabled"
DEFAULT_COMMAND_HANDLERS_ENABLED = True
