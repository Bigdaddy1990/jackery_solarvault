"""Constants for the Jackery SolarVault integration.

Transport Layer Architecture (MANDATORY — DO NOT VIOLATE):

    Layer 3 = HTTP / Cloud API  → PRIMARY control + data path
    Layer 4 = BLE               → FALLBACK for commands + live data
    Layer 5 = MQTT              → DATA SOURCE + command transport (never sole
    coordinator)

Rules:
  - HTTP/API is ALWAYS the primary control path (self.api.* methods).
  - BLE is the first fallback (_async_publish_command_ble_first).
  - MQTT is NEVER the sole way to control the device.
  - MQTT buttons have DIFFERENT sub-commands than HTTP/API.
  - Do NOT remove MQTT from button paths — it is required with HTTP fallback.
  - Never merge HTTP and MQTT command body formats.
"""

import logging
import re
from typing import Final

_LOGGER = logging.getLogger(__name__)
DOMAIN: Final = "jackery_solarvault"
MANUFACTURER: Final = "Jackery"
# Family-neutral device_info model fallback. SolarVault and its predecessor
# HomePower are the same device family; a unit that reports no model/name must
# not be mislabelled with the bare "SolarVault" brand. Manufacturer already
# carries "Jackery", so the model string omits it.
DEFAULT_DEVICE_MODEL_FALLBACK: Final = "SolarVault / HomePower"


# --- API ---------------------------------------------------------------------
BASE_URL: Final = "https://iot.jackeryapp.com"
LOGIN_PATH: Final = "/v1/auth/login"


# Automatic HTTP re-login is independent of MQTT/BLE reconnect state.
AUTH_AUTO_RELOGIN_COOLDOWN_SEC: Final[int] = 60

# API timeouts. Login uses a longer budget than the polling requests because
# hybrid AES+RSA-login plus chained credential fetches takes noticeably longer
# than GET /v1/device/* reads (which are served from a cache on Jackery's side).
LOGIN_TIMEOUT_SEC: Final = 60
_HTTP_RETRY_ATTEMPTS = 3
_HTTP_RETRY_BACKOFF_SEC = (0.5, 2.0, 5.0)
HTTP_RETRY_ATTEMPTS: Final = _HTTP_RETRY_ATTEMPTS
HTTP_RETRY_BACKOFF_SEC: Final = _HTTP_RETRY_BACKOFF_SEC

# Diagnostics export schema version (bump on breaking diagnostics-shape changes).
DIAGNOSTICS_SCHEMA_VERSION: Final = 2
LOGIN_AES_SEED_LEN: Final = 16
LOGIN_AES_KEY_LEN: Final = 24
# --- Jackery Cloud MQTT -----------------------------------------------------
MQTT_HOST: Final = "emqx.jackeryapp.com"
MQTT_PORT: Final = 8883
MQTT_KEEPALIVE_SEC: Final = 60
# Track topic names with a sensible upper bound so a misconfigured broker
# (foreign neighbours publishing on the same LAN) cannot explode memory.
LOCAL_MQTT_MAX_TOPIC_NAMES: int = 256
# Guardrail for unexpectedly large broker payloads.
LOCAL_MQTT_MAX_PAYLOAD_BYTES: int = 128 * 1024
# hass.data runtime key for the per-entry direct local-MQTT client. Single
# source so __init__.py (writer) and local_mqtt.py (reader) cannot diverge.
LOCAL_MQTT_RUNTIME_KEY: Final = "local_mqtt_client"
# Default exact topic for the shared local telemetry export.
# Local broker filters are never mixed with the cloud ``hb/app/*`` tree.
LOCAL_MQTT_DEFAULT_TOPIC: Final = "homeassistant"
# Native Shelly RPC status pushes observed in the shared Home Assistant broker.
# Subscribe to this exact topic only. The adapter filters high-rate BLE scan
# events and unrelated RPC sources before they reach shared ingest.
SHELLY_RPC_EVENT_TOPIC: Final = "homeassistant/events/rpc"

# Reconnect-Backoff des lokalen MQTT-Subscribers. Ohne diese Schleife beendete
# ein einziger Connect-/Subscribe-Fehler den Runner endgueltig und der Layer
# blieb bis zum naechsten Integrations-Reload tot (RX-Zaehler dauerhaft 0).
LOCAL_MQTT_RECONNECT_INITIAL_SEC: Final = 5.0
LOCAL_MQTT_RECONNECT_MAX_SEC: Final = 300.0
LOCAL_MQTT_RECONNECT_FACTOR: Final = 2.0
_HOME_ASSISTANT_EVENT_HEAD_BYTES: int = 1024
_LOCAL_MQTT_JACKERY_MARKER_KEYS = {
    "actionId",
    "batSoc",
    "body",
    "cmd",
    "data",
    "devId",
    "devSn",
    "deviceId",
    "deviceSn",
    "gridInPw",
    "gridOutPw",
    "messageType",
    "payload",
    "pvPw",
    "sn",
    "soc",
}


# How long the integration tolerates silence on the MQTT subscription
# before flagging it as stale in diagnostics. Real Jackery devices send
# at least one heartbeat every ~30 s; minutes of silence is a strong
# signal the broker subscription is broken even though the TCP socket
# is still open.
MQTT_SILENT_THRESHOLD_SEC: Final = 120

# How long a battery pack may report ``commState=0`` (offline) before the
# coordinator removes it from PAYLOAD_BATTERY_PACKS. The Jackery cloud
# never explicitly emits "pack-removed"; a pack that has been physically
# unplugged simply stops appearing in MQTT updates while sometimes being
# echoed on HTTP for a while. 30 days covers seasonal off-line periods
# (e.g. backup packs that hibernate over the summer) so a temporarily
# disconnected pack is not removed and re-added on every cycle, while
# permanently-removed packs are still cleaned up within a month.
BATTERY_PACK_STALE_THRESHOLD_SEC: Final = 30 * 24 * 3600

# SolarVault BLE setters can echo their notify ACK later than the old 5s
# window. Keep the default below HA's common 30s task/unload thresholds while
# avoiding false MQTT fallbacks during normal GATT latency.
# Increased from 15s to 30s per Owner live-verified BLE transport stability fix
# (P2-1): GATT ACK often arrives 18-25s after write due to peripheral
# processing + ESPHome proxy round-trip.
# Further increased to 45s to account for edge cases with slow ESPHome
# proxy round-trips and peripheral processing delays under load.
DEFAULT_BLE_ACK_TIMEOUT_SEC: Final = 45.0

# Internal field name used by the coordinator to remember when a pack
# last reported as online. Not exposed as an entity attribute.
PACK_FIELD_LAST_SEEN_AT: Final = "_last_seen_at"

# Internal field name used by the coordinator to remember when a non-battery
# subdevice (smart plug, generic sub-device) last appeared in any merge
# touch -- a partial MQTT/BLE/shadow update mentioning the accessory's
# serial counts as proof-of-life. Not exposed as an entity attribute.
# Mirrors PACK_FIELD_LAST_SEEN_AT so an app-side unbind eventually ages the
# ghost entry out of coordinator.data instead of persisting forever
# (F-SW3-A2).
SUBDEVICE_FIELD_LAST_SEEN_AT: Final = "_last_seen_at"

# When the REST token/session rotates frequently (for example because the
# mobile app logs in at the same time), rebuilding MQTT credentials on every
# poll can create reconnect churn. Throttle reconnect attempts a little.
MQTT_RECONNECT_THROTTLE_SEC: Final = 90
MQTT_TRANSIENT_BACKOFF_STEPS_SEC: Final[tuple[int, ...]] = (2, 5, 10)
MQTT_CONNECT_BACKOFF_STEPS_SEC: Final[tuple[int, ...]] = (5, 10, 30)
# Freshness window: an MQTT frame newer than this marks the MQTT channel as
# live. Field selection and diagnostics use freshness after independent
# acquisition; fresh Local MQTT never pauses Cloud MQTT, HTTP or BLE polling.
MQTT_LIVE_THRESHOLD_SEC: Final = 15
# Consecutive CONNACK auth rejections (rc=4/5/134/135) at this threshold are
# logged loudly by the MQTT client. They do not trigger HA reauth by themselves:
# the official Jackery app can rotate broker sessions while HTTP credentials
# remain valid, so the coordinator pauses MQTT and keeps HTTP polling alive.
# When the broker rejects credentials with CONNACK rc=4/5/134/135, the most
# likely cause is that the official Jackery app just logged in with the same
# ``<userId>@APP`` clientId and the broker rotated our credentials. Reconnect-
# storms in that situation only deepen the conflict, so the coordinator pauses
# MQTT entirely for ``MQTT_APP_CONFLICT_PAUSE_SEC`` after every rejection and
# falls back to HTTP polling. The probe-reconnect after the pause confirms
# whether the conflict cleared (app went offline / token settled). HA reauth is
# left to HTTP auth failures; MQTT-only rejection must not stop the integration.
MQTT_APP_CONFLICT_PAUSE_SEC: Final = 60
# Persisted MQTT-session-cache dict keys. Used by mqtt_session_cache.py to
# read/write the JSON row that survives reloads and pins down the macId the
# device was last authenticated with — required so reconnects do not flip the
# clientId between cycles.
MQTT_SESSION_MAC_ID: Final = "mac_id"
MQTT_SESSION_MAC_ID_SOURCE: Final = "mac_id_source"
MQTT_SESSION_SEED_B64: Final = "seed_b64"
MQTT_SESSION_USER_ID: Final = "user_id"

# Home Assistant Store schemas used by the client caches. Keeping these names
# here prevents cache readers, writers and migrations from silently diverging.
CACHE_STORAGE_VERSION: Final = 1
CACHE_ENTRIES_KEY: Final = "entries"
DISCOVERY_CACHE_STORAGE_KEY: Final = f"{DOMAIN}.discovery_cache"
DISCOVERY_CACHE_DEVICE_INDEX_KEY: Final = "device_index"
LOCAL_DAILY_CACHE_STORAGE_KEY: Final = f"{DOMAIN}.local_daily_cache"
LOCAL_DAILY_CACHE_DAY_KEY: Final = "day"
LOCAL_DAILY_CACHE_VALUES_KEY: Final = "values"
LOCAL_DAILY_CACHE_FULL_DAY_METRICS_KEY: Final = "full_day_metrics"
# Persisted snapshot keys — renaming one silently discards a user's stored
# day history, so they stay verbatim as written by earlier releases.
LOCAL_DAILY_CACHE_COMPLETED_DAYS_KEY: Final = "completed_days"
LOCAL_DAILY_CACHE_COMPLETE_DAYS_KEY: Final = "complete_days"
LOCAL_DAILY_CACHE_LAST_DELTAS_KEY: Final = "last_deltas"
# Retention for the completed-day history: one calendar month plus a few days
# of slack, so a month period can still be rebuilt from cached daily deltas.
LOCAL_DAILY_CACHE_HISTORY_DAYS: Final = 35
MQTT_SESSION_CACHE_STORAGE_KEY: Final = f"{DOMAIN}.mqtt_session_cache"
MQTT_SESSION_CACHE_CACHED_AT_KEY: Final = "cached_at"
MQTT_SESSION_CACHE_EXPIRES_AT_KEY: Final = "expires_at"
MQTT_SESSION_CACHE_CLOCK_SKEW_SEC: Final = 300.0
MQTT_SESSION_SEED_LEN: Final = 32

# Third-party MQTT bridge config. Surfaced in the
# options/reconfigure flow so the device can be told to publish telemetry to
# a local MQTT broker. The bridge is opt-in. Actual broker credentials must
# come from user input via the config flow, never from hard-coded constants.
CONF_THIRD_PARTY_MQTT_ENABLE: Final = "third_party_mqtt_enable"
DEFAULT_THIRD_PARTY_MQTT_ENABLE: Final = False
CONF_THIRD_PARTY_MQTT_IP: Final = "third_party_mqtt_ip"
DEFAULT_THIRD_PARTY_MQTT_IP: Final = ""
CONF_THIRD_PARTY_MQTT_PORT: Final = "third_party_mqtt_port"
DEFAULT_THIRD_PARTY_MQTT_PORT: Final = 1883
CONF_THIRD_PARTY_MQTT_USERNAME: Final = "third_party_mqtt_username"
DEFAULT_THIRD_PARTY_MQTT_USERNAME: Final = ""
CONF_THIRD_PARTY_MQTT_PASSWORD: Final = "third_party_mqtt_password"
DEFAULT_THIRD_PARTY_MQTT_PASSWORD: Final = ""
CONF_THIRD_PARTY_MQTT_TOKEN: Final = "third_party_mqtt_token"
# Party token is app-generated; the integration must fill it and must never
# surface it to the user.
DEFAULT_THIRD_PARTY_MQTT_TOKEN: Final = ""
CONF_THIRD_PARTY_MQTT_TOPIC_FILTER: Final = "third_party_mqtt_topic_filter"
CONF_THIRD_PARTY_MQTT_QOS: Final = "third_party_mqtt_qos"
DEFAULT_THIRD_PARTY_MQTT_TOPIC_FILTER: Final = LOCAL_MQTT_DEFAULT_TOPIC
DEFAULT_THIRD_PARTY_MQTT_QOS: Final = 0

DEFAULT_BLE_CONNECT_TIMEOUT_SEC: float = 20.0
# BLE-first command writes ensure a connection for the command's own device_id
# before the GATT write (the write path returns False — "BLE command
# unavailable" — when no client is keyed by that device_id). Kept short so a
# button press falls back to MQTT quickly when BLE is genuinely down; an
# already-live keep-alive connection resolves instantly with no added latency
# (owner live capture 2026-07-05: every BLE write fell back because
# ensure_connected was skipped, connect_timeout_sec defaulted to 0).
# Increased from 4s to 8s to allow ESPHome proxy connection establishment
# before the GATT write timeout.
BLE_COMMAND_CONNECT_TIMEOUT_SEC: float = 8.0
# Setup/reload login resilience. OptionsFlowWithReload reloads the whole entry
# on every options change, and each reload re-runs ``api.async_login()``. On a
# single-session Jackery account a reload that races the mobile app (or a burst
# of option toggles) can get a transient JackeryAuthError / rate-limit — which
# previously escalated straight to ConfigEntryAuthFailed and paused polling with
# a reauth prompt. The poll path already tolerates one transient 401; setup must
# too. Retry a few times with backoff before treating the rejection as a real
# credential failure (owner: "reauth must not pause polling").
SETUP_LOGIN_MAX_ATTEMPTS: Final[int] = 3
SETUP_LOGIN_RETRY_DELAY_SEC: Final[float] = 3.0
# Hard ceiling for one coordinator update cycle. A single await inside the poll
# that never returns (a stuck aiohttp read, an SSL drop with no client timeout,
# a wedged transport) would otherwise stall HA's DataUpdateCoordinator forever —
# it never schedules the next refresh until the current one returns, so polling
# silently "hangs". Bounding the cycle turns a hang into an UpdateFailed that HA
# logs and reschedules on the normal interval. Generous vs the ~15 s cadence so
# a merely slow cycle never trips it (owner: recurring "polling festhängt").
COORDINATOR_UPDATE_TIMEOUT_SEC: Final[float] = 90.0
# Hard ceiling for tearing the coordinator down on unload. Transport teardown
# (a bleak GATT disconnect to an unresponsive ESP32 BT-proxy, an aiomqtt broker
# disconnect, or a background task wedged in an un-cancellable getaddrinfo)
# previously blocked ``async_unload_entry`` for ~78 s — which stalled every
# options-triggered reload and froze polling for that whole window (owner live
# capture 2026-07-05). Bounding it turns a hung teardown into a logged warning;
# the unload proceeds and the OS/GC reclaims any straggler.
COORDINATOR_SHUTDOWN_TIMEOUT_SEC: Final[float] = 10.0
#: Initial minimum spacing between GATT connect attempts per device.
#: ESPHome BT-proxies are known to crash under rapid connect/disconnect
#: cycles (8 stored ``esp32.crash`` reports delivered 2026-07-03
#: 22:33:41 local when the proxy reconnected after a reboot). 30 s
#: matches the previous fixed reconnect delay, so the normal reconnect
#: cadence is unchanged — the backoff only slows things down further
#: when connects keep failing.
BLE_CONNECT_BACKOFF_INITIAL_SEC: Final[float] = 30.0
#: Cap for the exponential connect backoff (initial, doubled, cap).
BLE_CONNECT_BACKOFF_MAX_SEC: Final[float] = 600.0
#: Hard timeout for ``async_stop()`` to wait for in-flight connection
#: runners to honour cancellation. HA's shutdown sequence reports tasks
#: that exceed its own per-integration timeout (typically 30 s for
#: ``async_unload_entry``) — keep this well below that so the listener
#: never becomes the reason a shutdown logs "tasks still pending".
BLE_STOP_TIMEOUT_SEC: Final[float] = 5.0
# ---------------------------------------------------------------------------
# Wire-format constants
# ---------------------------------------------------------------------------

# Device/statistic endpoint group

# Experimental write endpoint observed in the app traffic.
# The max-power endpoint was captured but only failed responses (code 10600)
# have been seen so far. It might be a history log rather than the live setter.

# Legacy endpoint used by Explorer portables — kept as fallback only

# Crypto material extracted from the Jackery app (iOS+Android both use these)

# --- Android app headers --------------------
# NB: iOS headers (platform=1) returned empty device lists on a SolarVault-only
# account. Android headers (platform=2) return data on /v1/device/property.


# --- Config / Options --------------------------------------------------------
# Experimental BLE transport.
# When enabled, the coordinator subscribes to GATT notify on each known
# SolarVault and surfaces the decoded/raw frames in diagnostics
# client/ble.py for the wire-format reference.
#: Magic prefix that every plaintext frame starts with.
BLE_FRAME_MAGIC: str = "DFED"
#: Protocol version following the magic. Constant in the app's
#: ``BLE_SEND_DATA_FORMAT_HEX = "DFED0001%s%s%s%s0001%s%s"``.
BLE_FRAME_VERSION: str = "0001"
#: Payload-type marker between the header block and the chunk length.
BLE_FRAME_PAYLOAD_MARKER: str = "0001"
#: Length in hex characters of every fixed-width 16-bit field.
_HEX16_WIDTH: int = 4
HEX16_WIDTH: Final = _HEX16_WIDTH
#: Key lengths (in bytes) accepted by the BLE crypto helpers.
#:
#: PROTOCOL.md originally documented a fixed 32-byte AES-256 key, but a
#: synthetic 16-byte fixture demonstrates the supported AES-128 key
#: size (``base64.b64decode("MDEyMzQ1Njc4OWFiY2RlZg==")``
#: → ``0123456789abcdef``). The Jackery app's smali ``bb/a`` accepts either
#: width because ``Cipher.getInstance("AES/CBC/PKCS7Padding")`` selects
#: AES-128 or AES-256 from the key length implicitly. Both are listed here
#: so callers can pick the right one without hard-coding either.
BLE_AES_KEY_LEN_AES128: int = 16
BLE_AES_KEY_LEN_AES256: int = 32
#: Tuple of accepted key lengths, used for input validation.
BLE_AES_KEY_LENGTHS: tuple[int, ...] = (
    BLE_AES_KEY_LEN_AES128,
    BLE_AES_KEY_LEN_AES256,
)
#: AES-CBC IV length in bytes.
BLE_AES_IV_LEN: int = 16
#: GATT service UUID advertised by the SolarVault BLE radio.
BLE_SERVICE_UUID: str = "0000bdee-0000-1000-8000-00805f9b34fb"
#: Write-without-response characteristic (app -> device).
BLE_WRITE_CHAR_UUID: str = "0000ee01-0000-1000-8000-00805f9b34fb"
#: Notify characteristic (device -> app); needs CCCD ``0x2902`` enabled.
BLE_NOTIFY_CHAR_UUID: str = "0000ee02-0000-1000-8000-00805f9b34fb"
#: Bluetooth SIG company identifier under which the SolarVault advertises
#: its serial number in the manufacturer-data field.
BLE_MANUFACTURER_ID: int = 0x4802  # 18434 decimal — confirmed via live scan
# ---------------------------------------------------------------------------
# Observed binary frame layout (device → app notify on char 0xEE02)
# ---------------------------------------------------------------------------

# Live capture 2026-05-16 against a SolarVault 3 Pro Max (via an ESPHome BLE
# proxy) gave the *real* wire format. The earlier smali reconstruction stored
# header fields as ASCII hex; what actually goes over the air is the same
# logical fields but **packed as big-endian binary** inside the encrypted
# payload. The 16-byte IV is plaintext-prefixed to every frame.

# Wire structure (after :func:`aes_decrypt`):

#   bytes 0..1   magic  = 0xDFED
#   bytes 2..3   0x0064 (constant in every observed frame — possibly
#                       a protocol-version / framing-version marker)
#   bytes 4..5   frame_index  (big-endian uint16, 1-based)
#   bytes 6..7   chunk_count  (big-endian uint16)
#   bytes 8..9   flags / actionId hint (purpose not yet pinned; the
#                       decoded JSON also carries ``cmd``, so this is
#                       redundant for routing)
#   bytes 10..11 ble_cmd      (big-endian uint16; matches MQTT cmd:
#                       107 = DevicePropertyChange, 121 = ControlCombine,
#                       110 = QuerySubDeviceGroupProperty, etc.)
#   bytes 12..13 payload-type marker = 0x0001
#   bytes 14..15 body_length  (big-endian uint16, bytes in ``body``)
#   bytes 16..16+body_length   body — JSON for SolarVault telemetry
#   final 4 bytes              trailer (probable CRC-32; not yet
#                              re-derived from any documented helper —
#                              treated as opaque on decode for now)
_BINARY_FRAME_HEADER_LEN: int = 16
_BINARY_FRAME_TRAILER_LEN: int = 4
_BINARY_FRAME_MAGIC_BE: bytes = b"\xdf\xed"
_BINARY_FRAME_VERSION_BE: bytes = b"\x00\x64"
_BINARY_FRAME_PAYLOAD_MARKER_BE: bytes = b"\x00\x01"
BINARY_FRAME_HEADER_LEN: Final = _BINARY_FRAME_HEADER_LEN
BINARY_FRAME_TRAILER_LEN: Final = _BINARY_FRAME_TRAILER_LEN
BINARY_FRAME_MAGIC_BE: Final = _BINARY_FRAME_MAGIC_BE
BINARY_FRAME_VERSION_BE: Final = _BINARY_FRAME_VERSION_BE
BINARY_FRAME_PAYLOAD_MARKER_BE: Final = _BINARY_FRAME_PAYLOAD_MARKER_BE
# Length of the fixed header before the variable-width ``CHUNK_HEX`` field:
# magic(4) + version(4) + frame_idx(4) + chunk_cnt(4) + action_id(4)
# + ble_cmd(4) + payload_marker(4) + chunk_len(4) = 32 hex chars.
_HEADER_HEX_LEN: int = 4 + 4 + 4 + 4 + 4 + 4 + 4 + 4
HEADER_HEX_LEN: Final = _HEADER_HEX_LEN
# ---------------------------------------------------------------------------
# Chunking helper (encode side, for BLE setters)
# ---------------------------------------------------------------------------
# The app sizes each chunk at ``(MTU - 60) * 2`` *hex characters*, i.e. the
# raw payload-byte budget per frame is ``MTU - 60``. The default BLE 5.0
# MTU is 23 (= 3 bytes/chunk after the 60-byte overhead), but the app
# typically negotiates 247-byte MTU on Android → ~187 bytes/chunk. The
# device may negotiate something else; this helper takes the negotiated
# value as a parameter and refuses to chunk below the minimum.
_BLE_FRAME_OVERHEAD: int = 60
BLE_FRAME_OVERHEAD: Final = _BLE_FRAME_OVERHEAD
#: MTU the official Jackery Android app negotiates with the SolarVault.
#: Used as a fallback when the bleak transport doesn't expose
#: ``client.mtu_size`` (some backends only learn the value after the
#: first long write). Matches the value pinned by
#: :func:`chunk_size_for_mtu` to ``247 - 60 = 187`` payload bytes/frame.
DEFAULT_BLE_MTU: int = 247
# HTTP endpoint constants. Keep this list aligned with docs/source-of-truth.
DEVICE_PROPERTY_PATH: Final = "/v1/device/property"  # ?deviceId=<id>
SYSTEM_LIST_PATH: Final = "/v1/device/system/list"  # system/list discovery endpoint
ALARM_PATH: Final = "/v1/api/alarm"  # ?systemId=<id>
SYSTEM_STATISTIC_PATH: Final = "/v1/device/stat/systemStatistic"  # ?systemId=<id>
# ``stat/sys/pv/trends`` occurs in NEITHER App 2.4.0 nor 2.4.1 — it never
# existed. The PV system endpoint is ``statics``, unlike its siblings
# ``sys/home/trends`` and ``sys/battery/trends``, which really are ``trends``.
# Verified against the extracted dex of both app versions (2026-08-25).
#
# LIVE-VERIFY: the old ``/trends`` spelling still returned data (32/33 diagnostics
# exports carry a populated ``pv_trends`` section), so the cloud appears to accept
# both and route them to the same handler — the payload shape is the statics one
# (``pvSources``/``pvUsage``/``weather``/``showDash``, 42 points), not the 288-point
# trends shape of its siblings. If ``pv_trends`` comes up EMPTY after this change,
# revert to "/v1/device/stat/sys/pv/trends" — that spelling was demonstrably working.
PV_TRENDS_PATH: Final = "/v1/device/stat/sys/pv/statics"
# Pre-2.4.1 endpoint, still used as the fallback when the current path answers
# with an unsupported-command code.
PV_TRENDS_LEGACY_PATH: Final = "/v1/device/stat/sys/pv/trends"
# ?systemId=<id>&beginDate&endDate&dateType
POWER_PRICE_PATH: Final = "/v1/device/dynamic/powerPriceConfig"  # ?systemId=<id>
PRICE_SOURCE_LIST_PATH: Final = "/v1/device/dynamic/priceCompany"  # ?systemId=<id>
PRICE_HISTORY_CONFIG_PATH: Final = "/v1/device/dynamic/historyConfig"  # ?systemId=<id>
SAVE_SINGLE_MODE_PATH: Final = "/v1/device/dynamic/saveSingleMode"
# form: systemId,singlePrice,currency

# form: systemId, platformCompanyId, systemRegion
SAVE_DYNAMIC_MODE_PATH: Final = "/v1/device/dynamic/saveDynamicMode"

# Device/statistic endpoint group from docs/source-of-truth.
DEVICE_STATISTIC_PATH: Final = "/v1/device/stat/deviceStatistic"  # ?deviceId=<id>
HOME_TRENDS_PATH: Final = "/v1/device/stat/sys/home/trends"  # ?systemId&...
BATTERY_TRENDS_PATH: Final = "/v1/device/stat/sys/battery/trends"  # ?systemId&...
DEVICE_PV_STAT_PATH: Final = "/v1/device/stat/pv"  # ?deviceId&systemId&...
DEVICE_BATTERY_STAT_PATH: Final = "/v1/device/stat/battery"  # ?deviceId&...
DEVICE_HOME_STAT_PATH: Final = "/v1/device/stat/onGrid"  # ?deviceId&...
DEVICE_CT_STAT_PATH: Final = "/v1/device/stat/ct"  # ?deviceId&...
DEVICE_EPS_STAT_PATH: Final = "/v1/device/stat/eps"  # ?deviceId&...
DEVICE_TODAY_ENERGY_PATH: Final = "/v1/device/stat/today"  # ?deviceSn=<...>
DEVICE_PORTABLE_CT_STAT_PATH: Final = "/v1/device/stat/ct/statics"
# ?deviceId=<portable device>
DEVICE_METER_STAT_PATH: Final = "/v1/device/stat/meter"
# ?deviceId=<smart-meter subdevice>
DEVICE_SOCKET_STAT_PATH: Final = "/v1/device/stat/socket"  # ?deviceId&...
DEVICE_SOCKET_STATISTIC_PATH: Final = "/v1/device/stat/smartSocketStatistic"
# ?smartSocketId=<socket accessory>
SHELLY_DEVICES_PATH: Final = "/v1/device/shelly/devices"
SHELLY_REALTIME_POWER_PATH: Final = "/v1/wss-cloud/device/shelly/device/realtime-power"
SHELLY_CONTROL_PATH: Final = "/v1/wss-cloud/device/shelly/device/control"
SHELLY_AUTH_URL_PATH: Final = "/v1/wss-cloud/device/shelly/auth-url"
SHELLY_UNBIND_DEVICE_PATH: Final = "/v1/wss-cloud/device/shelly/unbind/device"
SHELLY_UNBIND_ACCOUNT_PATH: Final = "/v1/wss-cloud/device/shelly/unbind/account"
SHELLY_BINDING_FAILURES_PATH: Final = "/v1/device/shelly/binding/failures"
BATTERY_PACK_PATH: Final = "/v1/device/battery/pack/list"  # ?deviceSn=<sn>
# App 2.4.7 read-only device metric APIs, not part of automatic polling.
BATTERY_PASSPORT_PATH: Final = "/v1/device/metric/detail"  # ?deviceSn=<sn>
FAULT_LOG_PATH: Final = "/v1/device/metric/faults"  # ?deviceSn&pageNum&pageSize
FAULT_LOG_MAX_PAGE_NUM: Final = 10000
FAULT_LOG_MAX_PAGE_SIZE: Final = 100
OTA_LIST_PATH: Final = "/v1/device/ota/list"  # ?deviceSnList=<sn>
LOCATION_PATH: Final = "/v1/device/location"  # ?deviceId=<id>
SYSTEM_NAME_PATH: Final = "/v1/device/system/name"  # PUT {systemName,id}
MAX_POWER_SAVE_PATH: Final = "/v1/device/deviceMaxPowerRecord/saveRecord"

# Legacy endpoint used by Explorer portables — kept as fallback only
DEVICE_LIST_PATH: Final = "/v1/device/bind/list"

# --- Auth endpoints (docs/source-of-truth) ----------------------------------------
REGISTER_PATH: Final = "/v1/auth/register"
LOGOUT_PATH: Final = "/v1/auth/loginOut"
VERIFY_CODE_PATH: Final = "/v1/auth/verificationCode"
CHECK_VERIFY_CODE_PATH: Final = "/v1/auth/check_verification"
RESET_PASSWORD_PATH: Final = "/v1/auth/modifyPassword"
MODIFY_INFO_PATH: Final = "/v1/auth/modifyInfo"
UPLOAD_HEADIMG_PATH: Final = "/v1/auth/headimg"
USER_INFO_PATH: Final = "/v1/user/info"
CANCEL_ACCOUNT_PATH: Final = "/v1/auth/cancel"
UPDATE_REGISTER_ID_PATH: Final = "/v1/auth/updateRegisterId"
GENERATED_JWT_PATH: Final = "/v1/auth/generatedJwt"
VERIFICATION_REQUEST_PATHS: Final = frozenset({
    CHECK_VERIFY_CODE_PATH,
    RESET_PASSWORD_PATH,
    REGISTER_PATH,
    CANCEL_ACCOUNT_PATH,
})

# --- Device management endpoints ---------------------------------------------
DEVICE_BIND_PATH: Final = "/v1/device/bind"
DEVICE_UNBIND_PATH: Final = "/v1/device/unbind"
DEVICE_NICKNAME_PATH: Final = "/v1/device/bind/nickname"
DEVICE_QR_CODE_PATH: Final = "/v1/device/bind/qrcode"
DEVICE_BLUETOOTH_KEY_PATH: Final = "/v1/device/bluetoothKey"
DEVICE_ACCEPT_BIND_PATH: Final = "/v1/device/accept_bind"
DEVICE_SHARED_LIST_PATH: Final = "/v1/device/bind/shared"
DEVICE_SHARED_MANAGER_PATH: Final = "/v1/device/bind/share/list"
DEVICE_SHARED_REMOVE_PATH: Final = "/v1/device/bind/remove"
DEVICE_SHARED_REMOVE_ALL_PATH: Final = "/v1/device/bind/removeAll"
SYSTEM_EXIST_PATH: Final = "/v1/device/system/exist"
SYSTEM_CREATE_PATH: Final = "/v1/device/system"
SYSTEM_DEVICE_NAME_PATH: Final = "/v1/device/system/deviceName"
PV_NAME_PATH: Final = "/v1/device/property/pv"
# 2.4.0 DeviceAcNickNameApi: request deviceSn, oac1Name, oac2Name (the app
# helper sets exactly one AC-port name per call).
AC_NICKNAME_PATH: Final = "/v1/device/property/updateAcNickName"
# 2.4.0 ReporeTimeZoneApi [sic]: request deviceId, timeOffset:int, zoneId.
DEVICE_TIMEZONE_PATH: Final = "/v1/device/timezone"

# --- Sub-device / Accessories endpoints --------------------------------------
ACCESSORIES_PATH: Final = "/v1/device/accessories"
ACCESSORIES_EXIST_PATH: Final = "/v1/device/accessories/exist"
ACCESSORIES_LIST_PATH: Final = "/v1/device/accessories/list"
ACCESSORIES_NAME_PATH: Final = "/v1/device/accessories/name"
ACCESSORIES_JACKERY_EXIST_PATH: Final = "/v1/device/accessories/exists"
ACCESSORIES_SYNC_PATH: Final = "/v1/device/accessories/synchronizeSmartAccessoriesData"
ACCESSORIES_BIND_PATH: Final = "/v1/device/accessories/bind"
ACCESSORIES_SCANNABLE_PATH: Final = "/v1/device/accessories/scannable"
# 2.4.0 DeviceAccessoriesUnbindApi: request bindIds:List, response
# Result{successCount, failCount, failItems{bindId, errorCode, errorMsg}}.
ACCESSORIES_UNBIND_PATH: Final = "/v1/device/accessories/unbind"
SUB_SHADOW_PATH: Final = "/v1/device/property/subShadow"
SYSTEM_SHADOW_PATH: Final = "/v1/device/property/systemShadow"

# --- Statistics endpoints (additional) ---------------------------------------
SYMMETRY_STAT_PATH: Final = "/v1/device/stat/symmetry"
# App C6755i / StoredEnergyChartActivity select metric names, never booleans.
SYMMETRY_POSITIVE_METRICS: Final = "bcs"
SYMMETRY_NEGATIVE_METRICS: Final = "bds"
SYMMETRY_PORTABLE_POSITIVE_METRICS: Final = "acpspe,idce,iace"
SYMMETRY_PORTABLE_NEGATIVE_METRICS: Final = "odce,oace,oce"
CUTOFF_STAT_PATH: Final = "/v1/device/stat/cutoff"
SOC_STAT_PATH: Final = "/v1/device/stat/soc"
CARBON_STAT_PATH: Final = "/v1/device/stat/carbon"
PROFIT_STAT_PATH: Final = "/v1/device/stat/profit"
BOX_STAT_PATH: Final = "/v1/device/stat"

# --- Energy price endpoints (additional) -------------------------------------
DYNAMIC_PRICE_LOGIN_URL_PATH: Final = "/v1/device/dynamic/loginUrl"
DEVICE_CURRENCY_PATH: Final = "/v1/device/currencies/deviceCurrency"
SAVE_CONTRACT_AUTH_PATH: Final = "/v1/device/dynamic/saveContractAuth"
CONTRACT_LIST_PATH: Final = "/v1/device/dynamic/contractList"
CANCEL_CONTRACT_PATH: Final = "/v1/device/dynamic/cancelContractAuth"
# App 2.4.0 moved this endpoint to v2 (ElePriceDynamicApi.smali:
# "device/dynamic/v2/dynamicPrice"); request (systemId) and response bean
# are unchanged from 2.1.1, only the path gained the v2 segment.
# App 2.4.1 hat den Pfad auf /v2/ gehoben: ``ElePriceDynamicApi`` liefert dort
# ``device/dynamic/v2/dynamicPrice``; der alte ``device/dynamic/dynamicPrice``
# existiert in 2.4.1 nicht mehr (jadx-Diff, docs/source-of-truth/jadx-2.4.1/
# diff_240_to_241.md) und beantwortet Anfragen mit code=10600.
DYNAMIC_PRICE_PATH: Final = "/v1/device/dynamic/v2/dynamicPrice"
SAVE_LOCATION_ID_PATH: Final = "/v1/device/dynamic/saveLocationId"
SAVE_TOU_PLAN_PATH: Final = "/v1/device/tou/saveTouPlan"
QUERY_TOU_PLAN_PATH: Final = "/v1/device/tou/queryTouPlan"
CURRENCY_LIST_PATH: Final = "/v1/device/currencies/currencyList"
BIND_CURRENCY_PATH: Final = "/v1/device/currencies/bindCurrency"

# --- OTA endpoints (additional) ----------------------------------------------
BLE_OTA_LINK_PATH: Final = "/v1/device/ota/bluetooth"
BLE_OTA_VERSIONS_PATH: Final = "/v1/device/ota/version/list"
OTA_UPDATE_PATH: Final = "/v1/device/ota/update"

# 2.4.2 AiEmsEnergyPredictionVM uses GET; RequestServer prefixes v1/.
AIEMS_ENERGY_PREDICTION_PATH: Final = "/v1/api/aiems/report/energy/prediction"
AIEMS_MODE_STATUS_PATH: Final = "/v1/api/aiems/mode/status"
CHARGE_REPORT_PATH: Final = "/v1/device/chargeReport"

# --- Push / Notification endpoints -------------------------------------------
NOTIFY_LIST_PATH: Final = "/v1/api/push/notifyList"
UNREAD_COUNT_PATH: Final = "/v1/api/push/unreadCount"
PUSH_CONFIG_SET_PATH: Final = "/v1/api/push/configSet"
PUSH_CONFIG_GET_PATH: Final = "/v1/api/push/configGet"

# --- Smart Mode / AI endpoints ----------------------------------------------
SMART_MODE_CHECK_PATH: Final = "/v1/device/smartMode/checkIfSet"
SMART_MODE_INFO_PATH: Final = "/v1/device/smartMode/getSmartMode"
SMART_MODE_START_PATH: Final = "/v1/device/smartMode/startSmartMode"
SMART_SCHEDULE_PATH: Final = "/v1/device/stat/getSmartSchedulePrediction"
# 2.4.0 AiEmsEnergyPredictionApi ("api/aiems/report/energy/prediction"):
# request systemId only; distinct from getSmartSchedulePrediction above.
# Deliberately NOT exposed as a constant — the endpoint is unproven, and
# tests/test_app_2_4_0_contracts.py asserts its absence from the API surface.

# --- Miscellaneous endpoints -------------------------------------------------
APP_VERSION_PATH: Final = "/v1/app/version/getNewVersion"
APP_VERSION_QUERY_NAME: Final = "2.4.6"
APP_VERSION_QUERY_TYPE: Final = "0"
BANNER_LIST_PATH: Final = "/v1/app/banner/list"
FEEDBACK_PATH: Final = "/v1/api/file/feedback"
FAQ_ANSWER_PATH: Final = "/v1/api/faq/answer"
FAQ_LIST_PATH: Final = "/v1/api/faqList"
PRIVACY_CONSENT_PATH: Final = "/v1/api/agreeUpgrade"
PRIVACY_CHECK_PATH: Final = "/v1/api/isUpgradeRequired"
INSTRUCTION_PATH: Final = "/v1/api/instruction"
ZONE_LIST_PATH: Final = "/v1/api/diy/zoneList"
GCS_LIST_PATH: Final = "/v1/api/diy/gcsList"
ALARM_DETAIL_PATH: Final = "/v1/api/alarm/detail"
ALERT_SYNC_PATH: Final = "/v1/device/alert"
OFFLINE_STAT_PATH: Final = "/v1/device/offline/stat"
POWER3_PATH: Final = "/v1/device/property/power3"

# Crypto material extracted from the Jackery app (iOS+Android both use these).
# Layer A login follows source-of-truth/jackery_auth.py: generate 16 random
# bytes, Base64-encode them, then AES-ECB the LoginBean with those 24 ASCII
# bytes and RSA-wrap the same bytes.
RSA_PUBLIC_KEY_B64: Final = (
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCVmzgJy/4XolxPnkfu32YtJqYG"
    "FLYqf9/rnVgURJED+8J9J3Pccd6+9L97/+7COZE5OkejsgOkqeLNC9C3r5mhpE4zk"
    "/HStss7Q8/5DqkGD1annQ+eoICo3oi0dITZ0Qll56Dowb8lXi6WHViVDdih/oeUwV"
    "JY89uJNtTWrz7t7QIDAQAB"
)
REGISTER_APP_ID: Final = "com.hbxn.jackery"

# --- Android app headers documented in PROTOCOL.md §2 --------------------
# NB: iOS headers (platform=1) returned empty device lists on a SolarVault-only
# account. Android headers (platform=2) return data on /v1/device/property.
# App 2.4.6 AppApplication.m51604f sets these exact HTTP header values;
# see docs/APP_2_4_6_INTEGRATION_MAP.md. The authenticated request path sends
# them separately from the token and encrypted login body.
APP_VERSION: Final = "2.4.6"
APP_VERSION_CODE: Final = "106"
SYS_VERSION: Final = "Android 16,level 36/[arm64-v8a, armeabi-v7a, armeabi]"
USER_AGENT: Final = "okhttp/5.3.2"
DEVICE_MODEL_HEADER: Final = "samsung/SM-S918B"
PLATFORM_HEADER: Final = "2"

CODE_OK: Final = 0
CODE_TOKEN_EXPIRED: Final = 10402
CODE_SESSION_REPLACED: Final = 10403

# --- Config / Options --------------------------------------------------------
CONF_MQTT_MAC_ID: Final = "mqtt_mac_id"
CONF_REGION_CODE: Final = "region_code"
ENTRY_BOOTSTRAP_MQTT_SESSION: Final = "bootstrap_mqtt_session"
CONF_CREATE_SMART_METER_DERIVED_SENSORS: Final = "create_smart_meter_derived_sensors"
CONF_CREATE_CALCULATED_POWER_SENSORS: Final = "create_calculated_power_sensors"
CONF_CREATE_SAVINGS_DETAIL_SENSORS: Final = "create_savings_detail_sensors"
# BLE transport (diagnostic listener).
# When enabled, the coordinator subscribes to GATT notify on each known
# SolarVault and surfaces the decoded/raw frames in diagnostics. See
# docs/source-of-truth + client/ble.py for the wire-format reference.
CONF_ENABLE_BLE_TRANSPORT: Final = "enable_ble_transport"
DEFAULT_ENABLE_BLE_TRANSPORT: Final = False
# Optional fallback for home-energy when sys/home/trends is empty.
# Default stays False: device_home_stat is not the same metric family as
# home_trends and must never silently replace it.
CONF_ENABLE_DERIVED_HOME_ENERGY_FALLBACK: Final = "enable_derived_home_energy_fallback"
DEFAULT_ENABLE_DERIVED_HOME_ENERGY_FALLBACK: Final = False

# Per-period statistics import toggles surfaced in the options flow. Day buckets
# always import; week/month/year are opt-out. Defaults preserve the baseline
# behaviour of importing every documented period.
# Config-flow step, error and abort identifiers.
FLOW_STEP_USER: Final = "user"
FLOW_STEP_INIT: Final = "init"
FLOW_STEP_REAUTH_CONFIRM: Final = "reauth_confirm"
FLOW_STEP_RECONFIGURE: Final = "reconfigure"
FLOW_STEP_RECONFIGURE_CREDENTIALS: Final = "reconfigure_credentials"
FLOW_STEP_ACCEPT_SHARED: Final = "accept_shared"
CONF_SHARED_DEV_ID: Final = "dev_id"
CONF_SHARED_QR_CODE_ID: Final = "qr_code_id"
FLOW_ERROR_BASE: Final = "base"
FLOW_ERROR_INVALID_AUTH: Final = "invalid_auth"
FLOW_ERROR_CANNOT_CONNECT: Final = "cannot_connect"
FLOW_ERROR_ACCOUNT_REQUIRED: Final = "account_required"
FLOW_ERROR_ACCEPT_SHARED_FAILED: Final = "accept_shared_failed"
FLOW_ABORT_REAUTH_ENTRY_MISSING: Final = "reauth_entry_missing"
FLOW_ABORT_REAUTH_SUCCESSFUL: Final = "reauth_successful"
FLOW_ABORT_RECONFIGURE_ENTRY_MISSING: Final = "reconfigure_entry_missing"
FLOW_ABORT_RECONFIGURE_SUCCESSFUL: Final = "reconfigure_successful"
FLOW_ABORT_RECONFIGURE_ACCOUNT_MISMATCH: Final = "reconfigure_account_mismatch"
FLOW_ABORT_ACCEPT_SHARED_SUCCESSFUL: Final = "accept_shared_successful"
FLOW_ABORT_ACCEPT_SHARED_REAUTH_REQUIRED: Final = "accept_shared_reauth_required"

# Live-property polling cadence. 30 s is the Home Assistant `appropriate-polling`
# guidance for a ``cloud_polling`` integration; cloud MQTT and BLE deliver the
# fast-moving values by push, so the HTTP poll is a floor, not the live path.
# Users who want the previous 15 s cadence can set it in the options flow.
CONF_SCAN_INTERVAL: Final = "scan_interval"
DEFAULT_SCAN_INTERVAL_SEC: Final = 30
MIN_SCAN_INTERVAL_SEC: Final = 15
MAX_SCAN_INTERVAL_SEC: Final = 600
DEFAULT_CREATE_SMART_METER_DERIVED_SENSORS: Final = True
DEFAULT_CREATE_CALCULATED_POWER_SENSORS: Final = False
DEFAULT_CREATE_SAVINGS_DETAIL_SENSORS: Final = False

# Slow-metric refresh cadences (decoupled from the fast property polling).
ALARM_HTTP_INTERVAL_SEC: Final = 15  # HTTP alarm fallback
SLOW_METRICS_INTERVAL_SEC: Final = 120  # statistics and trends
PRICE_CONFIG_INTERVAL_SEC: Final = 600  # power price and OTA
DEFAULT_STORM_WARNING_MINUTES: Final = 120
REQUEST_TIMEOUT_SEC: Final = 30
# DNS resolution timeout. Must be shorter than the total/connect timeouts so
# a stuck DNS lookup fails fast and can be retried. The default aiohttp
# sock_connect is None (no limit), which causes "Timeout while contacting DNS
# servers" to hang indefinitely on some networks.
HTTP_DNS_TIMEOUT_SEC: Final[float] = 5.0
# DNS resolution and connection setup must finish inside the normal 15-second
# coordinator cadence even though a completed response may use the larger total
# request budget below.
HTTP_CONNECT_TIMEOUT_SEC: Final[float] = 10.0
# Slow endpoints (pv_trends, home_trends, battery_trends) need more time
SLOW_ENDPOINT_TIMEOUT_SEC: Final = 60
# Shelly Cloud realtime is supplementary and must stay below the fast poll budget.
SHELLY_REALTIME_FETCH_TIMEOUT_SEC: Final = 8
# Hard ceiling for the whole background slow-refresh cycle (Layer 5,
# supplementary). One hung slow endpoint must not let cache staleness grow
# unbounded within a cycle; the next tick re-queues. Must stay strictly above
# SLOW_ENDPOINT_TIMEOUT_SEC / REQUEST_TIMEOUT_SEC so per-request timeouts remain
# the first line of defense.
BACKGROUND_SLOW_REFRESH_TIMEOUT_SEC: Final = 120

# Poll-cadence watchdog (P6 stall 2026-07-03): the scheduled interval
# timer was observed to vanish together with a BLE outage, silently
# stopping the cloud HTTP poll for 152 s. The watchdog checks the age of
# the last completed refresh on an independent time track and forces a
# refresh when it exceeds STALL_FACTOR x update_interval (min 60 s).
POLL_WATCHDOG_CHECK_INTERVAL_SEC: Final = 30
POLL_WATCHDOG_STALL_FACTOR: Final = 4
POLL_WATCHDOG_MIN_STALL_SEC: Final = 60.0

# The CombineData system-info cache exists so SystemBody-only keys survive
# temporary MQTT disconnects; after this window it stops filling instead of
# presenting hours-old configuration state as current (2026-07-03).
SYSTEM_INFO_CACHE_MAX_AGE_SEC: Final = 900.0

HTTP_METHOD_GET: Final = "GET"
HTTP_METHOD_POST: Final = "POST"
HTTP_METHOD_PUT: Final = "PUT"
HTTP_HEADER_CONTENT_TYPE: Final = "content-type"
HTTP_CONTENT_TYPE_FORM: Final = "application/x-www-form-urlencoded"
HTTP_CONTENT_TYPE_JSON: Final = "application/json; charset=utf-8"
HTTP_RAW_TEXT_LIMIT: Final = 20000

# Shared payload section names. Coordinator, diagnostics and entity platforms use
# the same normalized payload shape; keep the keys in one place so section names
# stay aligned with docs/source-of-truth.
PAYLOAD_DEVICE: Final = "device"
PAYLOAD_PROPERTIES: Final = "properties"
PAYLOAD_HTTP_PROPERTIES: Final = "http_properties"
PAYLOAD_DISCOVERY: Final = "discovery"
PAYLOAD_SYSTEM: Final = "system"
PAYLOAD_STATISTIC: Final = "statistic"
PAYLOAD_PRICE: Final = "price"
PAYLOAD_PV_TRENDS: Final = "pv_trends"
PAYLOAD_BATTERY_TRENDS: Final = "battery_trends"
PAYLOAD_HOME_TRENDS: Final = "home_trends"
PAYLOAD_ALARM: Final = "alarm"
PAYLOAD_DEVICE_STATISTIC: Final = "device_statistic"
PAYLOAD_OTA: Final = "ota"
PAYLOAD_BLE_OTA_VERSIONS: Final = "ble_ota_versions"
PAYLOAD_BLE_OTA_EVENTS: Final = "ble_ota_events"
PAYLOAD_LOCATION: Final = "location"
PAYLOAD_DYNAMIC_PRICE: Final = "dynamic_price"
PAYLOAD_WEATHER_PLAN: Final = "weather_plan"
PAYLOAD_TASK_PLAN: Final = "task_plan"
PAYLOAD_THIRD_PARTY_MQTT_CONFIG: Final = "third_party_mqtt_config"
PAYLOAD_WIFI_CONFIG: Final = "wifi_config"
PAYLOAD_WIFI_LIST: Final = "wifi_list"
PAYLOAD_TIMEZONE_CONFIG: Final = "timezone_config"
PAYLOAD_MQTT_CONNECT_INFO: Final = "mqtt_connect_info"
PAYLOAD_PRICE_SOURCES: Final = "price_sources"
PAYLOAD_BATTERY_PACKS: Final = "battery_packs"
PAYLOAD_CT_METER: Final = "ct_meter"
PAYLOAD_CT_METERS: Final = "ct_meters"
PAYLOAD_PORTABLE_CT_STATISTICS: Final = "portable_ct_statistics"
PAYLOAD_AIEMS_ENERGY_PREDICTION: Final = "aiems_energy_prediction"
PAYLOAD_AIEMS_MODE_STATUS: Final = "aiems_mode_status"
PAYLOAD_METER_HEADS: Final = "meter_heads"
# Smart-plug subdevice payload bucket. Populated from the ``plugs`` array of
# UploadSubDeviceGroupProperty (cmd=110, actionId=3032, devType=6 per the
# app's ``HomeSubDeviceType`` enum) so downstream entity layers can iterate
# the plug list with the same shape as battery packs.
PAYLOAD_SMART_PLUGS: Final = "smart_plugs"
PAYLOAD_NOTICE: Final = "notice"
PAYLOAD_ELECTRICITY_STRATEGY: Final = "electricity_strategy"
PAYLOAD_TOU_SCHEDULE: Final = "tou_schedule"
PAYLOAD_SMART_MODE: Final = "smart_mode"
PAYLOAD_SMART_SCHEDULE: Final = "smart_schedule"
PAYLOAD_SYMMETRY_STAT: Final = "symmetry_stat"
PAYLOAD_SOCKET_STAT: Final = "socket_stat"
PAYLOAD_CIRCUIT_PROPERTY: Final = "circuit_property"
PAYLOAD_SUBDEVICES: Final = "sub_devices"
PAYLOAD_BATTERY_BOUNDARY: Final = "battery_boundary"
PAYLOAD_MQTT_LAST: Final = "mqtt_last"

# Internal normalized payload/cache keys. These are not Jackery wire keys, but
# integration-owned keys used to keep coordinator payloads and diagnostics stable.
PAYLOAD_SYSTEM_META: Final = "system_meta"
PAYLOAD_DEVICE_META: Final = "device_meta"
PAYLOAD_DISCOVERY_SOURCE: Final = "discovery_source"
DISCOVERY_SOURCE_SYSTEM_LIST: Final = "system_list"
DISCOVERY_SOURCE_LEGACY_BIND_LIST: Final = "legacy_bind_list"
PAYLOAD_PRICE_HISTORY_CONFIG: Final = "price_history_config"


# Common Jackery app/API field names used by several platforms. Names are kept
# verbatim because they are wire keys documented or observed in app traffic.
FIELD_ACTION_ID: Final = "actionId"
FIELD_ACTION: Final = "action"
FIELD_ALERT_ID: Final = "alertId"
FIELD_BODY: Final = "body"
FIELD_CONTROL_ALLOWED: Final = "controlAllowed"
FIELD_DATA: Final = "data"
FIELD_FUNCTION: Final = "function"
FIELD_ID: Final = "id"
FIELD_VERSION: Final = "version"
FIELD_MESSAGE_TYPE: Final = "messageType"
FIELD_TIMESTAMP: Final = "timestamp"
FIELD_BIND_ID: Final = "bindId"
FIELD_DEVICE_CODE: Final = "deviceCode"
FIELD_MANUFACTURER_CODE: Final = "manufacturerCode"
FIELD_OWNER_ID: Final = "ownerId"
FIELD_REMARK: Final = "remark"
FIELD_HOST: Final = "host"
FIELD_ICON: Final = "icon"
FIELD_ICON_PATH: Final = "iconPath"
FIELD_INTEGRATOR_ENABLED: Final = "integratorEnabled"
FIELD_POWER_BODY: Final = "powerBody"
FIELD_SWITCH: Final = "switch"
SHELLY_CONTROL_FUNCTION_SWITCH: Final = "switch"
SHELLY_CONTROL_ACTION_ON: Final = "on"
SHELLY_CONTROL_ACTION_OFF: Final = "off"
# AccSocketBody short-keys per source-of-truth/jackery_smali_home_assistant_report.html
# §"AccSocketBody". ``op`` is already an alias for ``outPw`` (coordinator
# merge), ``switch`` is exposed through switch/binary_sensor entities, and
# the remaining two are documented but not observed in this installer's
# current payload stream — they are exposed as diagnostic sensors so users
# whose firmware does emit them see the data, without requiring a code
# change later.
FIELD_SOCKET_SWITCH_CYCLE: Final = "sc"
FIELD_SOCKET_LAST_UPDATE_TS: Final = "ts"
FIELD_CMD: Final = "cmd"
FIELD_UPDATES: Final = "updates"
FIELD_SYSTEM_ID: Final = "systemId"
FIELD_DEVICE_ID: Final = "deviceId"
FIELD_DEV_ID: Final = "devId"
FIELD_SMART_SOCKET_ID: Final = "smartSocketId"
FIELD_DEVICE_NAME: Final = "deviceName"
FIELD_DEVICE_SN: Final = "deviceSn"
FIELD_DEV_SN: Final = "devSn"
FIELD_SUB_DEVICE_SN: Final = "subDeviceSn"
FIELD_DEVICE_SECRET: Final = "deviceSecret"
FIELD_RANDOM_SALT: Final = "randomSalt"
FIELD_SYSTEM_SN: Final = "systemSn"
FIELD_SYSTEM_NAME: Final = "systemName"
FIELD_MODEL_NAME: Final = "modelName"
FIELD_DEV_MODEL: Final = "devModel"
FIELD_ONLINE_STATUS: Final = "onlineStatus"
FIELD_ONLINE_STATE: Final = "onlineState"
FIELD_WNAME: Final = "wname"
FIELD_MAC: Final = "mac"
FIELD_WIP: Final = "wip"
# Ethernet diagnostics. Present in the SolarVault HomeBody payload alongside
# ``mac`` / ``wip`` (the Wi-Fi pair). Not exposed as entities by default;
# available to diagnostics and to future entity descriptions that need them.
FIELD_EIP: Final = "eip"
FIELD_EMAC: Final = "emac"
FIELD_CURRENT_VERSION: Final = "currentVersion"
FIELD_FIRMWARE_VERSION: Final = "firmwareVersion"
FIELD_HARDWARE_VERSION: Final = "hardwareVersion"
SOLAR_VAULT_HEAD_UNIT_MODEL_CODE: Final = "3002"
FIELD_TARGET_VERSION: Final = "targetVersion"
FIELD_TARGET_FIRMWARE_IDS: Final = "targetFirmwareIds"
FIELD_TARGET_VERSION_ID: Final = "targetVersionId"
FIELD_UPDATE_CONTENT: Final = "updateContent"
FIELD_DEVICES: Final = "devices"
FIELD_ACCESSORIES: Final = "accessories"
FIELD_BIND_KEY: Final = "bindKey"
FIELD_IS_CLOUD: Final = "isCloud"
FIELD_DEV_TYPE: Final = "devType"
FIELD_DEVICE_TYPE: Final = "deviceType"
FIELD_MODEL_CODE: Final = "modelCode"
FIELD_SCAN_NAME: Final = "scanName"
FIELD_SUB_TYPE: Final = "subType"
FIELD_TYPE_NAME: Final = "typeName"
FIELD_PRODUCT_MODEL: Final = "productModel"
FIELD_ONLINE: Final = "online"

FIELD_REBOOT: Final = "reboot"
FIELD_SCHE_PHASE: Final = "schePhase"
FIELD_ETH_PORT: Final = "ethPort"
FIELD_CIR: Final = "cir"
FIELD_IDX: Final = "idx"
FIELD_NM: Final = "nm"
FIELD_PR: Final = "pr"
FIELD_SPH: Final = "sph"
FIELD_SPH_PC: Final = "sph_pc"
FIELD_SW: Final = "sw"
FIELD_SUB_DEVICE: Final = "subDevice"
FIELD_SUB_DEVICES: Final = "subDevices"
FIELD_ALARM_ID: Final = "alarmId"
FIELD_SYS_ALERT_COUNT: Final = "sysAlertCount"
FIELD_ALERT_COUNT: Final = "alertCount"
FIELD_SW_EPS: Final = "swEps"
FIELD_SW_EPS_STATE: Final = "swEpsState"
FIELD_AUTO_STANDBY: Final = "autoStandby"
FIELD_IS_AUTO_STANDBY: Final = "isAutoStandby"
FIELD_IS_FOLLOW_METER_PW: Final = "isFollowMeterPw"
FIELD_FOLLOW_METER: Final = "followMeter"
FIELD_OFF_GRID_DOWN: Final = "offGridDown"
FIELD_OFF_GRID_TIME: Final = "offGridTime"
FIELD_OFF_GRID_DOWN_TIME: Final = "offGridDownTime"
FIELD_OFF_GRID_AUTO_OFF_TIME: Final = "offGridAutoOffTime"
FIELD_WPS: Final = "wps"
FIELD_WPC: Final = "wpc"
FIELD_MINS_INTERVAL: Final = "minsInterval"
FIELD_STORM: Final = "storm"
FIELD_START_TS: Final = "startTs"
FIELD_END_TS: Final = "endTs"
FIELD_STATUS: Final = "status"
FIELD_MANUAL: Final = "manual"
FIELD_ACTION_TYPE: Final = "actionType"
FIELD_TASK_TYPE: Final = "taskType"
FIELD_TID: Final = "tid"
FIELD_WORK_MODEL: Final = "workModel"
FIELD_TEMP_UNIT: Final = "tempUnit"
FIELD_DYNAMIC_OR_SINGLE: Final = "dynamicOrSingle"
FIELD_PRICE_MODE: Final = "priceMode"
FIELD_SINGLE_PRICE: Final = "singlePrice"
FIELD_TODAY_HIGH: Final = "todayHigh"
FIELD_TODAY_LOW: Final = "todayLow"
FIELD_NEXTDAY_HIGH: Final = "nextdayHigh"
FIELD_NEXTDAY_LOW: Final = "nextdayLow"
FIELD_PRICE_MAP: Final = "priceMap"
FIELD_PRICE_COMPANY_LOGO: Final = "priceCompanyLogo"
FIELD_PRICE_COMPANY_NAME: Final = "priceCompanyName"
FIELD_IS_CONTRACT_AUTH: Final = "isContractAuth"
FIELD_PLATFORM_COMPANY_ID: Final = "platformCompanyId"
FIELD_SYSTEM_REGION: Final = "systemRegion"
FIELD_COUNTRY: Final = "country"
FIELD_COUNTRY_CODE: Final = "countryCode"
FIELD_COMPANY_NAME: Final = "companyName"
FIELD_NAME: Final = "name"
FIELD_CID: Final = "cid"
FIELD_CURRENCY: Final = "currency"
FIELD_CODE: Final = "code"
FIELD_MSG: Final = "msg"
FIELD_TOKEN: Final = "token"
FIELD_RAW_TEXT: Final = "_raw_text"
FIELD_ACCOUNT: Final = "account"
FIELD_LOGIN_TYPE: Final = "loginType"
FIELD_MAC_ID: Final = "macId"
FIELD_PASSWORD: Final = "password"
FIELD_REGISTER_APP_ID: Final = "registerAppId"
FIELD_REGION_CODE: Final = "regionCode"
FIELD_DEVICE_SN_LIST: Final = "deviceSnList"
FIELD_LIST: Final = "list"
FIELD_BATTERY_PACKS: Final = "batteryPacks"
FIELD_BATTERY_PACK: Final = "batteryPack"
FIELD_BATTERY_PACK_LIST: Final = "batteryPackList"
FIELD_BATTERY_PACKS_UNDERSCORE: Final = "battery_packs"
FIELD_BATTERIES: Final = "batteries"
FIELD_PACK_LIST: Final = "packList"
# HomeSubBody sub-device arrays (verified against
# ``com.hbxn.control.device.bean.home.HomeSubBody$PlugBody/CollectorBody/CtBody``
# in the Jackery app smali). Each sub-array key in the MQTT
# ``UploadSubDeviceGroupProperty`` payload matches the inner-class field name.
FIELD_PLUGS: Final = "plugs"
FIELD_COLLECTORS: Final = "collectors"
FIELD_CTS: Final = "cts"
FIELD_SN: Final = "sn"
FIELD_MODEL: Final = "model"
FIELD_COMM_STATE: Final = "commState"
FIELD_COMM_MODE: Final = "commMode"
FIELD_UPDATE_STATUS: Final = "updateStatus"
FIELD_EC: Final = "ec"
FIELD_IT: Final = "it"
FIELD_OT: Final = "ot"
FIELD_MAX_POWER: Final = "maxPower"
FIELD_CURRENCY_CODE: Final = "currencyCode"
FIELD_SINGLE_CURRENCY: Final = "singleCurrency"
FIELD_SINGLE_CURRENCY_CODE: Final = "singleCurrencyCode"
FIELD_REGION: Final = "region"
FIELD_TIMEZONE: Final = "timezone"
FIELD_UO: Final = "uo"
FIELD_TS: Final = "ts"
FIELD_GRID_STANDARD: Final = "gridStandard"
FIELD_SAFETY: Final = "safety"
FIELD_UNBIND: Final = "unbind"
FIELD_LONGITUDE: Final = "longitude"
FIELD_LATITUDE: Final = "latitude"

FIELD_SOC: Final = "soc"
FIELD_PV_PW: Final = "pvPw"
FIELD_PV1: Final = "pv1"
FIELD_PV2: Final = "pv2"
FIELD_PV3: Final = "pv3"
FIELD_PV4: Final = "pv4"
# Optimistic local echo key for a renamed PV input. Jackery's actual echo key
# inside properties["pv<n>"] is unconfirmed in source-of-truth (LIVE-VERIFY):
# the value is stored here so the text entity reflects the rename immediately.
FIELD_PV_NAME: Final = "name"
FIELD_BAT_IN_PW: Final = "batInPw"
FIELD_BAT_OUT_PW: Final = "batOutPw"
FIELD_STACK_IN_PW: Final = "stackInPw"
FIELD_STACK_OUT_PW: Final = "stackOutPw"
FIELD_WSIG: Final = "wsig"
FIELD_CHARGE_PLAN_PW: Final = "chargePlanPw"
FIELD_ON_GRID_STAT: Final = "onGridStat"
FIELD_CT_STATE: Final = "ctState"
FIELD_GRID_STATE_ALT: Final = "gridState"
FIELD_GRID_STAT: Final = "gridStat"
FIELD_MAX_OUT_PW: Final = "maxOutPw"
FIELD_MAX_FEED_GRID: Final = "maxFeedGrid"
FIELD_MAX_GRID_STD_PW: Final = "maxGridStdPw"
FIELD_DEFAULT_PW: Final = "defaultPw"
FIELD_SOC_CHG_LIMIT: Final = "socChgLimit"
FIELD_SOC_FORCE_CHG: Final = "socForceChg"
FIELD_SOC_CHARGE_LIMIT: Final = "socChargeLimit"
FIELD_SOC_DISCHG_LIMIT: Final = "socDischgLimit"
FIELD_SOC_DISCHARGE_LIMIT: Final = "socDischargeLimit"
FIELD_OTHER_LOAD_PW: Final = "otherLoadPw"
FIELD_ABILITY: Final = "ability"
# App 2.4.7 HomeBody.AbilityBits / PortableBody.AbilityBits (bit positions).
BATTERY_PASSPORT_HOME_BIT: Final = 14
BATTERY_PASSPORT_PORTABLE_BIT: Final = 3
FIELD_MAX_IOT_NUM: Final = "maxIotNum"
FIELD_MAX_INV_STD_PW: Final = "maxInvStdPw"
FIELD_BAT_NUM: Final = "batNum"
FIELD_BAT_STATE: Final = "batState"
FIELD_BAT_SOC: Final = "batSoc"
FIELD_ACC_CT_BODY: Final = "AccCTBody"
FIELD_CELL_TEMP: Final = "cellTemp"
FIELD_IN_EGY: Final = "inEgy"  # Pack lifetime charged energy in Wh (BLE cmd=120)
FIELD_IN_PW: Final = "inPw"
FIELD_OUT_EGY: Final = "outEgy"  # Pack lifetime discharged energy in Wh (BLE cmd=120)
FIELD_OUT_PW: Final = "outPw"
FIELD_SWITCH_STATE: Final = "switchSta"  # PlugSub current on/off state (0/1)
FIELD_SYS_SWITCH: Final = "sysSwitch"  # PlugSub desired on/off setter (0/1)
FIELD_SOCKET_PRIORITY: Final = "socketPri"  # PlugSub priority enable flag
FIELD_TODAY_ENERGY: Final = "todayEgy"
FIELD_TOTAL_ENERGY: Final = "totalEgy"
FIELD_USE_ENERGY: Final = "useEnergy"
FIELD_CHARGING_ENERGY: Final = "chargingEnergy"
FIELD_DISCHARGING_ENERGY: Final = "dischargingEnergy"
FIELD_RB: Final = "rb"
FIELD_IP: Final = "ip"
FIELD_BLE_BOX_MAINS_POWER: Final = "bleBoxMainsPower"
FIELD_BLE_BOX_HOUSE_POWER: Final = "bleBoxHousePower"
FIELD_BLE_PORTABLE_INPUT_POWER: Final = "blePortableInputPower"
FIELD_BLE_PORTABLE_OUTPUT_POWER: Final = "blePortableOutputPower"
FIELD_OP: Final = "op"
FIELD_STANDBY_PW: Final = "standbyPw"
FIELD_SW_EPS_IN_PW: Final = "swEpsInPw"
FIELD_SW_EPS_OUT_PW: Final = "swEpsOutPw"
FIELD_STAT: Final = "stat"
FIELD_ONGRID_STAT: Final = "ongridStat"
FIELD_CT_STAT: Final = "ctStat"
FIELD_GRID_STATE: Final = "gridSate"
FIELD_ENERGY_PLAN_PW: Final = "energyPlanPw"
FIELD_MAX_SYS_OUT_PW: Final = "maxSysOutPw"
FIELD_MAX_SYS_IN_PW: Final = "maxSysInPw"
FIELD_FUNC_ENABLE: Final = "funcEnable"
FIELD_IS_FIRMWARE_UPGRADE: Final = "isFirmwareUpgrade"
FIELD_IN_ONGRID_PW: Final = "inOngridPw"
FIELD_GRID_IN_PW: Final = "gridInPw"
FIELD_IN_GRID_SIDE_PW: Final = "inGridSidePw"
FIELD_OUT_ONGRID_PW: Final = "outOngridPw"
FIELD_GRID_OUT_PW: Final = "gridOutPw"
FIELD_OUT_GRID_SIDE_PW: Final = "outGridSidePw"

# MQTT credential keys returned by login and consumed by mqtt_push.py.
FIELD_IAC: Final = "iac"  # AC input current (A)
FIELD_IACPW: Final = "iacPw"  # AC input power (W)
FIELD_ACCD: Final = "accd"  # AC delayed-start remaining time (seconds)
FIELD_ACIP: Final = "acip"  # AC input power alt (W)
FIELD_CIP: Final = "cip"  # Charging input power (W)
FIELD_IDC: Final = "idc"  # Portable App field; unit and meaning not established
FIELD_ACOV: Final = "acov"  # AC output voltage (V)
FIELD_ACOV1: Final = "acov1"  # AC output voltage 2 (V)
FIELD_ACOHZ: Final = "acohz"  # AC output frequency (Hz)
FIELD_ACPS: Final = "acps"  # AC output apparent power (VA)
FIELD_ACPSP: Final = "acpsp"  # Portable DC-input sum component (tenths)
FIELD_ACPSS: Final = "acpss"  # Portable DC-input icon state
FIELD_ACDT: Final = "acdt"  # AC delayed-start setting (seconds)
FIELD_ACMODE: Final = "acmode"  # AC output mode
FIELD_OAC: Final = "oac"  # AC output power (W)
FIELD_OAC2: Final = "oac2"  # AC output power 2 (W)
FIELD_OACPW: Final = "oacPw"  # AC output power main (W)
FIELD_OACT: Final = "oact"  # Portable AC output countdown (seconds)
FIELD_ODC_PORT: Final = "odc"  # Portable DC output switch state
FIELD_ODCC: Final = "odcc"  # DC/car output enable flag (0/1), not a current reading
FIELD_ODCCT: Final = "odcct"  # Portable car output countdown (seconds)
FIELD_ODCT: Final = "odct"  # Portable DC output countdown (seconds)
FIELD_ODCU: Final = "odcu"  # DC/USB output enable flag (0/1), not a voltage reading
FIELD_ODCUT: Final = "odcut"  # Portable USB output countdown (seconds)
FIELD_ODC_PRIO: Final = "odcPrio"  # DC output priority setting
FIELD_ODC_PRIO_SOC: Final = "odcPrioSoc"  # DC output priority SOC threshold
FIELD_OUT_PRIO: Final = "outPrio"  # Output priority mode
FIELD_OAC1_NAME: Final = "oac1Name"  # AC output 1 name
FIELD_OAC1_PRIO: Final = "oac1Prio"  # AC output 1 priority
FIELD_OAC1_PRIO_SOC: Final = "oac1PrioSoc"  # AC output 1 priority SOC
FIELD_OAC2_NAME: Final = "oac2Name"  # AC output 2 name
FIELD_OAC2_PRIO: Final = "oac2Prio"  # AC output 2 priority
FIELD_OAC2_PRIO_SOC: Final = "oac2PrioSoc"  # AC output 2 priority SOC
FIELD_OACL1: Final = "oacl1"  # Portable AC port 1 switch state
FIELD_OACL1_PW: Final = "oacl1Pw"  # AC output line 1 power main (W)
FIELD_OACL2: Final = "oacl2"  # Portable AC port 2 switch state
FIELD_OACL2_PW: Final = "oacl2Pw"  # AC output line 2 power main (W)
FIELD_OACT1: Final = "oact1"  # Portable AC port 1 timer (seconds)
FIELD_OACT2: Final = "oact2"  # Portable AC port 2 timer (seconds)
FIELD_DHG_RECALL: Final = "dhg_recall"  # Discharge recall flag
FIELD_USBA1: Final = "usba1"  # USB-A port 1 power (W)
FIELD_USBA2: Final = "usba2"  # USB-A port 2 power (W)
FIELD_USBA3: Final = "usba3"  # USB-A port 3 power (W)
FIELD_USBC1: Final = "usbc1"  # USB-C port 1 power (W)
FIELD_USBC2: Final = "usbc2"  # USB-C port 2 power (W)
FIELD_USBC3: Final = "usbc3"  # USB-C port 3 power (W)
FIELD_IPAL_PW: Final = "ipalPw"  # Input power allocation (W)
FIELD_OPAL_PW: Final = "opalPw"  # Output power allocation (W)
FIELD_TA: Final = "ta"  # Temperature alarm
FIELD_TP: Final = "tp"  # Portable scheduled-task icon input
FIELD_TT: Final = "tt"  # Portable scheduled-task icon input for box mode
FIELD_EN: Final = "en"  # Box/Portable operating mode
FIELD_SS: Final = "ss"  # System status/switch state
FIELD_DT: Final = "dt"  # Discharge time (min)
FIELD_WSS: Final = "wss"  # WiFi switch status
FIELD_AST: Final = "ast"  # Auto standby timer
FIELD_PAL: Final = "pal"  # Portable merge-icon input
FIELD_BC: Final = "bc"  # Portable custom battery threshold (percent)
FIELD_BT: Final = "bt"  # Portable raw temperature key; distinct from cellTemp
FIELD_BLS: Final = "bls"  # Model-specific status
FIELD_IS_PACK_CONNECT: Final = "isPackConnect"  # External pack connected
FIELD_CL: Final = "cl"  # Charge limit
FIELD_DL: Final = "dl"  # Discharge limit
FIELD_CS: Final = "cs"  # Portable charging mode
FIELD_CSC: Final = "csc"  # Portable configured charging power (W)
FIELD_CSL: Final = "csl"  # Portable minimum charging power (W)
FIELD_CST: Final = "cst"  # Portable maximum charging power (W)
FIELD_COP: Final = "cop"  # Portable shared DC output power (W)
FIELD_PC: Final = "pc"  # Portable parallel-port charge/discharge state
FIELD_PM: Final = "pm"  # Power mode
FIELD_PMB: Final = "pmb"  # Power mode backup
FIELD_LM: Final = "lm"  # Portable light mode
FIELD_PSS: Final = "pss"  # Power source selector
FIELD_BOX_AUTO_BACKUP_RESERVE: Final = "autoDt"
FIELD_BOX_SCHEDULED_BACKUP_RESERVE: Final = "cdsDt"
FIELD_BOX_SELF_USE_BACKUP_RESERVE: Final = "selfDt"
FIELD_BOX_CIRCUIT_RESERVE_THRESHOLD: Final = "ddt"
FIELD_BOX_BACKUP_PERIOD_ENABLED: Final = "ps"
FIELD_BOX_BACKUP_EFFECTIVE_PERIOD: Final = "pst"
BOX_FAULT_FIELDS: Final = (
    "gs",
    "es",
    "bs1",
    "bs2",
    "ol",
    "ntc",
    "loc",
    "moc",
    "ec1",
    "ec2",
    "ta1",
    "ta2",
)
FIELD_SFC: Final = "sfc"  # Portable super-charge setting
FIELD_SRL: Final = "srl"
FIELD_SRFC: Final = "srfc"
PORTABLE_RESERVE_MODELS: Final = frozenset({36, 37, 38})
PORTABLE_CT_PANEL_MODEL_CODE: Final = 4007
PORTABLE_PEAK_THROUGH_MODELS: Final = frozenset({
    26,
    27,
    28,
    29,
    30,
    31,
    32,
    33,
    36,
    37,
    39,
    40,
    41,
})
PORTABLE_TOU_QUERY_MODELS: Final = PORTABLE_PEAK_THROUGH_MODELS | frozenset({
    14,
    17,
    19,
    20,
    21,
    24,
    38,
})
PORTABLE_PEAK_THROUGH_MIN: Final = 10
PORTABLE_PEAK_THROUGH_MAX: Final = 90
PORTABLE_LIGHT_DETAIL_MODELS: Final = frozenset({
    23,
    24,
    26,
    27,
    28,
    29,
    30,
    31,
    32,
    33,
    34,
    36,
    37,
    39,
    40,
    41,
})
PORTABLE_OUTPUT_PRIORITY_MODELS: Final = frozenset({27, 31, 32, 36, 37})
PORTABLE_UPS_MODE_MODELS: Final = frozenset({23, 24})
PORTABLE_AC_TRANSFER_MODE_MODELS: Final = frozenset({26})
PORTABLE_RESERVE_ALLOWED_VALUES: Final = tuple(range(10, 91, 5))
PORTABLE_ENERGY_SAVING_MINUTES: Final = {
    **dict.fromkeys((1, 2, 4, 5, 6, 7, 26, 34, 35), (480, 720, 1440, 0)),
    **dict.fromkeys((8, 9, 10, *range(12, 26), 38), (120, 480, 720, 1440, 0)),
    **dict.fromkeys(
        (27, 28, 29, 30, 31, 32, 33, 36, 37, 39, 40, 41),
        (60, 120, 480, 720, 1440, 0),
    ),
}
PORTABLE_WORKING_MODES: Final = {
    **dict.fromkeys((13, 14, 17, 19, 20, 21, 22, 24), (0, 1, 2)),
    **dict.fromkeys((27, 28, 29, 30, 31, 32, 33, 39, 40, 41), (0, 1, 2, 3)),
    **dict.fromkeys((36, 37), (0, 1, 2, 3, 5)),
    26: (3, 4),
    38: (0, 1, 2, 5),
}
FIELD_SLTB: Final = "sltb"  # Select time base
FIELD_UPS: Final = "ups"  # UPS mode
FIELD_BOX: Final = "box"  # Box status
FIELD_BPC: Final = "bpc"  # Portable peak-through charge limit (percent)
FIELD_F: Final = "f"  # Context-specific: Portable Wi-Fi names or OTA firmware type
FIELD_N: Final = "n"  # Negative (energy/power)
FIELD_P: Final = "p"  # Positive (energy/power)
FIELD_TOTAL_N: Final = "totalN"
FIELD_TOTAL_P: Final = "totalP"
FIELD_COUNT: Final = "count"
FIELD_LINK_TYPE: Final = "linkType"
FIELD_PARAM: Final = "param"
FIELD_AUTHORIZE_TYPE: Final = "authorizeType"
FIELD_BATTERY_SOURCES: Final = "batterySources"
FIELD_BATTERY_USAGE: Final = "batteryUsage"
FIELD_CREATE_TIME: Final = "createTime"
FIELD_HOME_SOURCES: Final = "homeSources"
FIELD_IS_DELETE: Final = "isDelete"
FIELD_IS_SET_PRICE: Final = "isSetPrice"
FIELD_MODEL_ID: Final = "modelId"
FIELD_PV_SOURCES: Final = "pvSources"
FIELD_PV_USAGE: Final = "pvUsage"
FIELD_SHOW_DASH: Final = "showDash"
FIELD_SYSTEM_STATE: Final = "systemState"
FIELD_UPDATE_TIME: Final = "updateTime"
FIELD_WEATHER: Final = "weather"

# MQTT credential keys returned by login and consumed by mqtt_push.py
FIELD_USER_ID: Final = "userId"
# Share QR code wire key (device/bind/qrcode payload).
FIELD_QR_CODE_ID: Final = "qrCodeId"
FIELD_MQTT_PASSWORD: Final = "mqttPassWord"
MQTT_CREDENTIAL_CLIENT_ID: Final = "client_id"
MQTT_CREDENTIAL_USERNAME: Final = "username"
MQTT_CREDENTIAL_PASSWORD: Final = "password"
MQTT_CREDENTIAL_USER_ID: Final = "user_id"

# Smart-meter/CT wire keys. These are app payload names; centralizing them keeps
# CT-derived diagnostics and helper math aligned without changing CT behavior.
FIELD_CT_POWER: Final = "power"
FIELD_CT_POWER1: Final = "power1"
FIELD_CT_POWER2: Final = "power2"
FIELD_CT_POWER3: Final = "power3"
FIELD_CT_VOLT: Final = "volt"
FIELD_CT_VOLT1: Final = "volt1"
FIELD_CT_VOLT2: Final = "volt2"
FIELD_CT_VOLT3: Final = "volt3"
FIELD_CT_CURRENT: Final = "curr"
FIELD_CT_CURRENT1: Final = "curr1"
FIELD_CT_CURRENT2: Final = "curr2"
FIELD_CT_CURRENT3: Final = "curr3"
FIELD_CT_FREQUENCY: Final = "freq"
FIELD_CT_POWER_FACTOR: Final = "fact"
FIELD_CT_POWER_FACTOR1: Final = "fact1"
FIELD_CT_POWER_FACTOR2: Final = "fact2"
FIELD_CT_POWER_FACTOR3: Final = "fact3"
# AccCTBody apparent / reactive power per source-of-
# truth/jackery_entity_field_candidates_v2:
# ``ap``/``ap1..3`` = apparent power (VA), ``rep``/``rep1..3`` = reactive
# power (var). Total + per-phase variants mirror the active-power layout.
FIELD_CT_APPARENT_POWER: Final = "ap"
FIELD_CT_APPARENT_POWER1: Final = "ap1"
FIELD_CT_APPARENT_POWER2: Final = "ap2"
FIELD_CT_APPARENT_POWER3: Final = "ap3"
FIELD_CT_REACTIVE_POWER: Final = "rep"
FIELD_CT_REACTIVE_POWER1: Final = "rep1"
FIELD_CT_REACTIVE_POWER2: Final = "rep2"
FIELD_CT_REACTIVE_POWER3: Final = "rep3"
ACC_CT_BODY_MEASUREMENT_FIELDS: Final = frozenset({
    FIELD_CT_VOLT,
    FIELD_CT_VOLT1,
    FIELD_CT_VOLT2,
    FIELD_CT_VOLT3,
    FIELD_CT_CURRENT,
    FIELD_CT_CURRENT1,
    FIELD_CT_CURRENT2,
    FIELD_CT_CURRENT3,
    FIELD_CT_FREQUENCY,
    FIELD_CT_POWER_FACTOR,
    FIELD_CT_POWER_FACTOR1,
    FIELD_CT_POWER_FACTOR2,
    FIELD_CT_POWER_FACTOR3,
    FIELD_CT_APPARENT_POWER,
    FIELD_CT_APPARENT_POWER1,
    FIELD_CT_APPARENT_POWER2,
    FIELD_CT_APPARENT_POWER3,
    FIELD_CT_REACTIVE_POWER,
    FIELD_CT_REACTIVE_POWER1,
    FIELD_CT_REACTIVE_POWER2,
    FIELD_CT_REACTIVE_POWER3,
})
CT_THIRD_PV_POWER_PAIRS: Final = (
    ("l2tPhasePw", "l2tnPhasePw"),
    ("l2aPhasePw", "l2anPhasePw"),
    ("l2bPhasePw", "l2bnPhasePw"),
    ("l2cPhasePw", "l2cnPhasePw"),
)
CT_THIRD_PV_POWER_FIELDS: Final = frozenset(
    field for pair in CT_THIRD_PV_POWER_PAIRS for field in pair
)
ACC_CT_L2_POWER_FIELDS: Final = frozenset({
    "l2power",
    "l2power1",
    "l2power2",
    "l2power3",
})
ACC_CT_L2_RAW_FIELDS: Final = frozenset({
    "l2ap",
    "l2ap1",
    "l2ap2",
    "l2ap3",
    "l2curr",
    "l2curr1",
    "l2curr2",
    "l2curr3",
    "l2fact",
    "l2fact1",
    "l2fact2",
    "l2fact3",
    "l2freq",
    "l2rep",
    "l2rep1",
    "l2rep2",
    "l2rep3",
})
FIELD_SYS_TOTAL_PV_PW: Final = "sysTotalPvPw"
FIELD_PV_MAX_CHG_POWER: Final = "pvMaxChgPower"
FIELD_DEVICE_ONLINE_TIME: Final = "onlineTime"
FIELD_DEVICE_OFFLINE_TIME: Final = "offlineTime"
PAYLOAD_DEVICE_ALERT: Final = "device_alert"
CONF_ENABLE_UNREDACTED_DEBUG: Final = "enable_unredacted_debug"
DEFAULT_ENABLE_UNREDACTED_DEBUG: Final = False
# CtSub.funForm per source-of-truth/jackery_entity_field_candidates_v2.html:
# CT function-form / wiring-mode identifier (1-phase vs 3-phase config).
# Exposed as diagnostic — useful for troubleshooting an unexpected CT layout.
FIELD_CT_FUN_FORM: Final = "funForm"
FIELD_CT_SCHE_PHASE: Final = "schePhase"
FIELD_CT_TOTAL_PHASE_POWER: Final = "tPhasePw"
FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER: Final = "tnPhasePw"
FIELD_CT_A_PHASE_POWER: Final = "aPhasePw"
FIELD_CT_B_PHASE_POWER: Final = "bPhasePw"
FIELD_CT_C_PHASE_POWER: Final = "cPhasePw"
FIELD_CT_A_NEGATIVE_PHASE_POWER: Final = "anPhasePw"
FIELD_CT_B_NEGATIVE_PHASE_POWER: Final = "bnPhasePw"
FIELD_CT_C_NEGATIVE_PHASE_POWER: Final = "cnPhasePw"
FIELD_CT_TOTAL_PHASE_ENERGY: Final = "tPhaseEgy"
FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY: Final = "tnPhaseEgy"
FIELD_CT_A_PHASE_ENERGY: Final = "aPhaseEgy"
FIELD_CT_B_PHASE_ENERGY: Final = "bPhaseEgy"
FIELD_CT_C_PHASE_ENERGY: Final = "cPhaseEgy"
FIELD_CT_A_NEGATIVE_PHASE_ENERGY: Final = "anPhaseEgy"
FIELD_CT_B_NEGATIVE_PHASE_ENERGY: Final = "bnPhaseEgy"
FIELD_CT_C_NEGATIVE_PHASE_ENERGY: Final = "cnPhaseEgy"
CT_PHASE_POWER_PAIRS: Final = (
    (FIELD_CT_A_PHASE_POWER, FIELD_CT_A_NEGATIVE_PHASE_POWER),
    (FIELD_CT_B_PHASE_POWER, FIELD_CT_B_NEGATIVE_PHASE_POWER),
    (FIELD_CT_C_PHASE_POWER, FIELD_CT_C_NEGATIVE_PHASE_POWER),
)
CT_TOTAL_POWER_PAIR: Final = (
    FIELD_CT_TOTAL_PHASE_POWER,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER,
)
CT_POSITIVE_PHASE_POWER_FIELDS: Final = (
    FIELD_CT_A_PHASE_POWER,
    FIELD_CT_B_PHASE_POWER,
    FIELD_CT_C_PHASE_POWER,
)
CT_NEGATIVE_PHASE_POWER_FIELDS: Final = (
    FIELD_CT_A_NEGATIVE_PHASE_POWER,
    FIELD_CT_B_NEGATIVE_PHASE_POWER,
    FIELD_CT_C_NEGATIVE_PHASE_POWER,
)
CT_PHASE_ENERGY_PAIRS: Final = (
    (FIELD_CT_A_PHASE_ENERGY, FIELD_CT_A_NEGATIVE_PHASE_ENERGY),
    (FIELD_CT_B_PHASE_ENERGY, FIELD_CT_B_NEGATIVE_PHASE_ENERGY),
    (FIELD_CT_C_PHASE_ENERGY, FIELD_CT_C_NEGATIVE_PHASE_ENERGY),
)
CT_TOTAL_ENERGY_PAIR: Final = (
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
)
CT_ATTRIBUTE_FIELDS: Final = (
    FIELD_SCAN_NAME,
    FIELD_TYPE_NAME,
    FIELD_SUB_TYPE,
    FIELD_DEV_TYPE,
    FIELD_CT_VOLT,
    FIELD_CT_VOLT1,
    FIELD_CT_VOLT2,
    FIELD_CT_VOLT3,
    FIELD_CT_CURRENT,
    FIELD_CT_CURRENT1,
    FIELD_CT_CURRENT2,
    FIELD_CT_CURRENT3,
    FIELD_CT_FREQUENCY,
    FIELD_CT_POWER_FACTOR,
    FIELD_CT_A_PHASE_POWER,
    FIELD_CT_B_PHASE_POWER,
    FIELD_CT_C_PHASE_POWER,
    FIELD_CT_TOTAL_PHASE_POWER,
    FIELD_CT_A_NEGATIVE_PHASE_POWER,
    FIELD_CT_B_NEGATIVE_PHASE_POWER,
    FIELD_CT_C_NEGATIVE_PHASE_POWER,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER,
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
)

FIELD_TARGET_MODULE_VERSION: Final = "targetModuleVersion"
FIELD_UPGRADE_TYPE: Final = "upgradeType"
FIELD_POWER_PRICE_RESOURCE: Final = "powerPriceResource"
FIELD_LOGIN_ALLOWED: Final = "loginAllowed"

MAIN_PROPERTY_ALIAS_PAIRS: Final = (
    (FIELD_SOC_CHARGE_LIMIT, FIELD_SOC_CHG_LIMIT),
    (FIELD_SOC_DISCHARGE_LIMIT, FIELD_SOC_DISCHG_LIMIT),
)

TASK_PLAN_BODY: Final = FIELD_BODY
TASK_PLAN_TASKS: Final = "tasks"
TIMER_TASK_ACTION_ADD: Final = 1
TIMER_TASK_ACTION_DELETE: Final = 2
TIMER_TASK_ACTION_UPDATE: Final = 3
TIMER_TASK_ACTION_READ: Final = 4
TIMER_TASK_TYPE_SMART_PLUG: Final = 1
TIMER_TASK_TYPE_CUSTOM_MODE: Final = 2
TIMER_TASK_TYPE_TIME_ELEC: Final = 3

# MQTT subdevice routing and mirroring keys documented in PROTOCOL.md.
FIELD_CT_TEMPERATURE_C: Final = "temperature_c"
CT_METER_KEYS: Final = frozenset({
    FIELD_CT_TEMPERATURE_C,
    FIELD_CT_POWER,
    FIELD_CT_POWER1,
    FIELD_CT_POWER2,
    FIELD_CT_POWER3,
    FIELD_CT_VOLT,
    FIELD_CT_VOLT1,
    FIELD_CT_VOLT2,
    FIELD_CT_VOLT3,
    FIELD_CT_CURRENT,
    FIELD_CT_CURRENT1,
    FIELD_CT_CURRENT2,
    FIELD_CT_CURRENT3,
    FIELD_CT_FREQUENCY,
    FIELD_CT_POWER_FACTOR,
    FIELD_CT_POWER_FACTOR1,
    FIELD_CT_POWER_FACTOR2,
    FIELD_CT_POWER_FACTOR3,
    FIELD_CT_APPARENT_POWER,
    FIELD_CT_APPARENT_POWER1,
    FIELD_CT_APPARENT_POWER2,
    FIELD_CT_APPARENT_POWER3,
    FIELD_CT_REACTIVE_POWER,
    FIELD_CT_REACTIVE_POWER1,
    FIELD_CT_REACTIVE_POWER2,
    FIELD_CT_REACTIVE_POWER3,
    FIELD_CT_A_PHASE_POWER,
    FIELD_CT_B_PHASE_POWER,
    FIELD_CT_C_PHASE_POWER,
    FIELD_CT_TOTAL_PHASE_POWER,
    FIELD_CT_A_NEGATIVE_PHASE_POWER,
    FIELD_CT_B_NEGATIVE_PHASE_POWER,
    FIELD_CT_C_NEGATIVE_PHASE_POWER,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER,
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
})
SUBDEVICE_HINT_KEYS: Final = frozenset({
    FIELD_SCAN_NAME,
    FIELD_SUB_TYPE,
    FIELD_DEV_TYPE,
    FIELD_CT_A_PHASE_POWER,
    FIELD_CT_B_PHASE_POWER,
    FIELD_CT_C_PHASE_POWER,
    FIELD_CT_TOTAL_PHASE_POWER,
    FIELD_CT_A_NEGATIVE_PHASE_POWER,
    FIELD_CT_B_NEGATIVE_PHASE_POWER,
    FIELD_CT_C_NEGATIVE_PHASE_POWER,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER,
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
})
SUBDEVICE_ONLY_PROPERTY_KEYS: Final = frozenset({
    FIELD_SCAN_NAME,
    FIELD_SUB_TYPE,
    FIELD_DEV_TYPE,
    FIELD_DEVICE_SN,
    FIELD_CMD,
    "messageId",
    "funForm",
    "schePhase",
    FIELD_CT_FUN_FORM,
    FIELD_CT_SCHE_PHASE,
    FIELD_COMM_MODE,
    FIELD_COMM_STATE,
    FIELD_IN_PW,
    FIELD_OUT_PW,
    FIELD_CT_A_PHASE_POWER,
    FIELD_CT_B_PHASE_POWER,
    FIELD_CT_C_PHASE_POWER,
    FIELD_CT_TOTAL_PHASE_POWER,
    FIELD_CT_A_NEGATIVE_PHASE_POWER,
    FIELD_CT_B_NEGATIVE_PHASE_POWER,
    FIELD_CT_C_NEGATIVE_PHASE_POWER,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER,
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
})
SUBDEVICE_MAIN_MIRROR_KEYS: Final = frozenset({
    FIELD_IN_GRID_SIDE_PW,
    FIELD_OUT_GRID_SIDE_PW,
    FIELD_GRID_IN_PW,
    FIELD_GRID_OUT_PW,
    FIELD_IN_ONGRID_PW,
    FIELD_OUT_ONGRID_PW,
    FIELD_OTHER_LOAD_PW,
    FIELD_MAX_FEED_GRID,
    FIELD_MAX_GRID_STD_PW,
    FIELD_MAX_OUT_PW,
    FIELD_MAX_INV_STD_PW,
    FIELD_OFF_GRID_TIME,
    FIELD_OFF_GRID_DOWN,
    FIELD_TEMP_UNIT,
    FIELD_WORK_MODEL,
    FIELD_WPS,
    FIELD_WPC,
    FIELD_MINS_INTERVAL,
    FIELD_IS_AUTO_STANDBY,
    FIELD_AUTO_STANDBY,
    FIELD_IS_FOLLOW_METER_PW,
    FIELD_DEFAULT_PW,
    FIELD_STANDBY_PW,
    FIELD_SW_EPS,
    FIELD_SW_EPS_STATE,
    FIELD_SW_EPS_IN_PW,
    FIELD_SW_EPS_OUT_PW,
    FIELD_REBOOT,
    FIELD_ONLINE,
})
SYSTEM_INFO_KEYS: Final = frozenset({
    FIELD_STAT,
    FIELD_ONGRID_STAT,
    FIELD_CT_STAT,
    FIELD_GRID_STATE,
    FIELD_ENERGY_PLAN_PW,
    FIELD_MAX_SYS_OUT_PW,
    FIELD_MAX_SYS_IN_PW,
    FIELD_WPS,
    FIELD_WPC,
    FIELD_WORK_MODEL,
    FIELD_MAX_FEED_GRID,
    FIELD_FUNC_ENABLE,
    FIELD_STANDBY_PW,
    FIELD_OFF_GRID_DOWN,
    FIELD_OFF_GRID_TIME,
    FIELD_IS_AUTO_STANDBY,
    FIELD_TEMP_UNIT,
    FIELD_DEFAULT_PW,
    FIELD_IS_FOLLOW_METER_PW,
    FIELD_BAT_STATE,
    FIELD_SOC,
})
# "bt" is also a portable head property. An isolated temperature value
# cannot prove battery-pack ownership or divert the whole live frame.
BATTERY_PACK_HINT_KEYS: Final = frozenset({
    FIELD_BAT_SOC,
    FIELD_IN_PW,
    FIELD_OUT_PW,
    FIELD_IN_EGY,
    FIELD_OUT_EGY,
    FIELD_RB,
    FIELD_IP,
    FIELD_OP,
    FIELD_VERSION,
    FIELD_CURRENT_VERSION,
    FIELD_UPDATE_STATUS,
    FIELD_IS_FIRMWARE_UPGRADE,
})


# Normalized metadata/series keys used by app-period helpers. Request metadata is
# attached by api.py so entity diagnostics can show the exact documented
# begin/end/dateType range from PROTOCOL.md.
APP_REQUEST_META: Final = "_request"
APP_REQUEST_DATE_TYPE: Final = "dateType"
APP_REQUEST_DATE_TYPE_ALT: Final = "date_type"

# App 2.4.0 added a ``type`` query param to the CT/meter stat endpoints; app
# 2.1.1 had no such field. Omitting it makes the cloud answer ``code=0,
# msg=SUCCESS`` with an empty shell (no ``x`` array, zero-length series), which
# the zero-payload guard then correctly drops.
# Verified against APP 2.4.0 smali: ``CtStatApi.type:Ljava/lang/Integer;`` is set
# from ``SmartElectricityMeterPanelActivity.showL2Path:Z`` via
# ``Integer.valueOf(bool)``; ``CtStatChartActivity`` defaults it to
# ``getInt("type", 0)``. Only 0 and 1 are reachable.
APP_REQUEST_STAT_TYPE: Final = "type"
CT_STAT_TYPE_L1: Final = 0
CT_STAT_TYPE_L2: Final = 1
APP_REQUEST_BEGIN_DATE: Final = "beginDate"
APP_REQUEST_BEGIN_DATE_ALT: Final = "begin_date"
APP_REQUEST_END_DATE: Final = "endDate"
APP_REQUEST_END_DATE_ALT: Final = "end_date"
APP_STAT_UNIT: Final = "unit"
APP_UNIT_KWH: Final = "kwh"
# Die Stat-Bodys (CtStatApi.Bean, EpsStatApi.Bean u. a.) fuehren ``unit`` als
# eigenes Feld mit Default "kWh". Wh ist ebenso zulaessig; frueher wurde jede
# Nicht-kWh-Antwort verworfen, wodurch eine Wh-Antwort still zu fehlenden Werten
# fuehrte (bzw. bei ungeprueftem Durchreichen zum Faktor-1000-Fehler).
APP_UNIT_WH: Final = "wh"
APP_CHART_LABELS: Final = "x"
APP_CHART_SERIES_Y: Final = "y"
APP_CHART_SERIES_Y1: Final = "y1"
APP_CHART_SERIES_Y2: Final = "y2"
APP_CHART_SERIES_Y3: Final = "y3"
APP_CHART_SERIES_Y4: Final = "y4"
APP_CHART_SERIES_Y5: Final = "y5"
APP_CHART_SERIES_Y6: Final = "y6"
APP_HOME_GRID_SERIES_KEYS: Final = (APP_CHART_SERIES_Y1, APP_CHART_SERIES_Y2)

# The App's REST statistics accept day/week/month/year. "hour" is
# reserved for internal chart/Recorder diagnostics: request five-minute
# samples with dateType=day, never dateType=hour (Jackery code 10422).
DATE_TYPE_HOUR: Final = "hour"
DATE_TYPE_DAY: Final = "day"
DATE_TYPE_WEEK: Final = "week"
DATE_TYPE_MONTH: Final = "month"
DATE_TYPE_YEAR: Final = "year"
APP_PERIOD_DATE_TYPES: Final = (
    DATE_TYPE_DAY,
    DATE_TYPE_WEEK,
    DATE_TYPE_MONTH,
    DATE_TYPE_YEAR,
)
APP_CHART_DATE_TYPES: Final = (DATE_TYPE_WEEK, DATE_TYPE_MONTH, DATE_TYPE_YEAR)

# External statistic buckets. The normal entities stay period totals; these
# bucket names identify HA-recorder series imported from the app chart arrays.
EXTERNAL_STAT_BUCKET_DAY: Final = "day_hourly"
EXTERNAL_STAT_BUCKET_DAY_HOURLY: Final = "day_hourly"
EXTERNAL_STAT_BUCKET_WEEK_DAILY: Final = "week_daily"
EXTERNAL_STAT_BUCKET_MONTH_DAILY: Final = "month_daily"
EXTERNAL_STAT_BUCKET_YEAR_MONTHLY: Final = "year_monthly"
APP_DAY_CHART_BUCKET_LABEL: Final = "hourly app day buckets from 5-minute power curves"
APP_CHART_BUCKET_BY_DATE_TYPE: Final = {
    DATE_TYPE_DAY: EXTERNAL_STAT_BUCKET_DAY,
    DATE_TYPE_WEEK: EXTERNAL_STAT_BUCKET_WEEK_DAILY,
    DATE_TYPE_MONTH: EXTERNAL_STAT_BUCKET_MONTH_DAILY,
    DATE_TYPE_YEAR: EXTERNAL_STAT_BUCKET_YEAR_MONTHLY,
}
APP_CHART_BUCKET_LABEL_BY_DATE_TYPE: Final = {
    DATE_TYPE_DAY: "daily app chart buckets for the current day",
    DATE_TYPE_WEEK: "daily app chart buckets for the current week",
    DATE_TYPE_MONTH: "daily app chart buckets for the current month",
    DATE_TYPE_YEAR: "monthly app chart buckets for the current year",
}
APP_CHART_STAT_PERIODS: Final = tuple(
    (
        date_type,
        APP_CHART_BUCKET_BY_DATE_TYPE[date_type],
        APP_CHART_BUCKET_LABEL_BY_DATE_TYPE[date_type],
    )
    for date_type in APP_CHART_DATE_TYPES
)


# Repair/data-quality diagnostics. These do not change entity values; they only
# surface contradictions between documented app sources. Keep the dict keys
# centralized because coordinator, diagnostics and tests read the same payload.
DATA_QUALITY_LEVEL_WARNING: Final = "warning"
DATA_QUALITY_KEY_LEVEL: Final = "level"
DATA_QUALITY_KEY_REASON: Final = "reason"
DATA_QUALITY_KEY_METRIC_KEY: Final = "metric_key"
DATA_QUALITY_KEY_LABEL: Final = "label"
DATA_QUALITY_KEY_SOURCE_SECTION: Final = "source_section"
DATA_QUALITY_KEY_SOURCE_VALUE: Final = "source_value"
DATA_QUALITY_KEY_REFERENCE_SECTION: Final = "reference_section"
DATA_QUALITY_KEY_REFERENCE_VALUE: Final = "reference_value"
DATA_QUALITY_KEY_SOURCE_REQUEST: Final = "source_request"
DATA_QUALITY_KEY_REFERENCE_REQUEST: Final = "reference_request"
DATA_QUALITY_KEY_SOURCE_CHART_SERIES_KEY: Final = "source_chart_series_key"
DATA_QUALITY_KEY_REFERENCE_CHART_SERIES_KEY: Final = "reference_chart_series_key"
DATA_QUALITY_KEY_TOTAL_METHOD: Final = "total_method"
DATA_QUALITY_REASON_YEAR_LESS_THAN_MONTH: Final = "year_less_than_month"
DATA_QUALITY_REASON_YEAR_LESS_THAN_WEEK: Final = "year_less_than_week"
DATA_QUALITY_REASON_MONTH_LESS_THAN_WEEK: Final = "month_less_than_week"
DATA_QUALITY_REASON_LIFETIME_LESS_THAN_YEAR: Final = "lifetime_less_than_year"
DATA_QUALITY_REPAIR_EXAMPLE_LIMIT: Final = 3
REPAIR_ISSUE_APP_DATA_INCONSISTENCY: Final = "app_data_inconsistency"
REPAIR_TRANSLATION_APP_DATA_INCONSISTENCY: Final = "app_data_inconsistency"
REPAIR_ISSUE_DEVICE_NOT_ACTIVATED: Final = "device_not_activated"
REPAIR_TRANSLATION_DEVICE_NOT_ACTIVATED: Final = "device_not_activated"

# Internal metadata attached to corrected app statistic payloads. The raw cloud
# values remain visible in diagnostics while entity states use the guarded
# values produced from documented month endpoints.
APP_YEAR_BACKFILL_META: Final = "_year_month_backfill"
APP_TOTAL_GUARD_META: Final = "_total_lower_bound_guard"
APP_SAVINGS_CALC_META: Final = "_savings_calculation"

# Section prefixes and chart-series keys documented by PROTOCOL.md §2.
APP_SECTION_PV_STAT: Final = "device_pv_stat"
APP_SECTION_HOME_STAT: Final = "device_home_stat"
APP_SECTION_BATTERY_STAT: Final = "device_battery_stat"
APP_SECTION_HOME_TRENDS: Final = "home_trends"
APP_SECTION_PV_TRENDS: Final = "pv_trends"
APP_SECTION_BATTERY_TRENDS: Final = "battery_trends"
APP_SECTION_CT_STAT: Final = "device_ct_stat"
APP_SECTION_EPS_STAT: Final = "device_eps_stat"
APP_SECTION_SYMMETRY_STAT: Final = "device_symmetry_stat"
APP_SECTION_SOCKET_STAT: Final = "device_socket_stat"
APP_SECTION_TODAY_ENERGY: Final = "device_today_energy"

APP_STAT_TOTAL_SOLAR_ENERGY: Final = "totalSolarEnergy"
APP_STAT_PV1_ENERGY: Final = "pv1Egy"
APP_STAT_PV2_ENERGY: Final = "pv2Egy"
APP_STAT_PV3_ENERGY: Final = "pv3Egy"
APP_STAT_PV4_ENERGY: Final = "pv4Egy"
APP_STAT_TOTAL_IN_GRID_ENERGY: Final = "totalInGridEnergy"
APP_STAT_TOTAL_OUT_GRID_ENERGY: Final = "totalOutGridEnergy"
APP_STAT_TOTAL_CHARGE: Final = "totalCharge"
APP_STAT_TOTAL_DISCHARGE: Final = "totalDischarge"
APP_STAT_TOTAL_CT_INPUT_ENERGY: Final = "totalInCtEnergy"
APP_STAT_TOTAL_CT_OUTPUT_ENERGY: Final = "totalOutCtEnergy"
# EpsStatApi$Bean per docs/html/jackery_http_model_fields_v2.html — EPS /
# off-grid in/out totals for a single dateType payload.
APP_STAT_TOTAL_IN_EPS_ENERGY: Final = "totalInEpsEnergy"
APP_STAT_TOTAL_OUT_EPS_ENERGY: Final = "totalOutEpsEnergy"
# TodayEnergyApi$Bean per App 2.4.x UI wiring — flat today KPI bean:
# ``de`` = battery, ``dg`` = grid, ``dh`` = home, ``ds`` = solar.
# BoxPanelActivity routes getters g/h/i/j to the corresponding
# tv_{battery,power,family,solar}_statistics_day binding fields.
APP_STAT_TODAY_BATTERY_ENERGY: Final = "de"
APP_STAT_TODAY_FEED_IN_ENERGY: Final = "de"
APP_STAT_TODAY_GRID_IMPORT_ENERGY: Final = "dg"
APP_STAT_TODAY_HOME_LOAD_ENERGY: Final = "dh"
APP_STAT_TODAY_SOLAR_ENERGY: Final = "ds"
# Internal metadata kept inside the compact-day payload when a documented
# fallback replaces a lagging App scalar. This preserves diagnostic provenance
# without changing any App-owned field name or value.
APP_TODAY_ENERGY_SOURCE_META: Final = "_source_provenance"
APP_STAT_TOTAL_TREND_CHARGE_ENERGY: Final = "totalChgEgy"
APP_STAT_TOTAL_TREND_DISCHARGE_ENERGY: Final = "totalDisChgEgy"
APP_STAT_TOTAL_HOME_ENERGY: Final = "totalHomeEgy"
APP_STAT_TODAY_LOAD: Final = "todayLoad"
# SystemStatisticApi today counters (types.py SystemStatistic DTO) — used
# to cross-confirm zero-only ``device_statistic`` day counters per
# AGENTS.md §2.2 rule 7 ("0 ignored unless confirmed by another source").
APP_STAT_TODAY_GENERATION: Final = "todayGeneration"
APP_STAT_TODAY_BATTERY_CHARGE: Final = "todayBatteryChg"
APP_STAT_TODAY_BATTERY_DISCHARGE: Final = "todayBatteryDisChg"
APP_STAT_TOTAL_GENERATION: Final = "totalGeneration"
APP_STAT_TOTAL_REVENUE: Final = "totalRevenue"
# PvStatApi$Bean per docs/html/jackery_http_model_fields_v2.html — separate
# from systemStatistic.totalRevenue (latter is the lifetime KPI).
# totalSolarRevenue is the periodic Jackery cloud "PV revenue" value tied
# to that period's PV energy and the configured tariff (singlePrice or
# dynamic). Currency arrives in PvStatApi$Bean.currency.
APP_STAT_TOTAL_SOLAR_REVENUE: Final = "totalSolarRevenue"
APP_STAT_PV_PROFIT: Final = "pvProfit"
APP_STAT_TOTAL_CARBON: Final = "totalCarbon"
APP_DEVICE_STAT_PV_ENERGY: Final = "pvEgy"
APP_DEVICE_STAT_BATTERY_CHARGE: Final = "batChgEgy"
APP_DEVICE_STAT_BATTERY_DISCHARGE: Final = "batDisChgEgy"
APP_DEVICE_STAT_ONGRID_INPUT: Final = "inOngridEgy"
APP_DEVICE_STAT_ONGRID_OUTPUT: Final = "outOngridEgy"
APP_DEVICE_STAT_BATTERY_TO_GRID: Final = "batOtGridEgy"
APP_DEVICE_STAT_PV_TO_BATTERY: Final = "pvOtBatEgy"
APP_DEVICE_STAT_ONGRID_TO_BATTERY: Final = "ongridOtBatEgy"
APP_DEVICE_STAT_EPS_INPUT: Final = "inEpsEgy"
APP_DEVICE_STAT_EPS_OUTPUT: Final = "outEpsEgy"
APP_DEVICE_STAT_AC_TO_BATTERY: Final = "acOtBatEgy"
APP_DEVICE_STAT_AC_TO_ONGRID: Final = "acOtOngridEgy"
APP_DEVICE_STAT_BATTERY_TO_AC: Final = "batOtAcEgy"
APP_DEVICE_STAT_ONGRID_TO_AC_LOAD: Final = "ongridOtAcLoadEgy"
APP_DEVICE_STAT_PV_TO_AC: Final = "pvOtAcEgy"
APP_DEVICE_STAT_PV_TO_ONGRID: Final = "pvOtOngridEgy"

APP_CHART_METRIC_KEY_BY_SECTION_PREFIX: Final = {
    APP_SECTION_PV_STAT: {
        APP_STAT_TOTAL_SOLAR_ENERGY: "pv_energy",
        APP_STAT_PV1_ENERGY: "pv1_energy",
        APP_STAT_PV2_ENERGY: "pv2_energy",
        APP_STAT_PV3_ENERGY: "pv3_energy",
        APP_STAT_PV4_ENERGY: "pv4_energy",
    },
    APP_SECTION_HOME_STAT: {
        APP_STAT_TOTAL_IN_GRID_ENERGY: "device_ongrid_input_energy",
        APP_STAT_TOTAL_OUT_GRID_ENERGY: "device_ongrid_output_energy",
    },
    APP_SECTION_BATTERY_STAT: {
        APP_STAT_TOTAL_CHARGE: "battery_charge_energy",
        APP_STAT_TOTAL_DISCHARGE: "battery_discharge_energy",
    },
    APP_SECTION_CT_STAT: {
        APP_STAT_TOTAL_CT_INPUT_ENERGY: "ct_input_energy",
        APP_STAT_TOTAL_CT_OUTPUT_ENERGY: "ct_output_energy",
    },
    APP_SECTION_EPS_STAT: {
        APP_STAT_TOTAL_IN_EPS_ENERGY: "eps_input_energy",
        APP_STAT_TOTAL_OUT_EPS_ENERGY: "eps_output_energy",
    },
    APP_SECTION_HOME_TRENDS: {
        APP_STAT_TOTAL_HOME_ENERGY: "home_energy",
    },
}

APP_CHART_STAT_METRICS: Final = (
    (APP_SECTION_PV_STAT, APP_STAT_TOTAL_SOLAR_ENERGY, "pv_energy", "PV energy"),
    (APP_SECTION_PV_STAT, APP_STAT_PV1_ENERGY, "pv1_energy", "PV1 energy"),
    (APP_SECTION_PV_STAT, APP_STAT_PV2_ENERGY, "pv2_energy", "PV2 energy"),
    (APP_SECTION_PV_STAT, APP_STAT_PV3_ENERGY, "pv3_energy", "PV3 energy"),
    (APP_SECTION_PV_STAT, APP_STAT_PV4_ENERGY, "pv4_energy", "PV4 energy"),
    (
        APP_SECTION_HOME_STAT,
        APP_STAT_TOTAL_IN_GRID_ENERGY,
        "device_ongrid_input_energy",
        "Device grid-side input energy",
    ),
    (
        APP_SECTION_HOME_STAT,
        APP_STAT_TOTAL_OUT_GRID_ENERGY,
        "device_ongrid_output_energy",
        "Device grid-side output energy",
    ),
    (
        APP_SECTION_BATTERY_STAT,
        APP_STAT_TOTAL_CHARGE,
        "battery_charge_energy",
        "Battery charge energy",
    ),
    (
        APP_SECTION_BATTERY_STAT,
        APP_STAT_TOTAL_DISCHARGE,
        "battery_discharge_energy",
        "Battery discharge energy",
    ),
    (
        APP_SECTION_BATTERY_STAT,
        APP_DEVICE_STAT_ONGRID_TO_BATTERY,
        "grid_to_battery_energy",
        "Grid-to-battery energy",
    ),
    (
        APP_SECTION_BATTERY_STAT,
        APP_DEVICE_STAT_BATTERY_TO_AC,
        "battery_to_ac_energy",
        "Battery-to-AC energy",
    ),
    (
        APP_SECTION_BATTERY_STAT,
        APP_DEVICE_STAT_BATTERY_TO_GRID,
        "battery_to_grid_energy",
        "Battery-to-grid energy",
    ),
    (
        APP_SECTION_CT_STAT,
        APP_STAT_TOTAL_CT_INPUT_ENERGY,
        "ct_input_energy",
        "CT grid import energy",
    ),
    (
        APP_SECTION_CT_STAT,
        APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        "ct_output_energy",
        "CT grid export energy",
    ),
    (
        APP_SECTION_EPS_STAT,
        APP_STAT_TOTAL_IN_EPS_ENERGY,
        "eps_input_energy",
        "EPS input energy",
    ),
    (
        APP_SECTION_EPS_STAT,
        APP_STAT_TOTAL_OUT_EPS_ENERGY,
        "eps_output_energy",
        "EPS output energy",
    ),
    (
        APP_SECTION_HOME_TRENDS,
        APP_STAT_TOTAL_HOME_ENERGY,
        "home_energy",
        "Home energy",
    ),
)

# Select-option mappings from the documented app state machines. Option strings
# are translation keys; integer values are sent back to Jackery unchanged.
WORK_MODE_AI_SMART: Final = 8
WORK_MODE_SELF_USE: Final = 2
WORK_MODE_CUSTOM: Final = 4
WORK_MODE_TARIFF: Final = 7
WORK_MODE_OFF: Final = 0

WORK_MODE_TO_OPTION: Final = {
    WORK_MODE_AI_SMART: "ai_smart",
    WORK_MODE_SELF_USE: "self_use",
    WORK_MODE_CUSTOM: "custom",
    WORK_MODE_TARIFF: "tariff",
    WORK_MODE_OFF: "off",
}
WORK_MODE_READ_ALIASES: Final = {5: "tariff"}
TEMP_UNIT_TO_OPTION: Final = {0: "celsius", 1: "fahrenheit"}
AUTO_OFF_HOURS: Final = (2, 8, 12, 24)
STORM_MINUTES_DEFAULT: Final = tuple(
    [hour * 60 for hour in range(1, 25)] + [2880, 4320]
)
# Storm-warning lead-times below this value are treated as firmware sentinels,
# not real user settings. The Jackery app dropdown starts at 60 minutes
# (STORM_MINUTES_DEFAULT minimum), so values like ``wpc=1`` / ``minsInterval=1``
# coming from an uninitialized weather plan must be dropped — otherwise the HA
# select adds an extra ``min_1`` option that has no translation entry.
STORM_MINUTES_MIN_VALID: Final = 60
PRICE_MODE_TO_OPTION: Final = {1: "dynamic", 2: "single"}

# Diagnostics redaction keys. Keep this set broad because app/MQTT payloads can
# include personal account data, device IDs, locations and tariff credentials.
REDACTED_VALUE: Final = "**REDACTED**"

# Optional diagnostic payload debug log. It is redacted and size-limited, but it
# still contains detailed raw cloud/MQTT value shapes for troubleshooting parser
# and mapping bugs.
PAYLOAD_DEBUG_LOG_FILENAME: Final = "jackery_solarvault_payload_debug.jsonl"
PAYLOAD_DEBUG_LOGGER_NAME: Final = f"custom_components.{DOMAIN}.payload_debug"
PAYLOAD_DEBUG_LOG_MAX_BYTES: Final = 2_000_000
PAYLOAD_DEBUG_LOG_BACKUP_SUFFIX: Final = ".1"
MQTT_SENSOR_PUBLISHER_RUNTIME_KEY: Final = "mqtt_sensor_publisher"
MQTT_TELEMETRY_SCHEMA: Final = f"{DOMAIN}.telemetry.v1"
# Per-channel throttle window for payload-debug records. Stops the JSONL log
# from growing at the MQTT push-rate when a user enabled the dedicated DEBUG
# logger and forgot to disable it. Genuine first-of-its-kind records are still
# emitted immediately because the dedup check runs *before* the throttle.
PAYLOAD_DEBUG_THROTTLE_SEC: Final = 60
# Per-device BLE AES key from ``/v1/device/system/list``; used by BLE/MQTT
# Layer-C payload encryption and always redacted from diagnostics.
FIELD_BLUETOOTH_KEY: Final = "bluetoothKey"
# Device/system IDs and serials are source provenance, not credentials.
# Mask secrets at the output boundary without destroying transport identities.
# The protocol fields p/s (energy/OTA) and gridStandard are technical
# values, not generic credentials. Preserve them in diagnostics.
REDACT_KEYS: Final = frozenset({
    FIELD_PASSWORD,
    "confirmPassword",
    "verificationCode",
    MQTT_CREDENTIAL_USERNAME,
    "ssid",
    "bssid",
    CONF_MQTT_MAC_ID,
    CONF_REGION_CODE,
    ENTRY_BOOTSTRAP_MQTT_SESSION,
    MQTT_SESSION_USER_ID,
    MQTT_SESSION_SEED_B64,
    MQTT_SESSION_MAC_ID,
    MQTT_SESSION_MAC_ID_SOURCE,
    FIELD_MAC_ID,
    FIELD_TOKEN,
    FIELD_MQTT_PASSWORD,
    FIELD_DEVICE_NAME,
    FIELD_SYSTEM_NAME,
    "mqttPassword",
    "grdAccSn",
    "ACCOUNTID",
    FIELD_WNAME,
    FIELD_MAC,
    FIELD_WIP,
    FIELD_BLUETOOTH_KEY,
    "local_key",
    "localKey",
    FIELD_DEVICE_SECRET,
    FIELD_RANDOM_SALT,
    "phone",
    "mobPhone",
    "email",
    "mail",
    FIELD_ACCOUNT,
    "accountName",
    "accountEmail",
    "bindEmail",
    "bindEmailAddress",
    "bindPhone",
    "avatar",
    "appUserName",
    "nickname",
    FIELD_USER_ID,
    MQTT_CREDENTIAL_CLIENT_ID,
    MQTT_CREDENTIAL_PASSWORD,
    MQTT_CREDENTIAL_USER_ID,
    MQTT_CREDENTIAL_USERNAME,
    "clientId",
    "platformToken",
    "platformApiParam",
    "contractAuth",
    "powerPriceResource",
    "address",
    "addressDetail",
    FIELD_TIMEZONE,
    FIELD_COUNTRY,
    FIELD_COUNTRY_CODE,
    FIELD_LONGITUDE,
    FIELD_LATITUDE,
    FIELD_REGION,
    "base64_encoded",
    "mqttUser",
    "mqttUsername",
    "mqttClientId",
    "mqtt_user",
    "mqtt_username",
    "raw_bytes",
    "raw_hex",
    "trailer_hex",
    CONF_THIRD_PARTY_MQTT_IP,
    CONF_THIRD_PARTY_MQTT_USERNAME,
    CONF_THIRD_PARTY_MQTT_PASSWORD,
    CONF_THIRD_PARTY_MQTT_TOKEN,
    # Additional redaction keys (covered by test_logging_diagnostics.py).
    "access_token",
    "refresh_token",
    "token",
    "api_key",
    "apiToken",
    "secret",
    "aes_key",
    "rsa_key",
    "mqtt_mac_id",
    "latitude",
    "longitude",
    "gps",
    "lat",
    "lon",
    "account_id",
    "bind_user_id",
    "mqtt_password",
    "nested_token",
    # Legacy ``local_mqtt_*`` keys stay listed so diagnostics from entries that
    # have not been migrated yet are still redacted.
    "local_mqtt_host",
    "local_mqtt_username",
    "local_mqtt_password",
})

# MQTT client metadata and topic layout
MQTT_CLIENT_LIBRARY: Final = "aiomqtt"
MQTT_CLIENT_ID_SUFFIX: Final = "APP"
MQTT_USERNAME_SEPARATOR: Final = "@"
MQTT_MAC_ID_PREFIX: Final = "2"
MQTT_TOPIC_PREFIX: Final = "hb/app"
MQTT_TOPIC_DEVICE: Final = "device"
MQTT_TOPIC_ALERT: Final = "alert"
MQTT_TOPIC_CONFIG: Final = "config"
MQTT_TOPIC_NOTICE: Final = "notice"
MQTT_TOPIC_COMMAND: Final = "command"
# Documented app topic; integration does not publish here.
MQTT_TOPIC_ACTION: Final = "action"
MQTT_TOPIC_SUFFIXES: Final = (
    MQTT_TOPIC_DEVICE,
    MQTT_TOPIC_ALERT,
    MQTT_TOPIC_CONFIG,
    MQTT_TOPIC_NOTICE,
)
MQTT_CONNACK_REASONS: Final = {
    0: "Connection accepted",
    1: "unacceptable protocol version",
    2: "identifier rejected",
    3: "server unavailable",
    4: "bad user name or password",
    5: "not authorized",
    128: "unspecified error",
    129: "malformed packet",
    130: "protocol error",
    131: "implementation specific error",
    132: "unsupported protocol version",
    133: "client identifier not valid (banned)",
    134: "bad user name or password",
    135: "not authorized",
    136: "server unavailable",
}

# CONNACK codes treated as broker-side credential/ban rejections. Covers the
# MQTT v3 auth codes (4/5) and the MQTT v5 rejection class 128-135: the
# Jackery broker answers a banned/duplicate client id with 133 ("client
# identifier not valid") and pairs it with MqttCodeError code 128
# ("unspecified error"), so the whole v5 class must trigger the
# app-conflict pause instead of the transient reconnect backoff.
MQTT_AUTH_FAILURE_RCS: Final = frozenset({4, 5, *range(128, 136)})

# Subdevice type markers observed in docs/source-of-truth. devType=1 is a
# BatteryPackSub query target. All other concrete devType values are excluded
# from battery-pack auto-detection so future grouped payloads cannot be
# mistaken for add-on batteries.
SUBDEVICE_TYPE_COMBINE: Final = "2"
SUBDEVICE_TYPE_SMART_METER: Final = "3"
SUBDEVICE_TYPE_METER_HEAD: Final = "4"
SUBDEVICE_TYPE_METER: Final = "5"
SUBDEVICE_TYPE_SOCKET: Final = "6"
SUBDEVICE_TYPE_BREAKER: Final = "7"
SUBDEVICE_TYPE_SMOKE: Final = "8"
SUBDEVICE_TYPE_TEMP_HUMIDITY: Final = "9"
SUBDEVICE_TYPE_WATER_LEAK: Final = "10"
SMART_METER_SUBTYPE: Final = SUBDEVICE_TYPE_COMBINE
NON_BATTERY_SUBDEVICE_TYPES: Final = frozenset({
    SUBDEVICE_TYPE_COMBINE,
    SUBDEVICE_TYPE_SMART_METER,
    SUBDEVICE_TYPE_METER_HEAD,
    SUBDEVICE_TYPE_METER,
    SUBDEVICE_TYPE_SOCKET,
    SUBDEVICE_TYPE_BREAKER,
    SUBDEVICE_TYPE_SMOKE,
    SUBDEVICE_TYPE_TEMP_HUMIDITY,
    SUBDEVICE_TYPE_WATER_LEAK,
})

# Verified kWh totals integrated from completed HTTP ``dateType=day`` curves.
# The coordinator bounds this mapping to the current open week; period entities
# use it only when Jackery's matching month bucket is missing or an unconfirmed
# zero.  Shape: ``{YYYY-MM-DD: {section_prefix: {stat_key: kWh}}}``.
PAYLOAD_VERIFIED_DAY_STATISTICS: Final = "verified_day_statistics"

# Observed own-energy totals from valid five-minute day samples. Unlike the
# certified totals above, these may cover only part of a day; each metric keeps
# its sample coverage so native period sensors can expose measured partial sums.
PAYLOAD_OBSERVED_DAY_STATISTICS: Final = "observed_day_statistics"

# Own internal-battery energy estimated from bounded native power intervals.
PAYLOAD_MAIN_BATTERY_OBSERVED_ENERGY: Final = "main_battery_observed_energy"

# Payload sections that must survive a slow HTTP refresh when they were last
# updated via MQTT. These are integration payload keys, not MQTT message types.
PRESERVED_FAST_PAYLOAD_KEYS: Final = (
    PAYLOAD_BLE_OTA_EVENTS,
    PAYLOAD_BLE_OTA_VERSIONS,
    PAYLOAD_CT_METER,
    PAYLOAD_PORTABLE_CT_STATISTICS,
    PAYLOAD_METER_HEADS,
    PAYLOAD_SMART_PLUGS,
    PAYLOAD_CIRCUIT_PROPERTY,
    PAYLOAD_SUBDEVICES,
    PAYLOAD_WEATHER_PLAN,
    PAYLOAD_TASK_PLAN,
    PAYLOAD_NOTICE,
    PAYLOAD_MQTT_LAST,
    PAYLOAD_THIRD_PARTY_MQTT_CONFIG,
    PAYLOAD_ALARM,
    PAYLOAD_WIFI_CONFIG,
    PAYLOAD_WIFI_LIST,
    PAYLOAD_MQTT_CONNECT_INFO,
    PAYLOAD_ELECTRICITY_STRATEGY,
    PAYLOAD_BATTERY_BOUNDARY,
    PAYLOAD_VERIFIED_DAY_STATISTICS,
    PAYLOAD_OBSERVED_DAY_STATISTICS,
    PAYLOAD_MAIN_BATTERY_OBSERVED_ENERGY,
    # Shadow-config buckets: filled only by the background getSmartMode /
    # getSmartSchedulePrediction fallback (TOU via MQTT), never by the fast HTTP
    # poll's fresh entry dict. Without preservation a transient/failed/skipped
    # shadow fetch drops them and the diagnostic sensors flip to "unknown"
    # (the carry-forward alone cannot help — self.data is already rebuilt).
    PAYLOAD_SMART_MODE,
    PAYLOAD_SMART_SCHEDULE,
    PAYLOAD_TOU_SCHEDULE,
    PAYLOAD_AIEMS_ENERGY_PREDICTION,
    PAYLOAD_AIEMS_MODE_STATUS,
)


# Service names and payload fields from services.yaml.
SERVICE_RENAME_SYSTEM: Final = "rename_system"
SERVICE_REFRESH_WEATHER_PLAN: Final = "refresh_weather_plan"
SERVICE_REFRESH_SUBDEVICES: Final = "refresh_subdevices"
SERVICE_DELETE_STORM_ALERT: Final = "delete_storm_alert"
SERVICE_SET_STORM_ALERT_LOCATION: Final = "set_storm_alert_location"
SERVICE_SET_THIRD_PARTY_MQTT_CONFIG: Final = "set_third_party_mqtt_config"
SERVICE_QUERY_THIRD_PARTY_MQTT_CONFIG: Final = "query_third_party_mqtt_config"
SERVICE_SEND_BLE_COMMAND: Final = "send_ble_command"
SERVICE_CHECK_BLE_OTA_VERSIONS: Final = "check_ble_ota_versions"
SERVICE_START_BLE_OTA_UPDATE: Final = "start_ble_ota_update"
# schedule write — body shape is the Frida-PCAP-captured
# DownloadDeviceSchedule frame (see docs/MQTT_PROTOCOL.md
# §"DownloadDeviceSchedule"). Body is passed verbatim so users can match
# observed wire layouts without the integration locking in one
# interpretation of actionType/taskType/mode.
SERVICE_SEND_DEVICE_SCHEDULE: Final = "send_device_schedule"
SERVICE_QUERY_TOU_PLAN: Final = "query_tou_plan"
SERVICE_SAVE_TOU_PLAN: Final = "save_tou_plan"
SERVICE_INSERT_ELECTRICITY_STRATEGY: Final = "insert_electricity_strategy"
SERVICE_UPDATE_ELECTRICITY_STRATEGY: Final = "update_electricity_strategy"
SERVICE_DELETE_ELECTRICITY_STRATEGY: Final = "delete_electricity_strategy"
SERVICE_QUERY_ELECTRICITY_STRATEGY: Final = "query_electricity_strategy"
SERVICE_QUERY_CURRENT_ELECTRICITY_STRATEGY: Final = "query_current_electricity_strategy"
SERVICE_LIST_CURRENCIES: Final = "list_currencies"
SERVICE_GET_DEVICE_CURRENCY: Final = "get_device_currency"
SERVICE_BIND_CURRENCY: Final = "bind_currency"
SERVICE_LIST_ACCESSORIES: Final = "list_accessories"
SERVICE_CHECK_ACCESSORIES_EXIST: Final = "check_accessories_exist"
SERVICE_CHECK_JACKERY_ACCESSORIES_EXIST: Final = "check_jackery_accessories_exist"
SERVICE_SET_ACCESSORY_NAME: Final = "set_accessory_name"
SERVICE_GET_DYNAMIC_PRICE_LOGIN_URL: Final = "get_dynamic_price_login_url"
SERVICE_LIST_DYNAMIC_PRICE_CONTRACTS: Final = "list_dynamic_price_contracts"
SERVICE_SAVE_DYNAMIC_PRICE_CONTRACT_AUTH: Final = "save_dynamic_price_contract_auth"
SERVICE_CANCEL_DYNAMIC_PRICE_CONTRACT_AUTH: Final = "cancel_dynamic_price_contract_auth"
SERVICE_SAVE_DYNAMIC_PRICE_LOCATION_ID: Final = "save_dynamic_price_location_id"
SERVICE_QUERY_SOCKET_STAT: Final = "query_socket_stat"
SERVICE_LIST_COUNTRY_ZONES: Final = "list_country_zones"
SERVICE_LIST_GRID_STANDARDS: Final = "list_grid_standards"
SERVICE_CHECK_SYSTEM_BOUND: Final = "check_system_bound"
SERVICE_SAVE_DEVICE_MAX_POWER: Final = "save_device_max_power"
# Device-operation services on an already-configured device (runtime ops).
SERVICE_SET_DEVICE_NICKNAME: Final = "set_device_nickname"
SERVICE_SET_ACCOUNT_NICKNAME: Final = "set_account_nickname"
SERVICE_BIND_DEVICE: Final = "bind_device"
SERVICE_UNBIND_DEVICE: Final = "unbind_device"
SERVICE_BIND_SMART_PART: Final = "bind_smart_part"
SERVICE_UNBIND_SMART_PART: Final = "unbind_smart_part"
# 2.4.0 endpoint additions (see the matching *_PATH constants above).
SERVICE_UNBIND_ACCESSORIES: Final = "unbind_accessories"
SERVICE_SET_AC_NICKNAME: Final = "set_ac_nickname"
SERVICE_REPORT_DEVICE_TIMEZONE: Final = "report_device_timezone"
# Account-level sharing services. They resolve the coordinator through a
# required device_id (device selector) so multi-account setups dispatch to the
# correct account even though the cloud call itself is account-scoped.
SERVICE_LIST_SHARED_DEVICES: Final = "list_shared_devices"
SERVICE_LIST_SHARED_MANAGERS: Final = "list_shared_managers"
SERVICE_REMOVE_SHARED_ACCESS: Final = "remove_shared_access"
SERVICE_REMOVE_ALL_SHARED_ACCESS: Final = "remove_all_shared_access"
SERVICE_GET_SHARE_QR_CODE: Final = "get_share_qr_code"
SERVICE_ACCEPT_SHARED_DEVICE: Final = "accept_shared_device"
SERVICE_GET_SMART_SCHEDULE_PREDICTION: Final = "get_smart_schedule_prediction"
SERVICE_UNBIND_SHELLY_DEVICE: Final = "unbind_shelly_device"
SERVICE_UNBIND_SHELLY_ACCOUNT: Final = "unbind_shelly_account"
SERVICE_LIST_SHELLY_BINDING_FAILURES: Final = "list_shelly_binding_failures"
SERVICE_GET_SHELLY_AUTH_URL: Final = "get_shelly_auth_url"
SERVICE_LIST_SHELLY_DEVICES: Final = "list_shelly_devices"
SERVICE_GET_ALARM_DETAIL: Final = "get_alarm_detail"
SERVICE_GET_BATTERY_PASSPORT: Final = "get_battery_passport"
SERVICE_GET_FAULT_LOG: Final = "get_fault_log"
SERVICE_LIST_NOTIFICATIONS: Final = "list_notifications"
SERVICE_GET_UNREAD_COUNT: Final = "get_unread_count"
SERVICE_GET_PUSH_CONFIG: Final = "get_push_config"
SERVICE_SET_PUSH_CONFIG: Final = "set_push_config"
SERVICE_SYNC_ALERTS: Final = "sync_alerts"
SERVICE_SYNC_OFFLINE_STATISTICS: Final = "sync_offline_statistics"
SERVICE_QUERY_CHARGE_REPORT: Final = "query_charge_report"
SERVICE_QUERY_CUTOFF_STAT: Final = "query_cutoff_stat"
SERVICE_QUERY_SOC_STAT: Final = "query_soc_stat"
SERVICE_QUERY_CARBON_STAT: Final = "query_carbon_stat"
SERVICE_QUERY_PROFIT_STAT: Final = "query_profit_stat"
SERVICE_QUERY_BOX_STAT: Final = "query_box_stat"
SERVICE_CHECK_APP_VERSION: Final = "check_app_version"
SERVICE_LIST_BANNERS: Final = "list_banners"
SERVICE_SUBMIT_FEEDBACK: Final = "submit_feedback"
SERVICE_LIST_FAQS: Final = "list_faqs"
SERVICE_LIST_FAQ_ANSWERS: Final = "list_faq_answers"
SERVICE_CHECK_PRIVACY_UPDATE: Final = "check_privacy_update"
SERVICE_AGREE_PRIVACY_CONSENT: Final = "agree_privacy_consent"
SERVICE_GET_PRODUCT_INSTRUCTION: Final = "get_product_instruction"
SERVICE_GET_USER_INFO: Final = "get_user_info"
# Response envelope keys for the get_share_qr_code service action. Centralized
# here so the literal "user_id" stays out of services.py (the MQTT-credential
# key-centralization guard forbids that literal elsewhere).
SERVICE_RESPONSE_QR_CODE_ID: Final = "qr_code_id"
SERVICE_RESPONSE_USER_ID: Final = "user_id"
SERVICE_FIELD_ACTION_ID: Final = "action_id"
SERVICE_FIELD_SYSTEM_ID: Final = "system_id"
SERVICE_FIELD_NEW_NAME: Final = "new_name"
SERVICE_FIELD_DEVICE_ID: Final = "device_id"
SERVICE_FIELD_TARGET_DEV_ID: Final = "target_dev_id"
SERVICE_FIELD_BIND_KEY: Final = "bind_key"
SERVICE_FIELD_GUID: Final = "guid"
SERVICE_FIELD_TIMEZONE_OFFSET: Final = "timezone_offset"
SERVICE_FIELD_ALERT_ID: Final = "alert_id"
SERVICE_FIELD_LATITUDE: Final = "latitude"
SERVICE_FIELD_LONGITUDE: Final = "longitude"
SERVICE_FIELD_NICKNAME: Final = "nickname"
# Account display nickname — distinct constant from SERVICE_FIELD_NICKNAME (which is
# the device-nickname field) to avoid cross-wiring the two rename paths.
SERVICE_FIELD_ACCOUNT_NICKNAME: Final = "nickname"
SERVICE_FIELD_ACCESSORY_ID: Final = "accessory_id"
SERVICE_FIELD_ACCESSORY_SN: Final = "accessory_sn"
SERVICE_FIELD_BIND_IDS: Final = "bind_ids"
SERVICE_FIELD_AC_PORT: Final = "ac_port"
SERVICE_FIELD_ZONE_ID: Final = "zone_id"
SERVICE_FIELD_DEVICES: Final = "devices"
SERVICE_FIELD_DEVICE_SN_INFOS: Final = "device_sn_infos"
SERVICE_FIELD_PARENT_DEVICE_ID: Final = "parent_device_id"
SERVICE_FIELD_BIND_USER_ID: Final = "bind_user_id"
SERVICE_FIELD_BINDING_ID: Final = "binding_id"
SERVICE_FIELD_LEVEL: Final = "level"
SERVICE_FIELD_QR_CODE_ID: Final = "qr_code_id"
SERVICE_FIELD_SHELLY_DEVICE_ID: Final = "shelly_device_id"
SERVICE_FIELD_STATE: Final = "state"
SERVICE_FIELD_CMD: Final = "cmd"
SERVICE_FIELD_FLAGS: Final = "flags"
SERVICE_FIELD_BODY: Final = "body"
SERVICE_FIELD_CURRENCY: Final = "currency"
SERVICE_FIELD_PLATFORM_COMPANY_ID: Final = "platform_company_id"
SERVICE_FIELD_CUSTOMER_NUMBER: Final = "customer_number"
SERVICE_FIELD_CONTRACT_ID: Final = "contract_id"
SERVICE_FIELD_CUSTOM_ID: Final = "custom_id"
SERVICE_FIELD_CONNECT_TOKEN: Final = "connect_token"
SERVICE_FIELD_DATE_TYPE: Final = "date_type"
SERVICE_FIELD_BEGIN_DATE: Final = "begin_date"
SERVICE_FIELD_END_DATE: Final = "end_date"
SERVICE_FIELD_DEVICE_SN: Final = "device_sn"
SERVICE_FIELD_COUNTRY: Final = "country"
SERVICE_FIELD_MAX_POWER: Final = "max_power"
SERVICE_FIELD_ALARM_KEY: Final = "alarm_key"
SERVICE_FIELD_CURRENT_TIME: Final = "current_time"
SERVICE_FIELD_PAGE_NO: Final = "page_no"
SERVICE_FIELD_PAGE_SIZE: Final = "page_size"
SERVICE_FIELD_SET: Final = "set"
SERVICE_FIELD_CONTENT: Final = "content"
SERVICE_FIELD_ID: Final = "id"
SERVICE_FIELD_PAGE_INDEX: Final = "page_index"
SERVICE_FIELD_KEY: Final = "key"
SERVICE_FIELD_PROPERTIES: Final = "properties"
SERVICE_FIELD_CONTACT_INFO: Final = "contact_info"
SERVICE_FIELD_PENDING_AGREE_VERSION_IDS: Final = "pending_agree_version_ids"
SERVICE_FIELD_TYPE: Final = "type"
SERVICE_FIELD_VERSION_NAME: Final = "version_name"
SERVICE_FIELD_WAIT_FOR_ACK: Final = "wait_for_ack"
SERVICE_FIELD_ACK_TIMEOUT: Final = "ack_timeout"
SERVICE_FIELD_ENABLE: Final = "enable"
SERVICE_FIELD_IP: Final = "ip"
SERVICE_FIELD_PORT: Final = "port"
SERVICE_FIELD_USERNAME: Final = "username"
SERVICE_FIELD_PASSWORD: Final = "password"
SERVICE_FIELD_TOKEN: Final = "token"
SERVICE_NUMERIC_ID_PATTERN: Final = r"^\s*[0-9]+\s*$"
SERVICE_NON_EMPTY_TEXT_PATTERN: Final = r".*\S.*"

# Entity-registry cleanup suffixes for removed or option-controlled entities.
SMART_METER_DERIVED_SENSOR_SUFFIXES: Final = {
    "_smart_meter_net_import_power",
    "_smart_meter_net_export_power",
    "_smart_meter_gross_phase_import_power",
    "_smart_meter_gross_phase_export_power",
    "_smart_meter_gross_phase_flow_power",
    "_home_consumption_power",
}
CALCULATED_POWER_SENSOR_SUFFIXES: Final = {
    "_battery_net_power",
    "_battery_stack_net_power",
    "_grid_net_power",
}
SAVINGS_DETAIL_SENSOR_SUFFIXES: Final = {
    "_savings_calculated_total",
    "_savings_energy",
    "_savings_price",
    "_savings_battery_loss_year_energy",
    "_savings_conversion_loss_year_energy",
    "_savings_pv_residual_year_energy",
    "_conversion_loss_power",
}
DUPLICATE_BINARY_SENSOR_SUFFIXES: Final = {"_eps_enabled"}
CT_PERIOD_SENSOR_SUFFIXES: Final = {
    "_smart_meter_import_day_energy",
    "_smart_meter_import_week_energy",
    "_smart_meter_import_month_energy",
    "_smart_meter_import_year_energy",
    "_smart_meter_export_day_energy",
    "_smart_meter_export_week_energy",
    "_smart_meter_export_month_energy",
    "_smart_meter_export_year_energy",
}
# Documentation-only sensor suffix sets. These constants are intentionally
# kept (and exercised by source-only contract tests in tests/test_stat_metadata.py)
# so the historical sensor migrations remain discoverable when reviewing diffs.
# The sets are not used at runtime — they are deliberately dead code that
# documents which sensor surfaces have been removed in past releases.
LEGACY_PV_TODAY_SENSOR_SUFFIX: Final = "_pv_today_energy"
SYSTEM_PV_TODAY_SENSOR_SUFFIX: Final = "_system_pv_today_energy"
STALE_PERIOD_SENSOR_SUFFIXES: Final = frozenset({
    "_grid_import_day_energy",
    "_grid_import_week_energy",
    "_grid_import_month_energy",
    "_grid_import_year_energy",
    "_grid_export_day_energy",
    "_grid_export_week_energy",
    "_grid_export_month_energy",
    "_grid_export_year_energy",
})
STALE_ENERGY_HELPER_PREFIX: Final = "sensor.energy_"
STALE_NET_POWER_SUFFIX: Final = "_net_power"
STALE_HELPER_VENDOR_TOKENS: Final = ("solarvault", "jackery")
FORMER_DISABLED_APP_SENSOR_SUFFIXES: Final = frozenset({
    "_eps_in_power",
    "_eps_out_power",
    "_stack_in_power",
    "_stack_out_power",
    "_mac_address",
    "_eth_port",
    "_ability_bits",
    "_max_iot_num",
    "_eps_switch_state",
    "_reboot_flag",
    "_system_state",
    "_ongrid_state",
    "_ct_state",
    "_grid_state",
    "_max_system_output_power",
    "_max_system_input_power",
    "_standby_power",
    "_energy_plan_power",
    "_charge_plan_power",
    "_function_enable_flags",
})
NON_APP_DIAGNOSTIC_SENSOR_SUFFIXES: Final = frozenset({
    "_last_online",
    "_last_offline",
    "_last_update",
    "_activation_date",
    "_grid_standard",
    "_country_code",
    "_timezone",
    "_latitude",
    "_longitude",
    "_raw_properties",
    "_weather_plan",
    "_task_plan",
})
REMOVED_SENSOR_SUFFIXES: Final = {
    "_alert_count",
    "_smart_meter_grid_import_energy",
    "_smart_meter_grid_export_energy",
    "_grid_side_in_power",
    "_grid_side_out_power",
    "_max_grid_power",
    "_today_battery_charge",
    "_today_battery_discharge",
    "_today_generation",
    "_savings_pv_year_energy",
    "_savings_device_grid_input_year_energy",
    "_savings_device_grid_output_year_energy",
    "_savings_device_grid_net_output_year_energy",
    "_savings_basis_ac_year_energy",
    "_savings_home_consumption_year_energy",
    "_savings_ct_public_export_year_energy",
    "_savings_battery_charge_year_energy",
    "_savings_battery_discharge_year_energy",
    "_savings_pv_not_savings_year_energy",
    "_savings_pv_surplus_loss_year_energy",
    "_smart_meter_import_today_energy",
    "_smart_meter_export_today_energy",
}

PLATFORMS: Final = [
    "sensor",
    "binary_sensor",
    "switch",
    "text",
    "number",
    "select",
    "button",
    "update",
]

# --- MQTT message types and command IDs -------------------------------------
# The app protocol transports most writes as MQTT messageType/cmd/actionId triples.
# Keep these names aligned with docs/source-of-truth instead of repeating raw strings.
MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE: Final = "DevicePropertyChange"
MQTT_MESSAGE_DEVICE_REBOOT: Final = "DeviceReboot"
MQTT_MESSAGE_DEVICE_POWER_OFF: Final = "DevicePowerOff"
MQTT_MESSAGE_CONTROL_COMBINE: Final = "ControlCombine"
MQTT_MESSAGE_QUERY_COMBINE_DATA: Final = "QueryCombineData"
MQTT_MESSAGE_QUERY_DEVICE_PROPERTY: Final = "QueryDeviceProperty"
MQTT_MESSAGE_UPLOAD_COMBINE_DATA: Final = "UploadCombineData"
MQTT_MESSAGE_UPLOAD_INCREMENTAL_COMBINE_DATA: Final = "UploadIncrementalCombineData"
MQTT_MESSAGE_UPLOAD_SUBDEVICE_INCREMENTAL_PROPERTY: Final = (
    "UploadSubDeviceIncrementalProperty"
)
MQTT_MESSAGE_UPLOAD_WEATHER_PLAN: Final = "UploadWeatherPlan"
MQTT_MESSAGE_EXECUTE_WEATHER_PLAN: Final = "ExecuteWeatherPlan"
MQTT_MESSAGE_BIND_SMART_ACCESSORY: Final = "BindSmartAccessory"
MQTT_MESSAGE_REMOVE_SMART_ACCESSORY: Final = "RemoveSmartAccessory"
MQTT_MESSAGE_QUERY_WEATHER_PLAN: Final = "QueryWeatherPlan"
MQTT_MESSAGE_SEND_WEATHER_ALERT: Final = "SendWeatherAlert"
MQTT_MESSAGE_CANCEL_WEATHER_ALERT: Final = "CancelWeatherAlert"
MQTT_MESSAGE_UPLOAD_DEVICE_ALERT: Final = "UploadDeviceAlert"
MQTT_MESSAGE_DOWNLOAD_DEVICE_SCHEDULE: Final = "DownloadDeviceSchedule"
MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY: Final = "QuerySubDeviceGroupProperty"
MQTT_MESSAGE_CONTROL_SUB_DEVICE: Final = "ControlSubDevice"
# Third-party MQTT bridge config — actionId 3046/3047 per
# HomeCmdAction.smali. the integration only exposes these via an explicit, opt-in
# experimental service so users can verify whether the device firmware itself
# honours the frame when the cloud broker relays it.
MQTT_MESSAGE_THIRD_PARTY_MQTT_CONFIG: Final = "ThirdPartMQTTConfig"
MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG: Final = "QueryThirdPartMQTTConfig"
MQTT_MESSAGE_QUERY_WIFI_CONFIG: Final = "QueryWifiConfig"
MQTT_MESSAGE_QUERY_ELECTRICITY_STRATEGY: Final = "QueryElectricityStrategy"
MQTT_MESSAGE_INSERT_ELECTRICITY_STRATEGY: Final = "InsertElectricityStrategy"
MQTT_MESSAGE_UPDATE_ELECTRICITY_STRATEGY: Final = "UpdateElectricityStrategy"
MQTT_MESSAGE_DELETE_ELECTRICITY_STRATEGY: Final = "DeleteElectricityStrategy"
MQTT_MESSAGE_QUERY_CURRENT_ELECTRICITY_STRATEGY: Final = (
    "QueryCurrentElectricityStrategy"
)
MQTT_MESSAGE_SET_BATTERY_BOUNDARY: Final = "SetBatteryBoundry"
MQTT_MESSAGE_TOU_SCHEDULE: Final = "TOUSchedule"
MQTT_MESSAGE_QUERY_TOU_SCHEDULE: Final = "QueryTOUSchedule"
MQTT_MESSAGE_QUERY_CIRCUIT_PROPERTY: Final = "QueryCircuitProperty"

MQTT_CMD_NONE: Final = 0
MQTT_CMD_READ_WIFI_LIST: Final = 1
MQTT_CMD_WRITE_WIFI_INFO: Final = 2
MQTT_CMD_SEND_TIME_ZONE: Final = 3
MQTT_CMD_QUERY_WEATHER_PLAN: Final = 23
MQTT_CMD_GET_TIME_ZONE: Final = 22
MQTT_CMD_SYNC_MQTT_CONNECT_INFO: Final = 99
MQTT_CMD_GET_DEVICE_OTA_VERSION: Final = 100
MQTT_CMD_QUERY_DEVICE_PROPERTY: Final = 106
MQTT_CMD_DEVICE_PROPERTY_CHANGE: Final = 107
MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY: Final = 110
MQTT_CMD_CONTROL_SUB_DEVICE: Final = 111
MQTT_CMD_QUERY_COMBINE_DATA: Final = 120
MQTT_CMD_CONTROL_COMBINE: Final = 121
MQTT_CMD_UPLOAD_DEVICE_ALERT: Final = 122
# DownloadDeviceSchedule cmd value (HomeCmdAction.smali bleMsgType).
# Frida-PCAP capture in docs/Markdown/MQTT_PROTOCOL.md confirms cmd=112 in the
# schedule body alongside actionType/taskType/mode/pw/sysSwitch/end/loops/start/tid.
MQTT_CMD_DOWNLOAD_DEVICE_SCHEDULE: Final = 112
# Third-party MQTT bridge cmd values (HomeCmdAction.smali bleMsgType).
MQTT_CMD_THIRD_PARTY_MQTT_CONFIG: Final = 113
MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG: Final = 114
MQTT_CMD_QUERY_WIFI_CONFIG: Final = 124
MQTT_CMD_SYNC_GRID_STANDARD: Final = 105
MQTT_CMD_NOTIFY_DEVICE_CAN_OTA: Final = 101
MQTT_CMD_NOTIFY_DEVICE_OTA_TOTAL_PAGE: Final = 102
MQTT_CMD_DEVICE_GET_OTA_PAGE_DATA: Final = 103
MQTT_CMD_BIND_SMART_PART: Final = 108
MQTT_CMD_UNBIND_SMART_PART: Final = 109

BOX_BLE_VALIDATED_WRITE_PAIRS: Final[frozenset[tuple[int, int]]] = frozenset({
    (2, 4),
    (3, 5),
    (4, 6),
    (5, 7),
    (6, 8),
    (8, 11),
    (10, 13),
    (11, 14),
    (16, 19),
    (17, 20),
    (23, 99),
})
BOX_BLE_WRITE_PAIRS: Final[frozenset[tuple[int, int]]] = (
    BOX_BLE_VALIDATED_WRITE_PAIRS | {(1, 3), (9, 12), (13, 16), (14, 17), (15, 18)}
)

# --- action IDs (Jackery cloud command/upload protocol) ----------------
# These IDs are sent in BLE/MQTT command payloads' `actionId` field. Keep them
# aligned with the MQTT command tables in docs/source-of-truth.

# --- MQTT action IDs (Jackery cloud command/upload protocol) ----------------
# These IDs are sent in MQTT command payloads' `actionId` field. Keep them
# aligned with the MQTT command tables.
# Individual action IDs used in outbound commands:
# 3028 DevicePropertyChange carries BOTH SOC limits (chg + dischg) in one
# frame. The integration must not send a separate frame for the charge limit
# alone — verified against the official app via Frida capture (2026-05-14).
# Verified against the Jackery app smali ``HomeCmdAction.smali``: a single
# actionId ``SET_CHARGE_DISCHARGE_LINE = 3028`` carries both SOC limits and
# the optional ``socForceChg`` checkbox in one DevicePropertyChange frame.
# An earlier doc capture
# (docs/MQTT_PROTOCOL.md PCAPNG) split this into 3022/3028, but 3022 is
# actually ``CONTROL_AC_OFF_GRID_SWITCH`` (EPS) — sending a charge limit
# under 3022 would hit the EPS action instead.
ACTION_ID_SOC_LIMITS: Final = 3028  # cmd=107 DevicePropertyChange (chg + dischg)

ACTION_ID_MAX_FEED_GRID: Final = 3029  # cmd=121 ControlCombine (800W rule)
# 3038 is DevicePropertyChange (cmd=107), NOT ControlCombine
# Frida capture 2026-05-14. Earlier code routed it as ControlCombine which
# the device silently dropped.
ACTION_ID_MAX_OUT_PW: Final = 3038  # cmd=107 DevicePropertyChange
ACTION_ID_AUTO_STANDBY: Final = 3021  # cmd=121 ControlCombine
ACTION_ID_WORK_MODEL: Final = 3027  # cmd=121 ControlCombine
ACTION_ID_OFF_GRID_DOWN: Final = 3039  # cmd=121 ControlCombine
ACTION_ID_OFF_GRID_TIME: Final = 3040  # cmd=121 ControlCombine
ACTION_ID_TEMP_UNIT: Final = 3041  # cmd=121 ControlCombine
ACTION_ID_DEFAULT_PW: Final = 3043  # cmd=121 ControlCombine
ACTION_ID_FOLLOW_METER_PW: Final = 3044  # cmd=121 ControlCombine
ACTION_ID_QUERY_DEVICE_PROPERTY: Final = 3011  # cmd=106 QueryDeviceProperty
ACTION_ID_QUERY_COMBINE_DATA: Final = 3019  # cmd=120 QueryCombineData
ACTION_ID_QUERY_WEATHER_PLAN: Final = 3020  # cmd=23 QueryWeatherPlan
# 3022 = EPS-Switch (swEps 0/1), 3023 = Standby mode (autoStandby 1/2).
# Earlier const swapped these IDs and aliased STANDBY to EPS — verified via
# Frida capture 2026-05-14 against the official app.
# Verified against the Jackery app smali ``HomeCmdAction.smali``:
# actionId 3022 = ``CONTROL_AC_OFF_GRID_SWITCH`` (body field ``swEps`` —
# the EPS output toggle), actionId 3023 = ``CONTROL_STANDBY``
# (body field ``standby``). Earlier doc captures
# (docs/MQTT_PROTOCOL.md PCAPNG) had these two swapped; the smali is
# authoritative.
ACTION_ID_EPS_ENABLED: Final = 3022  # cmd=107 DevicePropertyChange (EPS toggle)
ACTION_ID_STANDBY: Final = 3023  # cmd=107 DevicePropertyChange (standby mode 1/2)
ACTION_ID_CT_PHASE: Final = 3026  # cmd=111 ControlSubDevice (CT phase 1..3, 4=combined)
ACTION_ID_REBOOT_DEVICE: Final = 3030  # cmd=107 DevicePropertyChange
ACTION_ID_STORM_MINUTES: Final = 3034  # cmd=*** SendWeatherAlert
ACTION_ID_DELETE_STORM_ALERT: Final = 3035  # cmd=*** CancelWeatherAlert
ACTION_ID_STORM_WARNING: Final = 3036  # cmd=121 ControlCombine
ACTION_ID_FAULT_ALARM_REPORT: Final = 3042  # cmd=122 UploadDeviceAlert
# Verified against the Jackery app smali ``HomeCmdAction.smali``: each
# each ControlSubDevice intent has its own actionId — 3024 for the socket
# on/off toggle (``SUB_CONTROL_SOCKET_SWITCH``), 3025 for the priority
# toggle (``SUB_CONTROL_SOCKET_PRI_ENABLE``), 3026 for the CT phase setter
# (``SUB_SET_CT_SCHEDULE_PHASE``). They are not consolidated into a single
# actionId despite sharing cmd=111.
ACTION_ID_CONTROL_SOCKET_SWITCH: Final = 3024
# cmd=111 ControlSubDevice (Smart-Plug sysSwitch on/off)
ACTION_ID_CONTROL_SOCKET_PRIORITY: Final = 3025
# cmd=111 ControlSubDevice (socketPri toggle)
ACTION_ID_SUBDEVICE_3014: Final = 3014
# cmd=110 QuerySubDeviceGroupProperty, battery packs
ACTION_ID_SUBDEVICE_3031: Final = 3031
# cmd=110 QuerySubDeviceGroupProperty, CT/smart meter
ACTION_ID_SUBDEVICE_3032: Final = 3032
# cmd=110 QuerySubDeviceGroupProperty, smart plug / socket
ACTION_ID_SUBDEVICE_3033: Final = 3033
# cmd=110 QuerySubDeviceGroupProperty, meter head
ACTION_ID_SUBDEVICE_3037: Final = 3037
# cmd=110 QuerySubDeviceGroupProperty, combined subdevices
# Third-party MQTT bridge — actionId 3046/3047 per HomeCmdAction.smali. Verified
# 2026-05-14 as **server-side blocked for SolarVault** (the cloud REST relay
# returns "invalid request"), but the device firmware itself has not been
# tested over the direct MQTT-publish path; the integration exposes an
# experimental service so users can probe that path.
ACTION_ID_SET_THIRD_PARTY_MQTT_CONFIG: Final = 3046  # cmd=113 ThirdPartMQTTConfig
ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG: Final = 3047
# cmd=114 QueryThirdPartMQTTConfig
ACTION_ID_QUERY_WIFI_CONFIG: Final = 3045  # cmd=124 QueryWifiConfig
# Early app maintenance/read commands from HomeCmdAction.smali. These use the
# same DevicePropertyChange message type as live properties, so the coordinator
# routes their responses into dedicated buckets before the generic property merge.
ACTION_ID_READ_WIFI_LIST: Final = 3001  # cmd=1 DevicePropertyChange
# Dead by design: the vendor app owns Wi-Fi onboarding for the SolarVault.
# The read path (ACTION_ID_QUERY_WIFI_CONFIG/3045) is implemented; a
# Wi-Fi-write service is intentionally not — it is live-only and can brick
# device connectivity. See docs/BUG_LIST.md (F-dimension, RQ-1).
ACTION_ID_WRITE_WIFI_INFO: Final = 3002  # cmd=2 DevicePropertyChange
ACTION_ID_SEND_TIME_ZONE: Final = 3003  # cmd=3 DevicePropertyChange
ACTION_ID_NOTIFY_DEVICE_CAN_OTA: Final = 3007  # cmd=101 DevicePropertyChange
ACTION_ID_NOTIFY_DEVICE_OTA_TOTAL_PAGE: Final = 3008
# cmd=102 DevicePropertyChange
ACTION_ID_DEVICE_GET_OTA_PAGE_DATA: Final = 3009  # cmd=103 DevicePropertyChange
ACTION_ID_BIND_SMART_PART: Final = 3012  # cmd=108 BindSmartAccessory
ACTION_ID_UNBIND_SMART_PART: Final = 3013  # cmd=109 RemoveSmartAccessory
ACTION_ID_GET_TIME_ZONE: Final = 3004  # cmd=22 DevicePropertyChange
ACTION_ID_SYNC_MQTT_CONNECT_INFO: Final = 3005  # cmd=99 DevicePropertyChange
ACTION_ID_GET_DEVICE_OTA_VERSION: Final = 3006  # cmd=100 DevicePropertyChange
ACTION_ID_SYNC_GRID_STANDARD: Final = 3010  # cmd=105 DevicePropertyChange
ACTION_ID_TIMER_TASK_ADD: Final = 3015  # cmd=112 DownloadDeviceSchedule
ACTION_ID_TIMER_TASK_DELETE: Final = 3016  # cmd=112 DownloadDeviceSchedule
ACTION_ID_TIMER_TASK_UPDATE: Final = 3017  # cmd=112 DownloadDeviceSchedule
ACTION_ID_TIMER_TASK_READ: Final = 3018  # cmd=112 DownloadDeviceSchedule

# --- Portable / Explorer powerstation command IDs (msg_id 1-59) ---------------
ACTION_ID_BOX_READ_DEVICE_INFO: Final = 252
BLE_CMD_BOX_READ_DEVICE_INFO: Final = 9

# Sourced from ``com.hbxn.control.device.cmd.portable.b`` (51 portable commands
# per source-of-truth/Jackery_2.1.1_RE_Supplement.md §3.2). All transport as
# ``messageType=DevicePropertyChange`` with ``bleMsgType`` per row, unless noted.
# Decompiled calls ending in ``0, null, 6, null`` use Kotlin defaults: the
# synthetic constructor replaces those placeholders with ``bleMsgType=4`` and
# ``mqttMsgType=DevicePropertyChange``.
ACTION_ID_PORTABLE_OTA_PAGE_DATA: Final = 1  # ble=103 DevicePropertyChange
ACTION_ID_PORTABLE_OTA_VERSION: Final = 2  # ble=100 DevicePropertyChange
ACTION_ID_PORTABLE_NOTIFY_CAN_OTA: Final = 3  # ble=101 DevicePropertyChange
ACTION_ID_PORTABLE_NOTIFY_OTA_TOTAL_PAGE: Final = 4  # ble=102 DevicePropertyChange
ACTION_ID_PORTABLE_READ_WIFI_LIST: Final = 5  # ble=1 DevicePropertyChange
ACTION_ID_PORTABLE_READ_DEVICE_INFO: Final = 6  # ble=3 QueryDeviceProperty
ACTION_ID_PORTABLE_WRITE_WIFI_INFO: Final = 7  # ble=2 DevicePropertyChange
ACTION_ID_PORTABLE_GET_POWER_PACK_LIST: Final = 8  # ble=6 DevicePropertyChange
ACTION_ID_PORTABLE_GET_ELECTRICITY_DATA_COUNT: Final = 9  # ble=7 DevicePropertyChange
ACTION_ID_PORTABLE_OUTPUT_DC: Final = 10  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_OUTPUT_DC_USB: Final = 11  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_OUTPUT_DC_CAR: Final = 12  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_OUTPUT_AC: Final = 13  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_OUTPUT_AC240: Final = 14  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_LIGHT: Final = 17  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SCREEN: Final = 18  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_AUTO_SHUTDOWN_TIME: Final = 19  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_ENERGY_SAVING: Final = 20  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SETTING_CHARGE: Final = 21  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SETTING_BATTERY: Final = 22  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SUPER_CHARGE: Final = 23  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_UPS_MODEL: Final = 24  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SEND_TIME_ZONE: Final = 25  # ble=8 DevicePropertyChange
ACTION_ID_PORTABLE_GET_CHARGE_PLAN: Final = 26  # ble=15 QueryElectricityStrategy
ACTION_ID_PORTABLE_ADD_CHARGE_PLAN: Final = 27  # ble=16 InsertElectricityStrategy
ACTION_ID_PORTABLE_UPDATE_CHARGE_PLAN: Final = 28  # ble=17 UpdateElectricityStrategy
ACTION_ID_PORTABLE_DELETE_CHARGE_PLAN: Final = 29  # ble=18 DeleteElectricityStrategy
ACTION_ID_PORTABLE_CURRENT_CHARGE_PLAN: Final = 30
# ble=21 QueryCurrentElectricityStrategy
ACTION_ID_PORTABLE_ENERGY_STORAGE_CHARGE_LIMIT: Final = 31
# ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_USE_POWER_MODE: Final = 32  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_CUSTOM_USE_BATTERY: Final = 33  # ble=22 SetBatteryBoundry
#: Derived back-off applied to the custom-use upper bound: bc = cl - 5 (app rule).
CUSTOM_USE_BATTERY_BC_OFFSET: Final = 5
ACTION_ID_PORTABLE_AC_COUNTDOWN: Final = 34  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_DC_COUNTDOWN: Final = 35  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_DC_USB_COUNTDOWN: Final = 36  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_DC_CAR_COUNTDOWN: Final = 37  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SET_CHARGE_POWER: Final = 38  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_POWER_PACK_BLINK: Final = 39  # ble=98 ControlSubDevice
ACTION_ID_PORTABLE_AC_OUTPUT_MODE: Final = 40  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_AC_OUTPUT_DELAY: Final = 41  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SET_PEAKS_TROUGHS: Final = 42  # ble=130 TOUSchedule
ACTION_ID_PORTABLE_GET_PEAKS_TROUGHS: Final = 43  # ble=131 QueryTOUSchedule
ACTION_ID_PORTABLE_BLUETOOTH_SLEEP: Final = 44  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_RESTART: Final = 45  # ble=96 DeviceReboot
ACTION_ID_PORTABLE_POWER_OFF: Final = 46  # ble=97 DevicePowerOff
ACTION_ID_PORTABLE_OUTPUT_PRIORITY_SWITCH: Final = 47  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_OUTPUT_PRIORITY: Final = 48  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_OUTPUT_PRIORITY_SOC: Final = 49  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_SYNC_MQTT_INFO: Final = 50  # ble=99 DevicePropertyChange
ACTION_ID_PORTABLE_READ_SUB_CT: Final = 51  # ble=110 QuerySubDeviceGroupProperty
ACTION_ID_PORTABLE_GET_WIFI_CONFIG: Final = 52  # ble=124 QueryWifiConfig
ACTION_ID_PORTABLE_DISCHARGE_MEMORY: Final = 53  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_GET_STORM_EVENT: Final = 54  # ble=23 QueryWeatherPlan
ACTION_ID_PORTABLE_STORM_EVENT_SWITCH: Final = 57  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_RESERVE_THRESHOLD: Final = 58  # ble=4 DevicePropertyChange
ACTION_ID_PORTABLE_RESERVE_SWITCH: Final = 59  # ble=4 DevicePropertyChange

PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID: Final = {
    ACTION_ID_PORTABLE_OTA_PAGE_DATA: 103,
    ACTION_ID_PORTABLE_OTA_VERSION: 100,
    ACTION_ID_PORTABLE_NOTIFY_CAN_OTA: 101,
    ACTION_ID_PORTABLE_NOTIFY_OTA_TOTAL_PAGE: 102,
    ACTION_ID_PORTABLE_READ_WIFI_LIST: 1,
    ACTION_ID_PORTABLE_READ_DEVICE_INFO: 3,
    ACTION_ID_PORTABLE_WRITE_WIFI_INFO: 2,
    ACTION_ID_PORTABLE_GET_POWER_PACK_LIST: 6,
    ACTION_ID_PORTABLE_GET_ELECTRICITY_DATA_COUNT: 7,
    ACTION_ID_PORTABLE_OUTPUT_DC: 4,
    ACTION_ID_PORTABLE_OUTPUT_DC_USB: 4,
    ACTION_ID_PORTABLE_OUTPUT_DC_CAR: 4,
    ACTION_ID_PORTABLE_OUTPUT_AC: 4,
    ACTION_ID_PORTABLE_OUTPUT_AC240: 4,
    ACTION_ID_PORTABLE_LIGHT: 4,
    ACTION_ID_PORTABLE_SCREEN: 4,
    ACTION_ID_PORTABLE_AUTO_SHUTDOWN_TIME: 4,
    ACTION_ID_PORTABLE_ENERGY_SAVING: 4,
    ACTION_ID_PORTABLE_SETTING_CHARGE: 4,
    ACTION_ID_PORTABLE_SETTING_BATTERY: 4,
    ACTION_ID_PORTABLE_SUPER_CHARGE: 4,
    ACTION_ID_PORTABLE_UPS_MODEL: 4,
    ACTION_ID_PORTABLE_SEND_TIME_ZONE: 8,
    ACTION_ID_PORTABLE_GET_CHARGE_PLAN: 15,
    ACTION_ID_PORTABLE_ADD_CHARGE_PLAN: 16,
    ACTION_ID_PORTABLE_UPDATE_CHARGE_PLAN: 17,
    ACTION_ID_PORTABLE_DELETE_CHARGE_PLAN: 18,
    ACTION_ID_PORTABLE_CURRENT_CHARGE_PLAN: 21,
    ACTION_ID_PORTABLE_ENERGY_STORAGE_CHARGE_LIMIT: 4,
    ACTION_ID_PORTABLE_USE_POWER_MODE: 4,
    ACTION_ID_PORTABLE_CUSTOM_USE_BATTERY: 22,
    ACTION_ID_PORTABLE_AC_COUNTDOWN: 4,
    ACTION_ID_PORTABLE_DC_COUNTDOWN: 4,
    ACTION_ID_PORTABLE_DC_USB_COUNTDOWN: 4,
    ACTION_ID_PORTABLE_DC_CAR_COUNTDOWN: 4,
    ACTION_ID_PORTABLE_SET_CHARGE_POWER: 4,
    ACTION_ID_PORTABLE_POWER_PACK_BLINK: 98,
    ACTION_ID_PORTABLE_AC_OUTPUT_MODE: 4,
    ACTION_ID_PORTABLE_AC_OUTPUT_DELAY: 4,
    ACTION_ID_PORTABLE_SET_PEAKS_TROUGHS: 130,
    ACTION_ID_PORTABLE_GET_PEAKS_TROUGHS: 131,
    ACTION_ID_PORTABLE_BLUETOOTH_SLEEP: 4,
    ACTION_ID_PORTABLE_RESTART: 96,
    ACTION_ID_PORTABLE_POWER_OFF: 97,
    ACTION_ID_PORTABLE_OUTPUT_PRIORITY_SWITCH: 4,
    ACTION_ID_PORTABLE_OUTPUT_PRIORITY: 4,
    ACTION_ID_PORTABLE_OUTPUT_PRIORITY_SOC: 4,
    ACTION_ID_PORTABLE_SYNC_MQTT_INFO: 99,
    ACTION_ID_PORTABLE_READ_SUB_CT: 110,
    ACTION_ID_PORTABLE_GET_WIFI_CONFIG: 124,
    ACTION_ID_PORTABLE_DISCHARGE_MEMORY: 4,
    ACTION_ID_PORTABLE_GET_STORM_EVENT: 23,
    ACTION_ID_PORTABLE_STORM_EVENT_SWITCH: 4,
    ACTION_ID_PORTABLE_RESERVE_THRESHOLD: 4,
    ACTION_ID_PORTABLE_RESERVE_SWITCH: 4,
}

# Frozenset of every portable command ID for coordinator-owned command routing.
# Mirrors ``MQTT_ACTION_IDS_*`` but scoped to the
# ``com.hbxn.control.device.cmd.portable.b`` enum.
PORTABLE_ACTION_IDS: Final = frozenset({
    ACTION_ID_PORTABLE_OTA_PAGE_DATA,
    ACTION_ID_PORTABLE_OTA_VERSION,
    ACTION_ID_PORTABLE_NOTIFY_CAN_OTA,
    ACTION_ID_PORTABLE_NOTIFY_OTA_TOTAL_PAGE,
    ACTION_ID_PORTABLE_READ_WIFI_LIST,
    ACTION_ID_PORTABLE_READ_DEVICE_INFO,
    ACTION_ID_PORTABLE_WRITE_WIFI_INFO,
    ACTION_ID_PORTABLE_GET_POWER_PACK_LIST,
    ACTION_ID_PORTABLE_GET_ELECTRICITY_DATA_COUNT,
    ACTION_ID_PORTABLE_OUTPUT_DC,
    ACTION_ID_PORTABLE_OUTPUT_DC_USB,
    ACTION_ID_PORTABLE_OUTPUT_DC_CAR,
    ACTION_ID_PORTABLE_OUTPUT_AC,
    ACTION_ID_PORTABLE_OUTPUT_AC240,
    ACTION_ID_PORTABLE_LIGHT,
    ACTION_ID_PORTABLE_SCREEN,
    ACTION_ID_PORTABLE_AUTO_SHUTDOWN_TIME,
    ACTION_ID_PORTABLE_ENERGY_SAVING,
    ACTION_ID_PORTABLE_SETTING_CHARGE,
    ACTION_ID_PORTABLE_SETTING_BATTERY,
    ACTION_ID_PORTABLE_SUPER_CHARGE,
    ACTION_ID_PORTABLE_UPS_MODEL,
    ACTION_ID_PORTABLE_SEND_TIME_ZONE,
    ACTION_ID_PORTABLE_GET_CHARGE_PLAN,
    ACTION_ID_PORTABLE_ADD_CHARGE_PLAN,
    ACTION_ID_PORTABLE_UPDATE_CHARGE_PLAN,
    ACTION_ID_PORTABLE_DELETE_CHARGE_PLAN,
    ACTION_ID_PORTABLE_CURRENT_CHARGE_PLAN,
    ACTION_ID_PORTABLE_ENERGY_STORAGE_CHARGE_LIMIT,
    ACTION_ID_PORTABLE_USE_POWER_MODE,
    ACTION_ID_PORTABLE_CUSTOM_USE_BATTERY,
    ACTION_ID_PORTABLE_AC_COUNTDOWN,
    ACTION_ID_PORTABLE_DC_COUNTDOWN,
    ACTION_ID_PORTABLE_DC_USB_COUNTDOWN,
    ACTION_ID_PORTABLE_DC_CAR_COUNTDOWN,
    ACTION_ID_PORTABLE_SET_CHARGE_POWER,
    ACTION_ID_PORTABLE_POWER_PACK_BLINK,
    ACTION_ID_PORTABLE_AC_OUTPUT_MODE,
    ACTION_ID_PORTABLE_AC_OUTPUT_DELAY,
    ACTION_ID_PORTABLE_SET_PEAKS_TROUGHS,
    ACTION_ID_PORTABLE_GET_PEAKS_TROUGHS,
    ACTION_ID_PORTABLE_BLUETOOTH_SLEEP,
    ACTION_ID_PORTABLE_RESTART,
    ACTION_ID_PORTABLE_POWER_OFF,
    ACTION_ID_PORTABLE_OUTPUT_PRIORITY_SWITCH,
    ACTION_ID_PORTABLE_OUTPUT_PRIORITY,
    ACTION_ID_PORTABLE_OUTPUT_PRIORITY_SOC,
    ACTION_ID_PORTABLE_SYNC_MQTT_INFO,
    ACTION_ID_PORTABLE_READ_SUB_CT,
    ACTION_ID_PORTABLE_GET_WIFI_CONFIG,
    ACTION_ID_PORTABLE_DISCHARGE_MEMORY,
    ACTION_ID_PORTABLE_GET_STORM_EVENT,
    ACTION_ID_PORTABLE_STORM_EVENT_SWITCH,
    ACTION_ID_PORTABLE_RESERVE_THRESHOLD,
    ACTION_ID_PORTABLE_RESERVE_SWITCH,
})

# Third-party MQTT bridge body keys per ``ThirdPartyMqttBody.smali``.
FIELD_THIRD_PARTY_MQTT_ENABLE: Final = "enable"
FIELD_THIRD_PARTY_MQTT_IP: Final = "ip"
FIELD_THIRD_PARTY_MQTT_PORT: Final = "port"
FIELD_THIRD_PARTY_MQTT_USERNAME: Final = "userName"
FIELD_THIRD_PARTY_MQTT_PASSWORD: Final = "password"
FIELD_THIRD_PARTY_MQTT_TOKEN: Final = "token"

# Subdevice ``devType`` values from the Jackery app's ``HomeSubDeviceType``
# enum (one ordinal per type, 1..10). The Home Assistant integration uses the
# numeric value as the ``devType`` body field for QuerySubDeviceGroupProperty
# bodies and to route inbound UploadSubDeviceGroupProperty payloads.
# table in sync with docs/PROTOCOL.md §3 and docs/PROTOCOL.md §2.
SUBDEVICE_DEV_TYPE_BATTERY_PACK: Final = 1
SUBDEVICE_DEV_TYPE_COMBO: Final = 2
SUBDEVICE_DEV_TYPE_CT: Final = 3
SUBDEVICE_DEV_TYPE_METER_HEAD: Final = 4
SUBDEVICE_DEV_TYPE_METER: Final = 5
SUBDEVICE_DEV_TYPE_SOCKET: Final = 6
SUBDEVICE_DEV_TYPE_BREAKER: Final = 7
SUBDEVICE_DEV_TYPE_SMOKE: Final = 8
SUBDEVICE_DEV_TYPE_TEMP_HUMIDITY: Final = 9
SUBDEVICE_DEV_TYPE_WATER_LEAK: Final = 10

# The app enum defines devTypes 5 and 7..10, but the SolarVault MQTT model
# exposes no matching READ_SUB_DEVICE_* actionId or HomeSubBody array for them.
SUBDEVICE_DEV_TYPES_WITH_QUERY_ACTION: Final = frozenset({
    SUBDEVICE_DEV_TYPE_BATTERY_PACK,
    SUBDEVICE_DEV_TYPE_COMBO,
    SUBDEVICE_DEV_TYPE_CT,
    SUBDEVICE_DEV_TYPE_METER_HEAD,
    SUBDEVICE_DEV_TYPE_SOCKET,
})
SUBDEVICE_DEV_TYPES_ENUM_ONLY: Final = frozenset({
    SUBDEVICE_DEV_TYPE_METER,
    SUBDEVICE_DEV_TYPE_BREAKER,
    SUBDEVICE_DEV_TYPE_SMOKE,
    SUBDEVICE_DEV_TYPE_TEMP_HUMIDITY,
    SUBDEVICE_DEV_TYPE_WATER_LEAK,
})

# Subdevice ``scanName`` catalog from the Jackery app's accessory enum.
# Source: ``source-of-truth/jackery_smali_home_assistant_report.html`` section
# "Subdevice-/Zubehör-Erkennung" — the table the app's
# ``DeviceJackeryAccessoriesExistApi`` populates from BLE/mDNS scans.
# Keys are the wire ``scanName`` exactly as the firmware reports them
# (case-sensitive; HTO codes are uppercase, branded units are lowercase).
SUBDEVICE_SCAN_NAME_DEV_TYPES: Final[dict[str, int]] = {
    # UNKNOWN sentinel: intentionally omitted at runtime (no scanName match).
    # Reference accessories.types[0] = UNKNOWN/devType=0; kept as comment
    # for audit completeness per source-of-truth/jackery_complete_reference.json.
    "shellyproem50": SUBDEVICE_DEV_TYPE_CT,
    "shellypro3em": SUBDEVICE_DEV_TYPE_CT,
    "shellypro3em63": SUBDEVICE_DEV_TYPE_CT,
    "ecotracker": SUBDEVICE_DEV_TYPE_METER_HEAD,
    "p1meter": SUBDEVICE_DEV_TYPE_METER_HEAD,
    "homey_energy_dongle": SUBDEVICE_DEV_TYPE_METER_HEAD,
    "shellyplusplugs": SUBDEVICE_DEV_TYPE_SOCKET,
    "shellyplugsg3": SUBDEVICE_DEV_TYPE_SOCKET,
    "HTO892A": SUBDEVICE_DEV_TYPE_METER_HEAD,
    "HTO904A": SUBDEVICE_DEV_TYPE_SOCKET,
    "HTO905A": SUBDEVICE_DEV_TYPE_METER_HEAD,
    "HTO906A": SUBDEVICE_DEV_TYPE_CT,
    "HTO907A": SUBDEVICE_DEV_TYPE_CT,
    "HTO2675A": SUBDEVICE_DEV_TYPE_CT,
    "HTO2604A": SUBDEVICE_DEV_TYPE_CT,
    "HTO910A": SUBDEVICE_DEV_TYPE_METER_HEAD,
}

# Human-readable labels mirroring the Jackery app's accessory enum. Used
# for device-info display and diagnostics; keep ordering aligned with
# SUBDEVICE_SCAN_NAME_DEV_TYPES so future audits can diff both maps.
SUBDEVICE_SCAN_NAME_LABELS: Final[dict[str, str]] = {
    "shellyproem50": "Shelly Pro EM-50",
    "shellypro3em": "Shelly Pro 3EM",
    "shellypro3em63": "Shelly Pro 3EM-63",
    "ecotracker": "EcoTracker P1/R1",
    "p1meter": "P1 Meter",
    "homey_energy_dongle": "Homey Energy Dongle",
    "shellyplusplugs": "Shelly Plus Plug S",
    "shellyplugsg3": "Shelly Plug S Gen3",
    "HTO892A": "Jackery HTO892A (Meter Head)",
    "HTO904A": "Jackery HTO904A (Socket)",
    "HTO905A": "Jackery HTO905A (Meter Head)",
    "HTO906A": "Jackery HTO906A (CT)",
    "HTO907A": "Jackery HTO907A (CT)",
    "HTO2675A": "Jackery HTO907B (CT)",
    "HTO2604A": "Jackery HTO2604A (CT)",
    "HTO910A": "Jackery HTO910A (Meter Head)",
}

# Manufacturer names per accessory ``scanName``. Used for HA DeviceInfo so
# the UI shows the real brand instead of the raw wire identifier. Keys
# must stay aligned with SUBDEVICE_SCAN_NAME_DEV_TYPES; the value is what
# the corresponding stand-alone HA integration also reports (e.g. the
# Shelly integration uses "Shelly", HomeWizard uses "HomeWizard").
SUBDEVICE_SCAN_NAME_MANUFACTURERS: Final[dict[str, str]] = {
    "shellyproem50": "Shelly",
    "shellypro3em": "Shelly",
    "shellypro3em63": "Shelly",
    "ecotracker": "EcoTracker",
    "p1meter": "HomeWizard",
    "homey_energy_dongle": "Homey",
    "shellyplusplugs": "Shelly",
    "shellyplugsg3": "Shelly",
    "HTO892A": "Jackery",
    "HTO904A": "Jackery",
    "HTO905A": "Jackery",
    "HTO906A": "Jackery",
    "HTO907A": "Jackery",
    "HTO2675A": "Jackery",
    "HTO2604A": "Jackery",
    "HTO910A": "Jackery",
}

# Set of all known accessory ``scanName`` values.
SUBDEVICE_SCAN_NAMES: Final[frozenset[str]] = frozenset(
    SUBDEVICE_SCAN_NAME_DEV_TYPES.keys()
)

# ``DeviceJackeryAccessoriesExistApi$SCANTY`` enum values. The Jackery
# cloud uses this string to tell the app whether the accessory was
# discovered via BLE advertisement or via local mDNS. Both paths are
# documented and both should map to the same accessory catalog above.
SUBDEVICE_SCAN_TYPE_BLE: Final = "BLE"
SUBDEVICE_SCAN_TYPE_MDNS: Final = "MDNS"
SUBDEVICE_SCAN_TYPES: Final[frozenset[str]] = frozenset({
    SUBDEVICE_SCAN_TYPE_BLE,
    SUBDEVICE_SCAN_TYPE_MDNS,
})

# Sets used for MQTT message routing in coordinator.async_handle_mqtt_message:
MQTT_ACTION_IDS_DEVICE_PROPERTY: Final = frozenset({3011})
MQTT_ACTION_IDS_ALARM: Final = frozenset({3042})
MQTT_ACTION_IDS_SCHEDULE: Final = frozenset({
    ACTION_ID_TIMER_TASK_ADD,
    ACTION_ID_TIMER_TASK_DELETE,
    ACTION_ID_TIMER_TASK_UPDATE,
    ACTION_ID_TIMER_TASK_READ,
})
MQTT_ACTION_IDS_COMBINE: Final = frozenset({
    3019,
    3021,
    3027,
    3029,
    3039,
    3040,
    3041,
    3043,
    3044,
})
# Inbound UploadSubDeviceGroupProperty action IDs the integration consumes.
# 3014=battery pack, 3031=CT, 3032=socket (smart plug), 3033=meter head,
# 3037=combo.
MQTT_ACTION_IDS_SUBDEVICE: Final = frozenset({3014, 3031, 3032, 3033, 3037})

# --- constants unioned from other variants ---
CONF_ENABLE_WEEK_STATISTICS: Final = "enable_week_statistics"
DEFAULT_ENABLE_WEEK_STATISTICS: Final = True
CONF_ENABLE_MONTH_STATISTICS: Final = "enable_month_statistics"
DEFAULT_ENABLE_MONTH_STATISTICS: Final = True
CONF_ENABLE_YEAR_STATISTICS: Final = "enable_year_statistics"
DEFAULT_ENABLE_YEAR_STATISTICS: Final = True
EXTERNAL_STAT_BUCKET_DAILY: Final = "daily"
CONF_ENABLE_PAYLOAD_DEBUG_LOG: Final = "enable_payload_debug_log"
DEFAULT_ENABLE_PAYLOAD_DEBUG_LOG: Final = False
CONF_ENABLE_HOUR_STATISTICS: Final = "enable_hour_statistics"
DEFAULT_ENABLE_HOUR_STATISTICS: Final = True
CONF_ENABLE_DAY_STATISTICS: Final = "enable_day_statistics"
DEFAULT_ENABLE_DAY_STATISTICS: Final = True
# Live Jackery main-device and battery-pack energy counters use hundredths of
# one kWh. Owner diagnostics on 2026-08-11 match raw day deltas (pvEgy=1817)
# to HTTP day kWh (pvEgy=17.88). Third-party CT counters remain Wh.
JACKERY_LIVE_ENERGY_UNITS_PER_KWH: Final = 100
CT_LIVE_ENERGY_UNITS_PER_KWH: Final = 1000
LOCAL_DAILY_LIFETIME_METRICS: Final[tuple[str, ...]] = (
    APP_DEVICE_STAT_PV_ENERGY,
    APP_STAT_PV1_ENERGY,
    APP_STAT_PV2_ENERGY,
    APP_STAT_PV3_ENERGY,
    APP_STAT_PV4_ENERGY,
    APP_DEVICE_STAT_BATTERY_CHARGE,
    APP_DEVICE_STAT_BATTERY_DISCHARGE,
    APP_DEVICE_STAT_ONGRID_INPUT,
    APP_DEVICE_STAT_ONGRID_OUTPUT,
    APP_DEVICE_STAT_BATTERY_TO_GRID,
    APP_DEVICE_STAT_PV_TO_BATTERY,
    APP_DEVICE_STAT_PV_TO_ONGRID,
    APP_DEVICE_STAT_ONGRID_TO_BATTERY,
    APP_DEVICE_STAT_EPS_INPUT,
    APP_DEVICE_STAT_EPS_OUTPUT,
    APP_DEVICE_STAT_AC_TO_BATTERY,
    APP_DEVICE_STAT_AC_TO_ONGRID,
    APP_DEVICE_STAT_BATTERY_TO_AC,
    APP_DEVICE_STAT_ONGRID_TO_AC_LOAD,
    APP_DEVICE_STAT_PV_TO_AC,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
)
PAYLOAD_LOCAL_DAILY_ENERGY: Final = "local_daily_energy"

# Recorder exclusion: diagnostic sensors that dump full payloads into
# extra_state_attributes.  The frozensets list every attribute key so the
# Recorder skips them on state-change writes.
UNRECORDED_ATTRS_HTTP_API: Final = frozenset({
    "connected",
    "requests_total",
    "polling",
    "slow_metrics_interval_seconds",
    "historical_metrics_interval_seconds",
    "shadow_measurements_interval_seconds",
    "shadow_config_interval_seconds",
    "requests_failed",
    "timeouts_total",
    "auth_retries",
    "mqtt_messages_seen",
    "mqtt_messages_dropped",
    "mqtt_birth_publishes",
    "mqtt_birth_publish_failed",
    "mqtt_last_birth_at",
    "last_error",
    "connect_attempts",
    "consecutive_auth_failures",
})
UNRECORDED_ATTRS_CLOUD_MQTT: Final = frozenset({
    "connected",
    "messages_seen",
    "messages_dropped",
    "birth_publishes",
    "birth_publish_failed",
    "last_birth_at",
    "last_connect_at",
    "last_disconnect_at",
    "last_message_at",
    "last_error",
    "connect_attempts",
    "consecutive_auth_failures",
    "topic_count",
    "tls_custom_ca_loaded",
    "library",
})
UNRECORDED_ATTRS_LOCAL_MQTT: Final = frozenset({
    "broker_counters_scope",
    "coordinator_counters_scope",
    "transport_counters_scope",
    "device_messages_accepted_scope",
    "transport_instance_started_at",
    "connected",
    "broker_connected",
    "subscribed",
    "subscription_retry_active",
    "started",
    "periodic_requests_active",
    "snapshot_request_active",
    "messages_published",
    "publish_errors",
    "last_publish_at",
    "subscription_filter_count",
    "subscription_attempt_failure_count",
    "subscription_failures_by_topic",
    "requested_topics",
    "subscribed_topics",
    "topics_seen_count",
    "topics_seen",
    "topics_seen_truncated",
    "messages_broker_metadata",
    "device_status_messages_received",
    "device_event_messages_received",
    "device_traffic_observed",
    "head_device_traffic_observed",
    "lifetime_traffic_observed",
    "device_traffic_observed_count",
    "head_device_traffic_observed_count",
    "lifetime_traffic_observed_count",
    "device_messages_accepted",
    "device_telemetry_age_seconds",
    "device_telemetry_freshness_seconds",
    "bridge_config_status",
    "bridge_config_attempts",
    "bridge_stale_rearm_attempts",
    "bridge_last_stale_rearm_at",
    "messages_received",
    "messages_dropped",
    "messages_forwarded",
    "messages_filtered",
    "messages_rejected_by_sink",
    "rejection_reason_counts",
    "last_rejection_reason",
    "messages_oversized",
    "messages_oversized_identified_own_export",
    "messages_oversized_not_identified_own_export",
    "sink_errors",
    "last_sink_error",
    "last_connect_at",
    "last_disconnect_at",
    "last_message_at",
    "last_error",
    "connect_attempts",
    "local_mqtt_active",
    "library",
})

# Cumulative lifetime energy counter keys carried by live property payloads.
# They follow the same transport-neutral, arrival-order ingest path as every
# other live value; HTTP, cloud MQTT, BLE and local MQTT may all refresh them.
DEVICE_LIFETIME_COUNTER_KEYS: Final = frozenset({
    APP_DEVICE_STAT_PV_ENERGY,
    APP_STAT_PV1_ENERGY,
    APP_STAT_PV2_ENERGY,
    APP_STAT_PV3_ENERGY,
    APP_STAT_PV4_ENERGY,
    APP_DEVICE_STAT_BATTERY_CHARGE,
    APP_DEVICE_STAT_BATTERY_DISCHARGE,
    APP_DEVICE_STAT_ONGRID_INPUT,
    APP_DEVICE_STAT_ONGRID_OUTPUT,
    APP_DEVICE_STAT_BATTERY_TO_GRID,
    APP_DEVICE_STAT_PV_TO_BATTERY,
    APP_DEVICE_STAT_ONGRID_TO_BATTERY,
    APP_DEVICE_STAT_EPS_INPUT,
    APP_DEVICE_STAT_EPS_OUTPUT,
    APP_DEVICE_STAT_AC_TO_BATTERY,
    APP_DEVICE_STAT_AC_TO_ONGRID,
    APP_DEVICE_STAT_BATTERY_TO_AC,
    APP_DEVICE_STAT_ONGRID_TO_AC_LOAD,
    APP_DEVICE_STAT_PV_TO_AC,
    APP_DEVICE_STAT_PV_TO_ONGRID,
})

# HTTP-only field keys: identity/config/setup fields that come exclusively from
# the HTTP API and must never be overwritten by supplemental MQTT/BLE/local-MQTT
# live property frames. These are used by the HTTP-first merge guard.
HTTP_ONLY_FIELDS: Final = frozenset({
    FIELD_ACTION_ID,
    FIELD_ALERT_ID,
    FIELD_BIND_ID,
    FIELD_DEVICE_CODE,
    FIELD_DEVICE_NAME,
    FIELD_DEVICE_SN,
    FIELD_DEV_SN,
    FIELD_DEV_MODEL,
    FIELD_HOST,
    FIELD_ICON,
    FIELD_ICON_PATH,
    FIELD_INTEGRATOR_ENABLED,
    FIELD_MANUFACTURER_CODE,
    FIELD_MODEL_CODE,
    FIELD_MODEL_ID,
    FIELD_MODEL_NAME,
    FIELD_OWNER_ID,
    FIELD_REMARK,
    FIELD_SYSTEM_SN,
    FIELD_SYSTEM_NAME,
    FIELD_WNAME,
    "deviceId",
    "devId",
    "smartSocketId",
    "subDeviceSn",
    "systemId",
    "systemName",
})

# Shared entity description defaults (formerly entity_contract.py).
DEFAULT_LIVE_SOURCES: Final[tuple[str, ...]] = (
    "http",
    "cloud_mqtt",
    "local_mqtt",
    "ble",
)
DEFAULT_NULL_SEMANTICS: Final = "ignore"
# Limit concurrent control-write/update calls. This is a setter platform:
# writes go to the cloud and to MQTT. Serializing keeps the queue depth on
# the broker bounded and prevents reordering of `DevicePropertyChange`
# commands per HA dev guidance for write-heavy platforms.
_STATISTICS_BACKFILL_STORE_VERSION: Final = 1
_STATISTICS_BACKFILL_STORE_KEY: Final = "statistics_backfill"
_THIRD_PARTY_MQTT_CONFIG_KEYS: Final = (
    FIELD_THIRD_PARTY_MQTT_USERNAME,
    FIELD_THIRD_PARTY_MQTT_PASSWORD,
    FIELD_THIRD_PARTY_MQTT_TOKEN,
)
_BLE_SERVICE_CONNECT_TIMEOUT_SEC: Final = 35.0
_JACKERY_MAIN_DEVICE_RE: Final = re.compile(r"^(\d+)(?:_.+)?$")
SAVINGS_PRICE_PRECISION: Final = 5
# Options surface in the UI flow. Payload-debug logging is deliberately not
# listed here because it is not a generic entity-creation default.
_OPTION_DEFAULTS: dict[str, bool] = {
    CONF_CREATE_SMART_METER_DERIVED_SENSORS: DEFAULT_CREATE_SMART_METER_DERIVED_SENSORS,
    CONF_CREATE_CALCULATED_POWER_SENSORS: DEFAULT_CREATE_CALCULATED_POWER_SENSORS,
    CONF_CREATE_SAVINGS_DETAIL_SENSORS: DEFAULT_CREATE_SAVINGS_DETAIL_SENSORS,
    CONF_ENABLE_BLE_TRANSPORT: DEFAULT_ENABLE_BLE_TRANSPORT,
    CONF_ENABLE_DAY_STATISTICS: DEFAULT_ENABLE_DAY_STATISTICS,
    CONF_ENABLE_WEEK_STATISTICS: DEFAULT_ENABLE_WEEK_STATISTICS,
    CONF_ENABLE_MONTH_STATISTICS: DEFAULT_ENABLE_MONTH_STATISTICS,
    CONF_ENABLE_YEAR_STATISTICS: DEFAULT_ENABLE_YEAR_STATISTICS,
    CONF_ENABLE_DERIVED_HOME_ENERGY_FALLBACK: (
        DEFAULT_ENABLE_DERIVED_HOME_ENERGY_FALLBACK
    ),
}

_ENTITY_CREATING_OPTION_KEYS: frozenset[str] = frozenset({
    CONF_CREATE_SMART_METER_DERIVED_SENSORS,
    CONF_CREATE_CALCULATED_POWER_SENSORS,
    CONF_CREATE_SAVINGS_DETAIL_SENSORS,
})

_RECONFIGURE_IN_PLACE_OPTION_KEYS: frozenset[str] = (
    frozenset(_OPTION_DEFAULTS) - _ENTITY_CREATING_OPTION_KEYS
) | {CONF_ENABLE_PAYLOAD_DEBUG_LOG, CONF_SCAN_INTERVAL}

# NOTE: PACK_FIELD_LAST_SEEN_AT is declared once near the top of this module.
# A duplicate ``Final`` re-declaration stood here and is invalid typing.
