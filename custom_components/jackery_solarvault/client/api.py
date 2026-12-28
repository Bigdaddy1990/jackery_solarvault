"""Async API client for the Jackery SolarVault cloud (iot.jackeryapp.com).

Endpoint paths and polling rules are mirrored from PROTOCOL.md §2.
MQTT command details are documented separately in PROTOCOL.md §3.
Field and endpoint references are additionally mirrored from the extracted
catalogs in ``docs/`` (including ``hbxn_commands.html`` and the
``jackery_*_v2.html`` endpoint/model catalogs).

Domain-specific endpoint methods are exposed through the unified
``JackeryApi`` facade. Coordinator-owned routing stays outside this client.

Auth:     /v1/auth/login              (AES-128-ECB + RSA-1024 hybrid)
Systems:  /v1/device/system/list      (no params)
Device:   /v1/device/property         (?deviceId=<long>)
Alarms:   /v1/api/alarm               (?systemId=<long>)
Stats:    /v1/device/stat/systemStatistic     (?systemId=<long>)
Trends:   /v1/device/stat/sys/pv/statics      (?systemId&beginDate&endDate&dateType)
          /trends is the compatibility fallback after App code 10600.
Price:    /v1/device/dynamic/powerPriceConfig (?systemId=<long>)
"""

import asyncio
import base64
import binascii
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
import functools
import hashlib
from http import HTTPStatus
import inspect
from ipaddress import IPv6Address, ip_address
import json
import logging
import os
import re
import socket
import tempfile
import time
from typing import TYPE_CHECKING, Any, Final, TypedDict
from urllib.parse import parse_qs, urlsplit, urlunsplit
import uuid

import aiohttp
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from cryptography.hazmat.primitives.serialization import load_der_public_key
import voluptuous as vol
from yarl import URL

from ..const import (
    ACCESSORIES_BIND_PATH,
    ACCESSORIES_EXIST_PATH,
    ACCESSORIES_JACKERY_EXIST_PATH,
    ACCESSORIES_LIST_PATH,
    ACCESSORIES_NAME_PATH,
    ACCESSORIES_PATH,
    ACCESSORIES_SCANNABLE_PATH,
    ACCESSORIES_SYNC_PATH,
    ACCESSORIES_UNBIND_PATH,
    AC_NICKNAME_PATH,
    AIEMS_ENERGY_PREDICTION_PATH,
    AIEMS_MODE_STATUS_PATH,
    ALARM_DETAIL_PATH,
    ALARM_PATH,
    ALERT_SYNC_PATH,
    APP_CHART_SERIES_Y,
    APP_CHART_SERIES_Y1,
    APP_CHART_SERIES_Y2,
    APP_CHART_SERIES_Y3,
    APP_CHART_SERIES_Y4,
    APP_CHART_SERIES_Y5,
    APP_CHART_SERIES_Y6,
    APP_REQUEST_BEGIN_DATE,
    APP_REQUEST_DATE_TYPE,
    APP_REQUEST_END_DATE,
    APP_REQUEST_META,
    APP_REQUEST_STAT_TYPE,
    APP_VERSION,
    APP_VERSION_CODE,
    APP_VERSION_PATH,
    APP_VERSION_QUERY_NAME,
    APP_VERSION_QUERY_TYPE,
    AUTH_AUTO_RELOGIN_COOLDOWN_SEC,
    BANNER_LIST_PATH,
    BASE_URL,
    BATTERY_PACK_PATH,
    BATTERY_PASSPORT_PATH,
    BATTERY_TRENDS_PATH,
    BIND_CURRENCY_PATH,
    BLE_OTA_LINK_PATH,
    BLE_OTA_VERSIONS_PATH,
    BOX_STAT_PATH,
    CANCEL_ACCOUNT_PATH,
    CANCEL_CONTRACT_PATH,
    CARBON_STAT_PATH,
    CHARGE_REPORT_PATH,
    CHECK_VERIFY_CODE_PATH,
    CODE_OK,
    CODE_SESSION_REPLACED,
    CODE_TOKEN_EXPIRED,
    CONTRACT_LIST_PATH,
    CT_STAT_TYPE_L1,
    CURRENCY_LIST_PATH,
    CUTOFF_STAT_PATH,
    DATE_TYPE_DAY,
    DEVICE_ACCEPT_BIND_PATH,
    DEVICE_BATTERY_STAT_PATH,
    DEVICE_BIND_PATH,
    DEVICE_BLUETOOTH_KEY_PATH,
    DEVICE_CT_STAT_PATH,
    DEVICE_CURRENCY_PATH,
    DEVICE_EPS_STAT_PATH,
    DEVICE_HOME_STAT_PATH,
    DEVICE_LIST_PATH,
    DEVICE_METER_STAT_PATH,
    DEVICE_MODEL_HEADER,
    DEVICE_NICKNAME_PATH,
    DEVICE_PORTABLE_CT_STAT_PATH,
    DEVICE_PROPERTY_PATH,
    DEVICE_PV_STAT_PATH,
    DEVICE_QR_CODE_PATH,
    DEVICE_SHARED_LIST_PATH,
    DEVICE_SHARED_MANAGER_PATH,
    DEVICE_SHARED_REMOVE_ALL_PATH,
    DEVICE_SHARED_REMOVE_PATH,
    DEVICE_SOCKET_STATISTIC_PATH,
    DEVICE_SOCKET_STAT_PATH,
    DEVICE_STATISTIC_PATH,
    DEVICE_TIMEZONE_PATH,
    DEVICE_TODAY_ENERGY_PATH,
    DEVICE_UNBIND_PATH,
    DYNAMIC_PRICE_LOGIN_URL_PATH,
    DYNAMIC_PRICE_PATH,
    FAQ_ANSWER_PATH,
    FAQ_LIST_PATH,
    FAULT_LOG_MAX_PAGE_NUM,
    FAULT_LOG_MAX_PAGE_SIZE,
    FAULT_LOG_PATH,
    FEEDBACK_PATH,
    FIELD_ACCOUNT,
    FIELD_ACTION,
    FIELD_BATTERY_PACKS,
    FIELD_BAT_SOC,
    FIELD_BODY,
    FIELD_CELL_TEMP,
    FIELD_CODE,
    FIELD_COUNTRY_CODE,
    FIELD_CURRENCY,
    FIELD_CURRENT_VERSION,
    FIELD_DATA,
    FIELD_DEVICE_ID,
    FIELD_DEVICE_SN,
    FIELD_DEVICE_SN_LIST,
    FIELD_EC,
    FIELD_FUNCTION,
    FIELD_ID,
    FIELD_IN_PW,
    FIELD_IP,
    FIELD_IS_FIRMWARE_UPGRADE,
    FIELD_IT,
    FIELD_LIST,
    FIELD_LOGIN_TYPE,
    FIELD_MAC_ID,
    FIELD_MAX_POWER,
    FIELD_MODEL,
    FIELD_MQTT_PASSWORD,
    FIELD_MSG,
    FIELD_OP,
    FIELD_OT,
    FIELD_OUT_PW,
    FIELD_PASSWORD,
    FIELD_PLATFORM_COMPANY_ID,
    FIELD_RAW_TEXT,
    FIELD_RB,
    FIELD_REGION_CODE,
    FIELD_REGISTER_APP_ID,
    FIELD_SINGLE_PRICE,
    FIELD_SMART_SOCKET_ID,
    FIELD_SUB_DEVICE_SN,
    FIELD_SYSTEM_ID,
    FIELD_SYSTEM_NAME,
    FIELD_SYSTEM_REGION,
    FIELD_TARGET_FIRMWARE_IDS,
    FIELD_TARGET_MODULE_VERSION,
    FIELD_TARGET_VERSION,
    FIELD_TARGET_VERSION_ID,
    FIELD_TOKEN,
    FIELD_UPDATE_CONTENT,
    FIELD_UPDATE_STATUS,
    FIELD_UPGRADE_TYPE,
    FIELD_USER_ID,
    FIELD_VERSION,
    GCS_LIST_PATH,
    GENERATED_JWT_PATH,
    HOME_TRENDS_PATH,
    HTTP_CONNECT_TIMEOUT_SEC,
    HTTP_CONTENT_TYPE_FORM,
    HTTP_CONTENT_TYPE_JSON,
    HTTP_DNS_TIMEOUT_SEC,
    HTTP_HEADER_CONTENT_TYPE,
    HTTP_METHOD_GET,
    HTTP_METHOD_POST,
    HTTP_METHOD_PUT,
    HTTP_RAW_TEXT_LIMIT,
    INSTRUCTION_PATH,
    LOCATION_PATH,
    LOGIN_AES_KEY_LEN,
    LOGIN_AES_SEED_LEN,
    LOGIN_PATH,
    LOGIN_TIMEOUT_SEC,
    LOGOUT_PATH,
    MAX_POWER_SAVE_PATH,
    MODIFY_INFO_PATH,
    MQTT_CLIENT_ID_SUFFIX,
    MQTT_CREDENTIAL_CLIENT_ID,
    MQTT_CREDENTIAL_PASSWORD,
    MQTT_CREDENTIAL_USERNAME,
    MQTT_CREDENTIAL_USER_ID,
    MQTT_MAC_ID_PREFIX,
    MQTT_USERNAME_SEPARATOR,
    NOTIFY_LIST_PATH,
    OFFLINE_STAT_PATH,
    OTA_LIST_PATH,
    OTA_UPDATE_PATH,
    PLATFORM_HEADER,
    POWER3_PATH,
    POWER_PRICE_PATH,
    PRICE_HISTORY_CONFIG_PATH,
    PRICE_SOURCE_LIST_PATH,
    PRIVACY_CHECK_PATH,
    PRIVACY_CONSENT_PATH,
    PROFIT_STAT_PATH,
    PUSH_CONFIG_GET_PATH,
    PUSH_CONFIG_SET_PATH,
    PV_NAME_PATH,
    PV_TRENDS_LEGACY_PATH,
    PV_TRENDS_PATH,
    QUERY_TOU_PLAN_PATH,
    REDACTED_VALUE,
    REGISTER_APP_ID,
    REGISTER_PATH,
    REQUEST_TIMEOUT_SEC,
    RESET_PASSWORD_PATH,
    RSA_PUBLIC_KEY_B64,
    SAVE_CONTRACT_AUTH_PATH,
    SAVE_DYNAMIC_MODE_PATH,
    SAVE_LOCATION_ID_PATH,
    SAVE_SINGLE_MODE_PATH,
    SAVE_TOU_PLAN_PATH,
    SHELLY_AUTH_URL_PATH,
    SHELLY_BINDING_FAILURES_PATH,
    SHELLY_CONTROL_PATH,
    SHELLY_DEVICES_PATH,
    SHELLY_REALTIME_POWER_PATH,
    SHELLY_UNBIND_ACCOUNT_PATH,
    SHELLY_UNBIND_DEVICE_PATH,
    SMART_MODE_CHECK_PATH,
    SMART_MODE_INFO_PATH,
    SMART_MODE_START_PATH,
    SMART_SCHEDULE_PATH,
    SOC_STAT_PATH,
    SUB_SHADOW_PATH,
    SYMMETRY_NEGATIVE_METRICS,
    SYMMETRY_PORTABLE_NEGATIVE_METRICS,
    SYMMETRY_PORTABLE_POSITIVE_METRICS,
    SYMMETRY_POSITIVE_METRICS,
    SYMMETRY_STAT_PATH,
    SYSTEM_CREATE_PATH,
    SYSTEM_DEVICE_NAME_PATH,
    SYSTEM_EXIST_PATH,
    SYSTEM_LIST_PATH,
    SYSTEM_NAME_PATH,
    SYSTEM_SHADOW_PATH,
    SYSTEM_STATISTIC_PATH,
    SYS_VERSION,
    UNREAD_COUNT_PATH,
    UPDATE_REGISTER_ID_PATH,
    UPLOAD_HEADIMG_PATH,
    USER_AGENT,
    USER_INFO_PATH,
    VERIFY_CODE_PATH,
    ZONE_LIST_PATH,
)
from ..util import (
    PayloadDebugEvent,
    app_period_date_bounds,
    chart_series_debug,
    first_nonblank_int,
    jackery_dev_mode_enabled,
    redacted_json_safe_payload,
    safe_bool,
    safe_float,
)
from .credentials import (
    MAX_TOKEN_LENGTH,
    credential_fingerprint,
    credential_text,
    redacted_error_text,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from ipaddress import IPv4Address
    from urllib.parse import SplitResult


from .operation_errors import OperationErrors

_LOGGER = logging.getLogger(__name__)

_MAX_FEEDBACK_IMAGES: Final = 3
_MAX_INTERRUPTED_HTTP_RESPONSES: Final = 20
_MultipartFile = tuple[str, str, bytes, str | None]


def _log_value_shape(value: object) -> str:
    """Return a compact type/shape descriptor for a single value."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return type(value).__name__
    if isinstance(value, dict):
        return f"dict[{len(value)}]"
    if isinstance(value, list):
        return f"list[{len(value)}]"
    return type(value).__name__


def _log_body(body: object) -> str:
    """Render a bounded response shape for Home Assistant's normal debug log.

    Exact values remain available through the dedicated, redacted payload-debug
    JSONL. The HA log must not duplicate credentials, account data, or complete
    288-point chart arrays merely because integration DEBUG is enabled.
    """
    if isinstance(body, dict):
        max_keys = 24
        items = sorted(body.items(), key=lambda item: str(item[0]))
        shapes = [
            f"{str(key)[:48]}={_log_value_shape(value)}"
            for key, value in items[:max_keys]
        ]
        if len(items) > max_keys:
            shapes.append(f"…+{len(items) - max_keys}")
        return f"dict[{len(items)}]({", ".join(shapes)})"
    if isinstance(body, list):
        return f"list[{len(body)}]"
    return _log_value_shape(body)


# Expected byte length of the decoded MQTT password seed (AES-256 key material).
_MQTT_SEED_LEN: Final = 32
_HTTP_METHOD_DELETE: Final = "DELETE"

# Day-chart value series that carry per-bucket curve data (length-288 arrays).
# The x label series (APP_CHART_LABELS) and scalar totals are deliberately
# excluded — only these value series are coalesced when storing day responses.
_DAY_CHART_SERIES_KEYS: Final[tuple[str, ...]] = (
    APP_CHART_SERIES_Y,
    APP_CHART_SERIES_Y1,
    APP_CHART_SERIES_Y2,
    APP_CHART_SERIES_Y3,
    APP_CHART_SERIES_Y4,
    APP_CHART_SERIES_Y5,
    APP_CHART_SERIES_Y6,
)


def _data_field_accepted(data: dict[str, Any]) -> bool:
    """Return whether a Shelly write response signals acceptance.

    Current Shelly control responses use ``data.accepted``. The scalar
    ``data`` form is retained for older backend variants.
    """
    val = data.get(FIELD_DATA)
    if isinstance(val, dict):
        val = val.get("accepted")
    if val is True:
        return True
    if isinstance(val, (str, int)):
        return str(val).lower() in {"true", "1", "ok"}
    return False


class MqttSessionSnapshot(TypedDict):
    """Serializable MQTT session fields cached from a Jackery login."""

    user_id: str
    seed_b64: str
    mac_id: str
    mac_id_source: str


class JackeryError(Exception):
    """Base exception."""


class JackeryAuthError(JackeryError):
    """Authentication failure."""

    @classmethod
    def invalid_token(cls) -> JackeryAuthError:
        """Build a redacted invalid-login-token error."""
        return cls("Login returned an invalid token")


class JackeryApiError(JackeryError):
    """Generic API failure (cloud status/code text, never credentials)."""

    exposes_message = True

    @classmethod
    def payload_too_large(cls, limit: int) -> JackeryApiError:
        """Build an error for a response that exceeds the resource limit."""
        return cls(f"HTTP payload exceeds {limit} byte limit")

    @classmethod
    def unexpected_content_type(cls, media_type: str) -> JackeryApiError:
        """Build an error for a non-JSON response media type."""
        return cls(
            f"Unexpected Content-Type {media_type or "(missing)"}; expected JSON"
        )

    @classmethod
    def invalid_json(cls, context: str = "HTTP response") -> JackeryApiError:
        """Build a redacted invalid-JSON error."""
        return cls(f"{context} contained invalid JSON (redacted)")

    @classmethod
    def invalid_login_json(cls) -> JackeryApiError:
        """Build a redacted invalid-login-response error."""
        return cls("Login returned invalid JSON (response redacted)")


def _write_accepted(data: dict[str, Any]) -> bool:
    """Determines whether a write response from the API should be treated as accepted.

    Parameters:
        data (dict): Parsed JSON response; inspected for the top-level `data` field.

    Returns:
        `True` if the response's `data` field is not explicitly `False`, `False`
        otherwise.
    """
    return safe_bool(data.get(FIELD_DATA)) is not False


write_accepted = _write_accepted

# ---------------------------------------------------------------------------
# Crypto
# ---------------------------------------------------------------------------
type RandomBytesSource = Callable[[int], bytes]


def _aes_ecb_encrypt(plaintext: bytes, key: bytes) -> bytes:
    """Encrypt PKCS7-padded plaintext with AES-ECB.

    ECB is required by the Jackery Cloud wire protocol.
    """
    padder = PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(plaintext) + padder.finalize()
    # codeql[py/weak-cryptographic-algorithm]
    # AES-ECB is mandatory for the Jackery Cloud API wire protocol.
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    encryptor = cipher.encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def _aes_cbc_encrypt(plaintext: bytes, key: bytes, iv: bytes) -> bytes:
    """Encrypt PKCS7-padded plaintext with AES-CBC and the supplied IV."""
    padder = PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    encryptor = cipher.encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def encrypt_mqtt_body(body: dict[str, Any], bluetooth_key: bytes) -> str:
    """Encrypt an MQTT command body with AES-128-CBC/PKCS7.

    The compact JSON body uses ``bluetooth_key`` as AES key and IV.

    Parameters:
        body (dict[str, Any]): Command body to serialize and encrypt.
        bluetooth_key (bytes): 16-byte Bluetooth key used as both AES key and IV.

    Returns:
        str: Base64-encoded ciphertext.

    Raises:
        ValueError: If `bluetooth_key` is not exactly 16 bytes.
    """
    if len(bluetooth_key) != 16:  # ruff:ignore[magic-value-comparison]
        msg = (
            "encrypt_mqtt_body: bluetoothKey must be "
            f"16 bytes, got {len(bluetooth_key)}"
        )
        raise ValueError(
            msg,
        )
    plaintext = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8",
    )
    ciphertext = _aes_cbc_encrypt(plaintext, bluetooth_key, bluetooth_key)
    return base64.b64encode(ciphertext).decode("ascii")


def generate_login_aes_key(random_source: RandomBytesSource = os.urandom) -> bytes:
    """Return the app-compatible Layer A AES key bytes for one login request."""
    seed = random_source(LOGIN_AES_SEED_LEN)
    if len(seed) != LOGIN_AES_SEED_LEN:
        msg = f"Layer A login AES seed must be 16 bytes, got {len(seed)}"
        raise ValueError(
            msg,
        )
    return base64.b64encode(seed)


@functools.lru_cache(maxsize=4)
def _get_rsa_public_key(public_key_b64: str) -> rsa.RSAPublicKey:
    der_bytes = base64.b64decode(public_key_b64)
    public_key = load_der_public_key(der_bytes)
    if not isinstance(public_key, rsa.RSAPublicKey):
        msg = (
            f"Jackery login expects an RSA public key, got {type(public_key).__name__}"
        )
        raise TypeError(msg)
    return public_key


def _rsa_pkcs1v15_encrypt(data: bytes, public_key_b64: str) -> bytes:
    """Encrypt `data` using RSA PKCS#1 v1.5 with a base64-encoded DER RSA public key.

    Parameters:
        data (bytes): Plaintext bytes to encrypt.
        public_key_b64 (str): Base64-encoded DER representation of an RSA public key.

    Returns:
        bytes: Ciphertext produced by RSA PKCS#1 v1.5 encryption of `data`.

    Raises:
        TypeError: If the decoded public key is not an RSA public key.
    """
    public_key = _get_rsa_public_key(public_key_b64)
    return public_key.encrypt(data, asym_padding.PKCS1v15())


def _generate_udid(seed: str) -> str:
    """Derive the deterministic app-style MQTT identifier for an account."""
    # MD5 is used solely for non-security UUIDv3 generation (protocol compatibility)
    md5_digest = hashlib.md5(seed.encode("utf-8"), usedforsecurity=False).digest()
    u = uuid.UUID(bytes=md5_digest, version=3)
    return MQTT_MAC_ID_PREFIX + str(u).replace("-", "")


aes_cbc_encrypt = _aes_cbc_encrypt
aes_ecb_encrypt = _aes_ecb_encrypt
generate_udid = _generate_udid
rsa_pkcs1v15_encrypt = _rsa_pkcs1v15_encrypt


__all__ = [
    "LOGIN_AES_KEY_LEN",
    "LOGIN_AES_SEED_LEN",
    "JackeryApi",
    "JackeryApiError",
    "JackeryAuthError",
    "JackeryError",
    "RandomBytesSource",
    "_aes_cbc_encrypt",
    "_aes_ecb_encrypt",
    "_generate_udid",
    "_rsa_pkcs1v15_encrypt",
    "aes_cbc_encrypt",
    "aes_ecb_encrypt",
    "build_login_crypto_fields",
    "encrypt_mqtt_body",
    "generate_login_aes_key",
    "generate_udid",
    "rsa_pkcs1v15_encrypt",
]

type JsonRequestAttempt = Callable[[], Awaitable[tuple[int, object]]]
type HttpRequestKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class _AuthFailureRecovery:
    """Inputs required for one bounded authentication recovery attempt."""

    method: str
    path: str
    request: JsonRequestAttempt
    token_used: str
    status: int
    data: object
    retry_transport_once: bool = False
    debug_request_body: dict[str, Any] | None = None
    debug_request_params: dict[str, Any] | None = None
    debug_request_tokens: set[str] | None = None


@dataclass(frozen=True, slots=True)
class DevicePeriodQuery:
    """Date range and optional dimensions for an app chart request."""

    date_type: str = DATE_TYPE_DAY
    begin_date: str | None = None
    end_date: str | None = None
    system_id: str | int | None = None
    stat_type: int | None = None

    @classmethod
    def from_kwargs(
        cls,
        values: Mapping[str, str],
        *,
        system_id: str | int | None = None,
        stat_type: int | None = None,
    ) -> DevicePeriodQuery:
        """Build a typed query from existing trend keyword mappings."""
        return cls(
            date_type=values.get("date_type", DATE_TYPE_DAY),
            begin_date=values.get("begin_date"),
            end_date=values.get("end_date"),
            system_id=system_id,
            stat_type=stat_type,
        )


_DEFAULT_DEVICE_PERIOD_QUERY = DevicePeriodQuery()


class HttpProfile(StrEnum):
    """Internal request profiles; both always use HA's shared session."""

    DEFAULT = "default"
    FAST = "fast"


@dataclass(frozen=True, slots=True)
class HttpTransportPolicy:
    """Central HTTP resource and media-type policy."""

    total_timeout: float
    connect_timeout: float
    dns_timeout: float
    max_payload_bytes: int
    diagnostic_bytes: int

    def timeout(self, override: float | None = None) -> aiohttp.ClientTimeout:
        """Return a bounded aiohttp timeout for one request."""
        total = override or self.total_timeout
        return aiohttp.ClientTimeout(
            total=total,
            connect=min(self.connect_timeout, total),
            sock_connect=min(self.dns_timeout, self.connect_timeout, total),
        )


_HTTP_POLICY: Final = HttpTransportPolicy(
    total_timeout=REQUEST_TIMEOUT_SEC,
    connect_timeout=HTTP_CONNECT_TIMEOUT_SEC,
    dns_timeout=HTTP_DNS_TIMEOUT_SEC,
    max_payload_bytes=1_048_576,
    diagnostic_bytes=min(HTTP_RAW_TEXT_LIMIT, 4_096),
)
_FAST_HTTP_POLICY: Final = HttpTransportPolicy(
    total_timeout=10.0,
    connect_timeout=HTTP_CONNECT_TIMEOUT_SEC,
    dns_timeout=HTTP_DNS_TIMEOUT_SEC,
    max_payload_bytes=131_072,
    diagnostic_bytes=min(HTTP_RAW_TEXT_LIMIT, 2_048),
)
_JSON_MEDIA_TYPES: Final = frozenset({"application/json", "text/json"})
_SENSITIVE_KEY_PARTS: Final = (
    "authorization",
    "cookie",
    "jwt",
    "password",
    "secret",
    "seed",
    "token",
)


def _firmware_url_parts(url: str) -> SplitResult:
    """Validate the shape of a manufacturer-provided HTTPS firmware URL."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        _ = parsed.port
    except ValueError:
        msg = "Invalid BLE firmware URL"
        raise ValueError(msg) from None
    if (
        parsed.scheme != "https"  # ruff: ignore[too-many-boolean-expressions]
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or host.lower().rstrip(".") in {"localhost", "localhost.localdomain"}
        or host.lower().rstrip(".").endswith(".localhost")
        or host.lower().rstrip(".").endswith(".local")
    ):
        msg = "Invalid BLE firmware URL"
        raise ValueError(msg)
    return parsed


async def _lookup_host_addresses(
    session: aiohttp.ClientSession, host: str
) -> list[IPv4Address | IPv6Address]:
    """Resolve candidate IP objects for a firmware download hostname."""
    connector = getattr(session, "connector", None)
    resolve_host = getattr(connector, "async_resolve_host", None)
    if callable(resolve_host):
        resolved = await resolve_host(host, 443)
        return [ip_address(item["host"]) for item in resolved]
    loop = asyncio.get_running_loop()
    resolved = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [ip_address(item[4][0]) for item in resolved]


async def _firmware_public_address(
    session: aiohttp.ClientSession, host: str
) -> IPv4Address | IPv6Address:
    """Resolve once and return a verified public address for the actual request."""
    try:
        address = ip_address(host)
    except ValueError:
        try:
            address = ip_address(socket.inet_aton(host))
        except OSError:
            try:  # ruff: ignore[too-many-statements-in-try-clause]
                try:
                    addresses = await _lookup_host_addresses(session, host)
                except socket.gaierror as err:
                    if err.errno != socket.EAI_AGAIN:
                        raise
                    # DNS can fail transiently while HA networking starts or
                    # reconnects. Retry only this explicitly temporary result.
                    await asyncio.sleep(0.25)
                    addresses = await _lookup_host_addresses(session, host)
            except (OSError, ValueError, KeyError, TypeError, IndexError) as err:
                errno = getattr(err, "errno", None)
                reason = type(err).__name__
                if isinstance(errno, int) and not isinstance(errno, bool):
                    reason = f"{reason}, errno={errno}"
                msg = f"BLE firmware host resolution failed ({reason})"
                raise JackeryApiError(msg) from err
            if not addresses or any(not item.is_global for item in addresses):
                msg = "BLE firmware host resolved to a non-public address"
                raise JackeryApiError(msg) from None
            address = addresses[0]
    if not address.is_global:
        msg = "BLE firmware host is not public"
        raise JackeryApiError(msg)
    return address


def build_login_crypto_fields(
    login_bean: dict[str, Any],
    *,
    aes_key: bytes | None = None,
    random_source: RandomBytesSource = os.urandom,
) -> dict[str, str]:
    """Build Jackery Layer A login form fields with an injectable AES key.

    Production calls omit ``aes_key`` so each login uses the app behavior from
    ``source-of-truth/jackery_auth.py``: 16 random bytes are Base64-encoded,
    then those ASCII bytes are used as the AES key and RSA-wrapped. Tests may
    inject ``aes_key`` or ``random_source`` for golden vectors.
    """
    login_aes_key = (
        aes_key if aes_key is not None else generate_login_aes_key(random_source)
    )
    if len(login_aes_key) != LOGIN_AES_KEY_LEN:
        msg = f"Layer A login AES key must be 24 bytes, got {len(login_aes_key)}"
        raise ValueError(
            msg,
        )
    plaintext = json.dumps(
        login_bean,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return {
        "aesEncryptData": base64.b64encode(
            _aes_ecb_encrypt(plaintext, login_aes_key),
        ).decode("ascii"),
        "rsaForAesKey": base64.b64encode(
            _rsa_pkcs1v15_encrypt(login_aes_key, RSA_PUBLIC_KEY_B64),
        ).decode("ascii"),
    }


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class _PropertyRequestContext:
    owner: str
    generation: int
    task: asyncio.Task[Any] | None
    active: bool = True


class _RawHttpResponse(dict[str, Any]):  # ruff: ignore[subclass-builtin] - dict API compatibility
    """Bind an HTTP response to its request-owned original envelope."""

    def __init__(
        self,
        payload: dict[str, Any],
        original: dict[str, Any],
        projection: object,
        property_snapshot: dict[str, Any] | None,
    ) -> None:
        super().__init__(payload)
        self.original = original
        self.projection = projection
        self.property_snapshot = property_snapshot


class _RawPropertyResponse(dict[str, Any]):  # ruff: ignore[subclass-builtin] - dict API compatibility
    """Bind the decoded response to its private debug snapshot."""

    def __init__(
        self,
        payload: dict[str, Any],
        original: dict[str, Any],
        received_at_monotonic: float,
    ) -> None:
        super().__init__(payload)
        self.original = original
        self.received_at_monotonic = received_at_monotonic


class _PropertyResponse(dict[str, Any]):  # ruff: ignore[subclass-builtin] - dict API compatibility
    """Bind the property projection to its request's original envelope."""

    def __init__(
        self,
        payload: dict[str, Any],
        original: dict[str, Any],
        request_generation: int,
        received_at_monotonic: float,
    ) -> None:
        super().__init__(payload)
        self._original = original
        self.request_generation = request_generation
        self.received_at_monotonic = received_at_monotonic

    @property
    def original_payload(self) -> dict[str, Any]:
        """An independent copy of the received envelope."""
        return deepcopy(self._original)


class _OwnedHttpResponse(dict[str, Any]):  # ruff: ignore[subclass-builtin] - dict API compatibility
    """Keep an HTTP projection bound to its received envelope."""

    def __init__(self, payload: dict[str, Any], original: dict[str, Any]) -> None:
        super().__init__(payload)
        self._original = original

    @property
    def original_payload(self) -> dict[str, Any]:
        """An independent copy of the received envelope."""
        return deepcopy(self._original)


class _BatteryPackRows(list[dict[str, Any]]):  # ruff: ignore[subclass-builtin] - list API compatibility
    """Keep a pack-list projection bound to its original HTTP response."""

    def __init__(
        self,
        rows: list[dict[str, Any]],
        original_payload: dict[str, Any],
        request_generation: int,
    ) -> None:
        super().__init__(rows)
        self.original_payload = original_payload
        self.request_generation = request_generation
        self.received_at_monotonic = time.monotonic()


class JackeryApi:  # ruff: ignore[too-many-public-methods] - one documented facade mirrors the app API
    """Async client for the Jackery SolarVault cloud."""

    def __init__(  # ruff: ignore[too-many-parameters, too-many-positional-parameters]  # one client owns the full cloud credential set
        self,
        session: aiohttp.ClientSession,
        account: str,
        password: str,
        mqtt_mac_id: str | None = None,
        region_code: str | None = None,
        ca_path: str | None = None,
    ) -> None:
        """Initialise the entity from the coordinator and description."""
        self._session = session
        self._account = account
        self._password = password
        self.dev_mode_entry: object | None = None
        self._region_code = (region_code or "").strip().upper() or None
        self._mqtt_mac_id_configured = mqtt_mac_id
        self._mqtt_mac_id_source = "generated"
        self._token: str | None = None
        self._lock = asyncio.Lock()
        self._mqtt_user_id: str | None = None
        self._mqtt_seed_b64: str | None = None
        self._mqtt_mac_id: str | None = None

        # Diagnostics buffers
        self.last_login_response: dict[str, Any] | None = None
        self.last_system_list_response: dict[str, Any] | None = None
        self.last_legacy_device_list_response: dict[str, Any] | None = None
        self.last_property_responses: dict[str, dict[str, Any]] = {}
        self._property_request_context: ContextVar[_PropertyRequestContext | None] = (
            ContextVar("jackery_property_request", default=None)
        )
        self.last_alarm_response: dict[str, Any] | None = None
        self.last_statistic_response: dict[str, Any] | None = None
        self.last_price_response: dict[str, Any] | None = None
        self.last_price_sources_response: dict[str, Any] | None = None
        self.last_price_history_config_response: dict[str, Any] | None = None
        self.last_device_statistic_responses: dict[str, dict[str, Any]] = {}
        self.last_device_period_stat_responses: dict[str, dict[str, Any]] = {}
        self.last_payload_responses: dict[str, dict[str, Any]] = {}
        self.last_interrupted_http_responses: dict[str, dict[str, Any]] = {}
        self._owned_http_response_sequence = 0
        self._http_capture_sequence = 0
        self._http_capture_latest: dict[str, int] = {}
        self.last_battery_pack_responses: dict[str, dict[str, Any]] = {}
        self.last_ota_responses: dict[str, dict[str, Any]] = {}
        self.last_location_responses: dict[str, dict[str, Any]] = {}
        self.payload_debug_callback: (
            Callable[
                [dict[str, Any] | Callable[[], dict[str, Any]]],
                Awaitable[None] | None,
            ]
            | None
        ) = None
        self.payload_debug_capture_policy: Callable[[], tuple[bool, bool]] | None = None
        self.auth_rejection_callback: (
            Callable[[int, object], Awaitable[None] | None] | None
        ) = None
        # Transport counters for diagnostic sensors (reset on HA restart).
        self._requests_total = 0
        self._requests_failed = 0
        self._timeouts_total = 0
        self._auth_retries = 0
        # Monotonic timestamp of the last automatic re-login (loop protection).
        self._last_auto_relogin_monotonic: float | None = None

    @property
    def region_code(self) -> str | None:
        """The configured or learned region/country code (or None)."""
        return self._region_code

    def _maybe_learn_region_code(self, systems: list[dict[str, Any]]) -> None:
        """Learn region code from system metadata when not configured manually."""
        if self._region_code:
            return
        for item in systems:
            country = str(item.get(FIELD_COUNTRY_CODE) or "").strip().upper()
            if not country:
                continue
            self._region_code = country
            _LOGGER.debug(
                "Jackery: inferred regionCode=%s from /v1/device/system/list",
                country,
            )
            return

    # --- headers ------------------------------------------------------------
    def _headers(self, *, with_token: bool = False) -> dict[str, str]:
        """Builds HTTP headers emulating the Android client for API requests.

        Parameters:
            with_token (bool): If True and the client has an authentication
                token, include the auth token header.

        Returns:
            headers (dict[str, str]): Mapping of HTTP header names to values.
                Includes the auth token header when `with_token` is True and a
                token is present.
        """
        h = {
            "accept-encoding": "gzip",
            "accept-language": "de-DE",
            "app_version": APP_VERSION,
            "app_version_code": APP_VERSION_CODE,
            "connection": "Keep-Alive",
            "host": "iot.jackeryapp.com",
            FIELD_MODEL: DEVICE_MODEL_HEADER,
            "network": "wifi",
            "platform": PLATFORM_HEADER,
            "sys_version": SYS_VERSION,
            "user-agent": USER_AGENT,
        }
        if with_token and self._token:
            h[FIELD_TOKEN] = self._token
        return h

    @staticmethod
    def _policy(profile: HttpProfile = HttpProfile.DEFAULT) -> HttpTransportPolicy:
        """Resolve an internal profile without creating another session."""
        return _FAST_HTTP_POLICY if profile is HttpProfile.FAST else _HTTP_POLICY

    @staticmethod
    def _response_media_type(resp: aiohttp.ClientResponse) -> str:
        """Return the normalized response media type."""
        content_type: object = resp.headers.get(HTTP_HEADER_CONTENT_TYPE, "")
        if not isinstance(content_type, str):  # lightweight protocol test doubles
            content_type = getattr(resp, "content_type", "")
        if not isinstance(content_type, str):
            content_type = "application/json"
        return content_type.partition(";")[0].strip().lower()

    @staticmethod
    async def _read_limited_bytes(resp: aiohttp.ClientResponse, *, limit: int) -> bytes:
        """Enforce the separate hard size limit used for firmware and binary reads."""
        declared = resp.content_length
        if declared is not None and declared > limit:
            raise JackeryApiError.payload_too_large(limit)
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.content.iter_chunked(min(65_536, limit + 1)):
            size += len(chunk)
            if size > limit:
                raise JackeryApiError.payload_too_large(limit)
            chunks.append(chunk)
        return b"".join(chunks)

    @classmethod
    async def _decode_json_response(
        cls,
        resp: aiohttp.ClientResponse,
        *,
        policy: HttpTransportPolicy = _HTTP_POLICY,
    ) -> object:
        """Decode a complete JSON response with a JSON media type."""
        media_type = cls._response_media_type(resp)
        response_content: object = resp.content
        if not media_type and not isinstance(response_content, aiohttp.StreamReader):
            media_type = "application/json"  # lightweight protocol test doubles
        if media_type not in _JSON_MEDIA_TYPES and not media_type.endswith("+json"):
            raise JackeryApiError.unexpected_content_type(media_type)
        if not isinstance(response_content, aiohttp.StreamReader):
            try:
                return await resp.json(content_type=None)
            except (
                aiohttp.ContentTypeError,
                json.JSONDecodeError,
                UnicodeDecodeError,
                ValueError,
            ) as err:
                raise JackeryApiError.invalid_json() from err
        # JSON telemetry has no artificial byte cutoff. Large responses spill
        # to a temporary file instead of keeping a second list of all chunks.
        # The policy's former limit is only the in-memory spool threshold.
        try:
            with tempfile.SpooledTemporaryFile(
                mode="w+b", max_size=policy.max_payload_bytes
            ) as spool:
                async for chunk in resp.content.iter_chunked(65_536):
                    spool.write(chunk)
                spool.seek(0)
                return await asyncio.to_thread(json.load, spool)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as err:
            raise JackeryApiError.invalid_json() from err

    @classmethod
    async def _decode_authenticated_json_attempt(
        cls,
        resp: aiohttp.ClientResponse,
        *,
        policy: HttpTransportPolicy = _HTTP_POLICY,
    ) -> tuple[int, object]:
        """Decode JSON while preserving an authoritative non-200 status.

        Upstream gateways and auth proxies may return HTML or malformed JSON.
        Their HTTP status still owns classification; only an invalid HTTP-200
        body is a payload error.
        """
        status = resp.status
        try:
            body = await cls._decode_json_response(resp, policy=policy)
        except JackeryApiError:
            if status == HTTPStatus.OK:
                raise
            body = {}
        return status, body

    # --- auth ---------------------------------------------------------------
    @staticmethod
    def _normalize_mqtt_mac_id(value: str) -> str:
        """Normalize and validate an app-style MQTT MAC identifier.

        Parameters:
            value (str): The input MAC identifier string to normalize.

        Returns:
            str: The normalized MAC identifier (lowercase, stripped).

        Raises:
            JackeryAuthError: If the normalized value does not match 33
                lowercase hexadecimal characters.
        """
        mac_id = value.strip().lower()
        # App values are 33 hex chars (prefix 2/9 + 32-char UUID-no-dash).
        if not re.fullmatch(r"[0-9a-f]{33}", mac_id):
            msg = (
                "Invalid mqtt_mac_id format. Expected 33 lowercase hex chars "
                "(example: 271c55f5731fa3d9ba1fe131e088946e0)."
            )
            raise JackeryAuthError(msg)
        return mac_id

    def _resolve_login_mac_id(self) -> str:
        """Resolve the MAC identifier used for login and MQTT username derivation.

        If a configured MQTT MAC ID is present and valid, that value is returned and
        `self._mqtt_mac_id_source` is set to `"configured"`. If the configured value is
        invalid, a deterministic MAC ID derived from the account is returned and
        `self._mqtt_mac_id_source` is set to `"generated_fallback_invalid_config"`.
        If no configured value is provided, a deterministic MAC ID derived from the
        account is returned and `self._mqtt_mac_id_source` is set to `"generated"`.

        Returns:
            str: The resolved MAC ID string.
        """
        configured = self._mqtt_mac_id_configured
        if configured:
            try:
                mac_id = self._normalize_mqtt_mac_id(configured)
            except JackeryAuthError as err:
                _LOGGER.warning(
                    "Ignoring invalid configured mqtt_mac_id (%s); "
                    "falling back to generated value",
                    err,
                )
                self._mqtt_mac_id_source = "generated_fallback_invalid_config"
            else:
                self._mqtt_mac_id_source = "configured"
                return mac_id
        # Fallback for headless environments without Android ID access.
        self._mqtt_mac_id_source = "generated"
        return _generate_udid(self._account)

    async def _post_login_request(
        self,
        url: str,
        form_body: dict[str, str],
        headers: dict[str, str],
    ) -> object:
        """POST the encrypted login form and return the decoded JSON response.

        Parameters:
            url (str): Fully-qualified login endpoint URL.
            form_body (dict[str, str]): Form-urlencoded login fields.
            headers (dict[str, str]): Request headers.

        Returns:
            Any: The decoded JSON response body.

        Raises:
            JackeryApiError: On non-OK HTTP status, invalid JSON, or transport failure.
        """
        self._requests_total += 1
        try:
            async with self._session.post(
                url,
                data=form_body,
                headers=headers,
                timeout=_HTTP_POLICY.timeout(LOGIN_TIMEOUT_SEC),
            ) as resp:
                return await self._decode_login_response(resp)
        except (TimeoutError, aiohttp.ClientError) as err:
            self._requests_failed += 1
            if isinstance(err, TimeoutError):
                self._timeouts_total += 1
            detail, allow_raw_cause = await self._safe_http_transport_error_text(
                err,
                path=LOGIN_PATH,
                token_used="",
                request_body=None,
                request_params=None,
            )
            msg = f"Login request failed: {type(err).__name__}: {detail}"
            if not allow_raw_cause and (
                detail != (str(err) or "(no message)")
                or err.__cause__ is not None
                or (err.__context__ is not None and not err.__suppress_context__)
            ):
                raise JackeryApiError(msg) from None
            raise JackeryApiError(msg) from err
        except JackeryApiError:
            self._requests_failed += 1
            raise

    @classmethod
    async def _decode_login_response(
        cls,
        resp: aiohttp.ClientResponse,
    ) -> Any:  # ruff:ignore[any-type]  # decoded JSON is arbitrary; callers use dict .get accessors
        """Validate the login HTTP response and return its decoded JSON body.

        Parameters:
            resp (aiohttp.ClientResponse): The open login response.

        Returns:
            Any: The decoded JSON response body.

        Raises:
            JackeryAuthError: When the login endpoint rejects authorization.
            JackeryApiError: On other non-OK HTTP statuses or invalid JSON.
        """
        if resp.status in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
            msg = f"Login HTTP {resp.status}"
            raise JackeryAuthError(msg)
        if resp.status != HTTPStatus.OK:
            msg = f"Login HTTP {resp.status}"
            raise JackeryApiError(msg)
        try:
            return await resp.json(content_type=None)
        except (
            aiohttp.ContentTypeError,
            json.JSONDecodeError,
            UnicodeDecodeError,
            ValueError,
        ) as err:
            raise JackeryApiError.invalid_login_json() from err

    async def async_login(self) -> str:  # ruff: ignore[too-many-locals] - auth context
        """Perform the app-compatible encrypted HTTP login."""
        mac_id = self._resolve_login_mac_id()
        login_bean = {
            FIELD_ACCOUNT: self._account,
            FIELD_LOGIN_TYPE: 2,
            FIELD_MAC_ID: mac_id,
            FIELD_PASSWORD: self._password,
            FIELD_REGISTER_APP_ID: REGISTER_APP_ID,
        }
        if self._region_code:
            login_bean[FIELD_REGION_CODE] = self._region_code

        url = f"{BASE_URL}{LOGIN_PATH}"

        # The Android app sends login params as form-urlencoded body, not as
        # query string. This matches the captured traffic byte-for-byte.
        headers = self._headers()
        headers[HTTP_HEADER_CONTENT_TYPE] = HTTP_CONTENT_TYPE_FORM
        form_body = build_login_crypto_fields(login_bean)
        data = await self._post_login_request(url, form_body, headers)
        if not isinstance(data, dict):
            self._requests_failed += 1
            msg = f"Login returned {type(data).__name__} instead of object"
            raise JackeryApiError(msg)

        # Keep the received evidence internally; redact only the selected export.
        self.last_login_response = deepcopy(data)
        debug_response = self.last_login_response
        debug_body = {"form_fields": sorted(form_body)}
        debug_sources = ({FIELD_PASSWORD: self._password, "secret": self._account},)
        await self._emit_payload_debug(
            lambda: self._http_payload_debug(
                request=(HTTP_METHOD_POST, LOGIN_PATH),
                body=debug_body,
                status=200,
                response=debug_response,
                sensitive_sources=debug_sources,
            )
        )

        if self._extract_code(data) != CODE_OK:
            self._requests_failed += 1
            raw_mode = jackery_dev_mode_enabled(getattr(self, "dev_mode_entry", None))
            safe_response = await asyncio.to_thread(
                redacted_json_safe_payload,
                debug_response,
                sensitive_sources=debug_sources,
                unredacted=raw_mode,
            )
            if raw_mode and not jackery_dev_mode_enabled(
                getattr(self, "dev_mode_entry", None)
            ):
                safe_response = await asyncio.to_thread(
                    redacted_json_safe_payload,
                    debug_response,
                    sensitive_sources=debug_sources,
                    unredacted=False,
                )
            safe_message = (
                safe_response.get(FIELD_MSG)
                if isinstance(safe_response, dict)
                else None
            )
            msg = f"Login rejected (code={data.get(FIELD_CODE)}, msg={safe_message})"
            raise JackeryAuthError(msg)

        token = data.get(FIELD_TOKEN) or ""
        if not isinstance(token, str) or not token:
            self._requests_failed += 1
            msg = "Login succeeded but no token returned"
            raise JackeryAuthError(msg)
        try:
            token = credential_text(token, field="token", max_length=MAX_TOKEN_LENGTH)
        except vol.Invalid as err:
            self._requests_failed += 1
            raise JackeryAuthError.invalid_token() from err

        raw_payload = data.get(FIELD_DATA)
        if raw_payload is not None and not isinstance(raw_payload, dict):
            self._requests_failed += 1
            msg = f"Login returned data {type(raw_payload).__name__} instead of object"
            raise JackeryApiError(msg)
        payload = raw_payload or {}

        self._token = token
        payload = data.get(FIELD_DATA) or {}
        self._mqtt_user_id = str(payload.get(FIELD_USER_ID) or "") or None
        mqtt_seed = payload.get(FIELD_MQTT_PASSWORD) or None
        self._mqtt_seed_b64 = mqtt_seed if isinstance(mqtt_seed, str) else None
        self._mqtt_mac_id = mac_id
        return token

    async def async_get_mqtt_credentials(self) -> dict[str, str] | None:
        """Return cached MQTT credentials without login or auth side effects."""
        return self._derive_mqtt_credentials()

    async def async_get_generated_jwt(self) -> dict[str, Any]:
        """Return the App-generated JWT payload for the authenticated account.

        The App 2.4.0 reference defines ``auth/generatedJwt`` as an
        authenticated fieldless GET. This stays a low-level client method and
        is deliberately not exposed as an entity or service because the
        returned ``jwt`` value is credential material.
        """
        data = await self._get_json(GENERATED_JWT_PATH)
        return self._payload_dict(data, GENERATED_JWT_PATH)

    def get_cached_mqtt_credentials(self) -> dict[str, str] | None:
        """Return already-derived MQTT credentials without any login.

        The credential accessor for MQTT transport paths (cloud + local).
        Reads only the session cached by the HTTP login and returns None
        when no usable session is present — the caller MUST treat that as
        "not ready yet, back off", never as an auth failure. NEVER triggers
        login or token refresh (owner invariant 2026-07-05).

        Returns:
            The MQTT credential dict, or None when no session is cached.
        """
        return self._derive_mqtt_credentials()

    def _derive_mqtt_credentials(self) -> dict[str, str] | None:
        """Derive MQTT credentials from the cached login session, or None.

        Pure and cache-only: reads the MQTT session fields captured at the
        last HTTP login (userId/seed/macId) and computes the app-compatible
        client id, username and AES-CBC password. Returns None when those
        fields are absent or unusable. Performs NO login and raises NO auth
        error — the sole login/auth path is the HTTP/API client, never a
        MQTT/BLE transport (owner invariant 2026-07-05).

        Runtime-verified app algorithm from MQTT_PROTOCOL.md::

            clientId = f"{userId}@APP"
            username = f"{userId}@{macId}"
            seed = base64_decode(mqttPassWord)  # 32 bytes
            key = seed  # AES-256 key
            iv = seed[:16]
            password = base64(AES - 256 - CBC - PKCS5(username_utf8, key, iv))
        """
        if not self._mqtt_user_id or not self._mqtt_seed_b64 or not self._mqtt_mac_id:
            return None
        try:
            seed = base64.b64decode(self._mqtt_seed_b64, validate=True)
        except (binascii.Error, ValueError) as _ignored:
            return None

        if len(seed) != _MQTT_SEED_LEN:
            return None

        client_id = (
            f"{self._mqtt_user_id}{MQTT_USERNAME_SEPARATOR}{MQTT_CLIENT_ID_SUFFIX}"
        )
        username = f"{self._mqtt_user_id}{MQTT_USERNAME_SEPARATOR}{self._mqtt_mac_id}"
        encrypted = _aes_cbc_encrypt(
            username.encode("utf-8"),
            key=seed,
            iv=seed[:16],
        )
        password = base64.b64encode(encrypted).decode("ascii")
        return {
            MQTT_CREDENTIAL_CLIENT_ID: client_id,
            MQTT_CREDENTIAL_USERNAME: username,
            MQTT_CREDENTIAL_PASSWORD: password,
            MQTT_CREDENTIAL_USER_ID: self._mqtt_user_id,
        }

    @property
    def mqtt_fingerprint(self) -> str | None:
        """Opaque digest that changes whenever the MQTT session rotates."""
        if not self._mqtt_user_id or not self._mqtt_mac_id or not self._mqtt_seed_b64:
            return None
        return credential_fingerprint({
            "user_id": self._mqtt_user_id,
            "mac_id": self._mqtt_mac_id,
            "seed": self._mqtt_seed_b64,
        })

    def invalidate_mqtt_session_for_http_refresh(self) -> None:
        """Drop stale MQTT seed material so the HTTP owner refreshes it.

        Cloud-MQTT authentication rejections prove that the cached
        ``mqttPassWord`` tuple is no longer broker-accepted, but Layer 5 must
        not perform login.  Clearing the HTTP token and MQTT seed makes the
        next normal HTTP request run :meth:`async_login`, which is the
        authoritative path that returns fresh MQTT credentials.
        """
        self._token = None
        self._mqtt_seed_b64 = None

    @property
    def mqtt_mac_id_source(self) -> str:
        """Source identifier for the current MQTT MAC ID (login vs cached)."""
        return self._mqtt_mac_id_source

    @property
    def mqtt_mac_id(self) -> str | None:
        """MAC ID assigned to this MQTT session by login."""
        return self._mqtt_mac_id

    async def _ensure_token(self) -> str:
        """Return a token, logging in once under the API lock when needed."""
        if self._token is None:
            async with self._lock:
                if self._token is None:
                    await self.async_login()
        if self._token is None:
            msg = "Login succeeded without returning a token"
            raise JackeryAuthError(msg)
        return self._token

    @staticmethod
    def _extract_code(data: object) -> int | None:
        """Extracts the backend numeric `code` value from a parsed API response.

        Parameters:
            data (object): Parsed JSON response (expected dict) or any other value.

        Returns:
            int | None: The `code` parsed as an integer when present as an integer or a
            numeric string, `None` otherwise.
        """
        if not isinstance(data, dict):
            return None
        value = first_nonblank_int(data.get(FIELD_CODE))
        return int(value) if value is not None else None

    def is_token_expired_response(
        self,
        status: int,
        data: object,
    ) -> bool:
        """Detect token-expired responses across backend variants."""
        if not isinstance(data, dict):
            return False
        code = self._extract_code(data)
        if code in {CODE_SESSION_REPLACED, CODE_TOKEN_EXPIRED}:
            return True
        msg = str(data.get(FIELD_MSG) or "").lower()
        return "token expires" in msg or "token expired" in msg

    @staticmethod
    def _response_has_auth_failure_text(data: object) -> bool:
        """Return True when a backend error payload looks authorization-related."""
        if not isinstance(data, dict):
            return False
        parts = [
            data.get(FIELD_MSG),
            data.get("message"),
            data.get("error"),
            data.get(FIELD_RAW_TEXT),
        ]
        text = " ".join(str(part) for part in parts if part not in {None, ""}).lower()
        if not text:
            return False
        return any(
            marker in text
            for marker in (
                "unauthorized",
                "unauthorised",
                "not authorized",
                "not authorised",
                "forbidden",
                "invalid token",
                "token invalid",
                "token expires",
                "token expired",
                "login",
                "log in",
                "please login",
                "please log in",
                "auth",
                "authentication",
                "authorization",
                "credential",
            )
        )

    def _is_auth_failure_response(self, status: int, data: object) -> bool:
        """Classify HTTP/API authorization failures for HA reauth handling."""
        if status in {401, 403}:
            return True
        if self.is_token_expired_response(status, data):
            return True
        if status != HTTPStatus.OK:
            return self._response_has_auth_failure_text(data)
        return False

    @staticmethod
    def _auth_failure_message(method: str, path: str, status: int, data: object) -> str:
        """Build a compact auth-failure message without exposing secrets."""
        if isinstance(data, dict):
            code = data.get(FIELD_CODE)
            msg = data.get(FIELD_MSG) or data.get("message") or data.get("error")
        else:
            code = None
            msg = data
        return (
            f"{method} {path} authorization failed: HTTP {status} code={code} msg={msg}"
        )

    def _auto_relogin_allowed(self) -> bool:
        """Return True when the automatic re-login cooldown has elapsed."""
        last = self._last_auto_relogin_monotonic
        if last is None:
            return True
        return bool((time.monotonic() - last) >= AUTH_AUTO_RELOGIN_COOLDOWN_SEC)

    def _note_auto_relogin(self) -> None:
        """Record an automatic re-login for cooldown tracking and diagnostics."""
        self._auth_retries += 1
        self._last_auto_relogin_monotonic = time.monotonic()

    def _http_sensitive_sources(
        self, token_used: str | None, request_tokens: set[str] | None = None
    ) -> tuple[object, ...]:
        """Capture this HTTP request's credentials for nonserializing redaction."""
        tokens = set(request_tokens or ())
        if token_used:
            tokens.add(token_used)
        if self._token:
            tokens.add(self._token)
        return (
            {FIELD_TOKEN: tuple(sorted(tokens))},
            {
                FIELD_PASSWORD: self._password,
                FIELD_MQTT_PASSWORD: self._mqtt_seed_b64,
                "secret": self._account,
            },
        )

    async def _safe_http_transport_error_text(  # ruff: ignore[too-many-parameters] - request context
        self,
        error: Exception,
        *,
        path: str,
        token_used: str,
        request_body: dict[str, Any] | None,
        request_params: dict[str, Any] | None,
        request_tokens: set[str] | None = None,
    ) -> tuple[str, bool]:
        """Protect echoed request secrets while retaining transport error context."""
        event = {
            "kind": "http",
            "path": path,
            "params": request_params or {},
            "request_body": request_body or {},
            "response": {"msg": str(error) or "(no message)"},
        }
        sources = self._http_sensitive_sources(token_used, request_tokens)
        raw_mode = jackery_dev_mode_enabled(getattr(self, "dev_mode_entry", None))
        safe = await asyncio.to_thread(
            redacted_json_safe_payload,
            event,
            sensitive_sources=sources,
            unredacted=raw_mode,
        )
        if raw_mode and not jackery_dev_mode_enabled(
            getattr(self, "dev_mode_entry", None)
        ):
            safe = await asyncio.to_thread(
                redacted_json_safe_payload,
                event,
                sensitive_sources=sources,
                unredacted=False,
            )
        allow_raw_cause = raw_mode and jackery_dev_mode_enabled(
            getattr(self, "dev_mode_entry", None)
        )
        if isinstance(safe, dict) and isinstance(safe.get("response"), dict):
            return redacted_error_text(
                str(safe["response"].get("msg", "(no message)")),
                entry=getattr(self, "dev_mode_entry", None),
            ), allow_raw_cause
        return "(no message)", allow_raw_cause

    async def _relogin_and_retry_request(  # ruff: ignore[too-many-parameters] - retry context
        self,
        method: str,
        path: str,
        request: JsonRequestAttempt,
        token_used: str,
        *,
        retry_transport_once: bool = False,
        debug_request_body: dict[str, Any] | None = None,
        debug_request_params: dict[str, Any] | None = None,
        debug_request_tokens: set[str] | None = None,
    ) -> tuple[int, object] | None:
        """Run exactly one rate-limited full re-login plus request retry.

        Single-session Jackery accounts rotate the HTTP session when another
        client logs in; the backend then rejects the old token with a plain
        HTTP 401 instead of the documented token-expired code (10402). One
        automatic full ``async_login`` plus request retry recovers that case
        without opening an HA reauth flow. A per-client cooldown (max one
        automatic re-login per :data:`AUTH_AUTO_RELOGIN_COOLDOWN_SEC`)
        prevents re-login loops when the credentials are truly rejected. If
        another concurrent HTTP request already replaced ``token_used`` while
        this request waited for the lock, the fresh token is reused without a
        second login or cooldown rejection.

        Returns:
            The retried ``(status, data)`` tuple, or ``None`` when the
            cooldown suppressed the re-login attempt.

        Raises:
            JackeryAuthError: When the full re-login itself is rejected.
            JackeryApiError: When the retried request fails at the transport
                level.
        """
        async with self._lock:
            token_was_refreshed = bool(
                self._token is not None and self._token != token_used
            )
            if not token_was_refreshed:
                if not self._auto_relogin_allowed():
                    _LOGGER.debug(
                        "Jackery %s %s rejected again within the re-login cooldown; "
                        "propagating auth failure",
                        method,
                        path,
                    )
                    return None
                previous_relogin_monotonic = self._last_auto_relogin_monotonic
                self._note_auto_relogin()
                _LOGGER.info(
                    "Jackery session rejected — one automatic re-login for %s %s",
                    method,
                    path,
                )
                self._token = None
                try:
                    await self.async_login()
                except asyncio.CancelledError:
                    self._last_auto_relogin_monotonic = previous_relogin_monotonic
                    raise
        retry_pending = retry_transport_once
        while True:
            self._requests_total += 1
            try:
                return await request()
            except (TimeoutError, aiohttp.ClientError) as err:
                self._requests_failed += 1
                if isinstance(err, TimeoutError):
                    self._timeouts_total += 1
                if retry_pending:
                    retry_pending = False
                    _LOGGER.debug(
                        "Jackery %s %s post-login transport failure; retrying once: %s",
                        method,
                        path,
                        type(err).__name__,
                    )
                    continue
                detail, allow_raw_cause = await self._safe_http_transport_error_text(
                    err,
                    path=path,
                    token_used=token_used,
                    request_body=debug_request_body,
                    request_params=debug_request_params,
                    request_tokens=debug_request_tokens,
                )
                msg = (
                    f"{method} {path} request failed after re-login: "
                    f"{type(err).__name__}: {detail}"
                )
                self._record_operation_error(method, path, err, safe_detail=detail)
                if not allow_raw_cause and (
                    detail != (str(err) or "(no message)")
                    or err.__cause__ is not None
                    or (err.__context__ is not None and not err.__suppress_context__)
                ):
                    raise JackeryApiError(msg) from None
                raise JackeryApiError(msg) from err
            except JackeryApiError:
                self._requests_failed += 1
                raise

    async def _capture_auth_response(
        self,
        recovery: _AuthFailureRecovery,
        status: int,
        data: object,
    ) -> None:
        """Queue one original authorization response before retry or reauth."""
        if self.payload_debug_callback is None:
            return
        response = deepcopy(data)
        sensitive_sources = self._http_sensitive_sources(
            recovery.token_used, recovery.debug_request_tokens
        )
        await self._emit_payload_debug(
            lambda: self._http_payload_debug(
                request=(recovery.method, recovery.path),
                params=recovery.debug_request_params,
                body=recovery.debug_request_body,
                status=status,
                response=response,
                sensitive_sources=sensitive_sources,
            )
        )

    async def _recover_auth_failure_or_raise(
        self,
        recovery: _AuthFailureRecovery,
    ) -> tuple[int, object]:
        """Recover a rejected session once or raise :class:`JackeryAuthError`.

        Called after :meth:`_is_auth_failure_response` classified ``status``/
        ``data`` as an authorization failure. Delegates to
        :meth:`_relogin_and_retry_request` for the single rate-limited
        re-login and re-raises when the retried (or unretried, if the
        cooldown suppressed the attempt) response still fails auth.

        Returns:
            The recovered ``(status, data)`` tuple on success.

        Raises:
            JackeryAuthError: When the rejection persists after the one
                automatic re-login, when the cooldown suppressed it, or when
                the re-login itself is rejected.
            JackeryApiError: When the retried request fails at the transport
                level.
        """
        retried = await self._relogin_and_retry_request(
            recovery.method,
            recovery.path,
            recovery.request,
            recovery.token_used,
            retry_transport_once=recovery.retry_transport_once,
            debug_request_body=recovery.debug_request_body,
            debug_request_params=recovery.debug_request_params,
            debug_request_tokens=recovery.debug_request_tokens,
        )
        status = recovery.status
        data = recovery.data
        if retried is not None:
            status, data = retried
        if self._is_auth_failure_response(status, data):
            if retried is not None:
                self._requests_failed += 1
                await self._capture_auth_response(recovery, status, data)
            await self._emit_auth_rejection(status, data)
            raw_mode = jackery_dev_mode_enabled(getattr(self, "dev_mode_entry", None))
            safe_event = await asyncio.to_thread(
                redacted_json_safe_payload,
                {
                    "kind": "http",
                    "path": recovery.path,
                    "params": recovery.debug_request_params or {},
                    "request_body": recovery.debug_request_body or {},
                    "response": data,
                },
                sensitive_sources=self._http_sensitive_sources(
                    recovery.token_used, recovery.debug_request_tokens
                ),
                unredacted=raw_mode,
            )
            if raw_mode and not jackery_dev_mode_enabled(
                getattr(self, "dev_mode_entry", None)
            ):
                safe_event = await asyncio.to_thread(
                    redacted_json_safe_payload,
                    {
                        "kind": "http",
                        "path": recovery.path,
                        "params": recovery.debug_request_params or {},
                        "request_body": recovery.debug_request_body or {},
                        "response": data,
                    },
                    sensitive_sources=self._http_sensitive_sources(
                        recovery.token_used, recovery.debug_request_tokens
                    ),
                    unredacted=False,
                )
            safe_response = (
                safe_event.get("response") if isinstance(safe_event, dict) else None
            )
            raise JackeryAuthError(
                self._auth_failure_message(
                    recovery.method,
                    recovery.path,
                    status,
                    safe_response,
                ),
            )
        return status, data

    def _record_interrupted_http_response(
        self,
        key: str,
        path: str,
        request: dict[str, Any],
        original_payload: dict[str, Any],
    ) -> None:
        """Retain a bounded ring of cancelled HTTP response envelopes."""
        interrupted = getattr(self, "last_interrupted_http_responses", None)
        if interrupted is None:
            interrupted = self.last_interrupted_http_responses = {}
        interrupted.pop(key, None)
        interrupted[key] = {
            "path": path,
            "request": dict(request),
            "original_payload": original_payload,
        }
        while len(interrupted) > _MAX_INTERRUPTED_HTTP_RESPONSES:
            interrupted.pop(next(iter(interrupted)))

    async def _async_capture_http_response(
        self, data: dict[str, Any], path: str, request: dict[str, Any]
    ) -> _RawHttpResponse:
        """Preserve the request-owned envelope without blocking the event loop."""
        self._http_capture_sequence += 1
        sequence = self._http_capture_sequence
        self._http_capture_latest[path] = sequence

        def copy_response() -> tuple[
            dict[str, Any], dict[str, Any], object, dict[str, Any] | None
        ]:
            payload = data.get(FIELD_DATA)
            projection = deepcopy(payload) if not isinstance(payload, dict) else None
            property_snapshot = deepcopy(data) if path == DEVICE_PROPERTY_PATH else None
            return deepcopy(data), deepcopy(data), projection, property_snapshot

        task = asyncio.create_task(asyncio.to_thread(copy_response))
        cancelled = False
        while not task.done():
            try:
                await asyncio.wait((task,))
            except asyncio.CancelledError:
                cancelled = True
        try:
            original, cached, projection, property_snapshot = task.result()
        except (Exception, asyncio.CancelledError) as err:  # ruff: ignore[catch-exception-or-base-exception] - preserve the received envelope
            _LOGGER.warning(
                "Jackery HTTP snapshot worker failed (%s); using synchronous copy",
                type(err).__name__,
            )
            original, cached, projection, property_snapshot = copy_response()
        if self._http_capture_latest[path] == sequence:
            self.last_payload_responses[path] = cached
        if cancelled:
            context = self._property_request_context.get()
            if (
                context is not None
                and context.active
                and context.task is asyncio.current_task()
                and str(request.get(FIELD_DEVICE_ID)) == context.owner
                and property_snapshot is not None
            ):
                self._cache_property_snapshot(context, property_snapshot)
            self._record_interrupted_http_response(
                f"{path}:capture:{sequence}",
                path,
                request,
                original,
            )
            raise asyncio.CancelledError
        return _RawHttpResponse(data, original, projection, property_snapshot)

    async def _perform_authenticated_json_request(  # ruff: ignore[too-many-parameters] - request context
        self,
        *,
        method: str,
        path: str,
        request: JsonRequestAttempt,
        token_used: str,
        retry_transport_once: bool = False,
        debug_request_body: dict[str, Any] | None = None,
        debug_request_params: dict[str, Any] | None = None,
        debug_request_tokens: set[str] | None = None,
    ) -> tuple[int, _RawHttpResponse]:
        """Run one authenticated request through the shared retry/validation path."""
        retry_pending = retry_transport_once
        response: tuple[int, object] | None = None
        while True:
            self._requests_total += 1
            try:
                response = await request()
            except (TimeoutError, aiohttp.ClientError) as err:
                self._requests_failed += 1
                if isinstance(err, TimeoutError):
                    self._timeouts_total += 1
                if retry_pending:
                    retry_pending = False
                    _LOGGER.debug(
                        "Jackery %s %s transient transport failure; retrying once: %s",
                        method,
                        path,
                        type(err).__name__,
                    )
                    continue
                detail, allow_raw_cause = await self._safe_http_transport_error_text(
                    err,
                    path=path,
                    token_used=token_used,
                    request_body=debug_request_body,
                    request_params=debug_request_params,
                    request_tokens=debug_request_tokens,
                )
                msg = f"{method} {path} request failed: {type(err).__name__}: {detail}"
                self._record_operation_error(method, path, err, safe_detail=detail)
                if not allow_raw_cause and (
                    detail != (str(err) or "(no message)")
                    or err.__cause__ is not None
                    or (err.__context__ is not None and not err.__suppress_context__)
                ):
                    raise JackeryApiError(msg) from None
                raise JackeryApiError(msg) from err
            except JackeryApiError:
                self._requests_failed += 1
                raise
            break

        status, data = response

        if self._is_auth_failure_response(status, data):
            self._requests_failed += 1
            recovery = _AuthFailureRecovery(
                method=method,
                path=path,
                request=request,
                token_used=token_used,
                status=status,
                data=data,
                retry_transport_once=retry_transport_once,
                debug_request_body=debug_request_body,
                debug_request_params=debug_request_params,
                debug_request_tokens=debug_request_tokens,
            )
            await self._capture_auth_response(recovery, status, data)
            status, data = await self._recover_auth_failure_or_raise(recovery)
        request_key = (method, path)
        if isinstance(data, dict):
            data = await self._async_capture_http_response(
                data, path, debug_request_params or debug_request_body or {}
            )
        if status != HTTPStatus.OK:
            msg = f"{method} {path} HTTP {status}"
            raise await self._rejected_response(
                request_key,
                status,
                data,
                msg,
                request_body=debug_request_body,
                request_params=debug_request_params,
                token_used=token_used,
                request_tokens=debug_request_tokens,
            )
        if not isinstance(data, dict):
            msg = f"{method} {path} returned {type(data).__name__} instead of object"
            raise await self._rejected_response(
                request_key,
                status,
                data,
                msg,
                request_body=debug_request_body,
                request_params=debug_request_params,
                token_used=token_used,
                request_tokens=debug_request_tokens,
            )
        code = self._extract_code(data)
        if code not in {CODE_OK, None}:
            msg = (
                f"{method} {path} code={data.get(FIELD_CODE)} "
                f"msg={data.get(FIELD_MSG)!r}"
            )
            raise await self._rejected_response(
                request_key,
                status,
                data,
                msg,
                request_body=debug_request_body,
                request_params=debug_request_params,
                token_used=token_used,
                request_tokens=debug_request_tokens,
            )
        assert isinstance(data, _RawHttpResponse)
        return status, data

    async def _rejected_response(  # ruff: ignore[too-many-parameters] - request context
        self,
        request: HttpRequestKey,
        status: int,
        data: object,
        msg: str,
        *,
        request_body: dict[str, Any] | None = None,
        request_params: dict[str, Any] | None = None,
        token_used: str | None = None,
        request_tokens: set[str] | None = None,
    ) -> JackeryApiError:
        """Payload-log a rejected response and return the error to raise.

        Callers only payload-log successful bodies, so without this every
        cloud error code stayed invisible in the payload debug log.
        """
        self._requests_failed += 1
        captured_at = datetime.now(UTC).isoformat()
        policy = self.payload_debug_capture_policy
        captured_enabled, captured_unredacted = (
            policy() if policy is not None else (None, None)
        )
        error_unredacted = (
            captured_unredacted
            if captured_unredacted is not None
            else jackery_dev_mode_enabled(getattr(self, "dev_mode_entry", None))
        )
        debug_response = (
            data.original
            if isinstance(data, _RawHttpResponse)
            else self.last_payload_responses.get(request[1], data)
            if isinstance(data, dict)
            else data
        )
        sensitive_sources = self._http_sensitive_sources(token_used, request_tokens)
        if self.payload_debug_callback is not None and captured_enabled:
            await self._emit_payload_debug(
                lambda: self._http_payload_debug(
                    request=request,
                    params=request_params,
                    body=request_body,
                    status=status,
                    response=debug_response,
                    sensitive_sources=sensitive_sources,
                    capture_timestamp=captured_at,
                )
            )
        safe_event = await asyncio.to_thread(
            redacted_json_safe_payload,
            {
                "kind": "http",
                "path": request[1],
                "params": request_params or {},
                "request_body": request_body or {},
                "response": debug_response,
            },
            sensitive_sources=sensitive_sources,
            unredacted=error_unredacted,
        )
        if error_unredacted and not jackery_dev_mode_enabled(
            getattr(self, "dev_mode_entry", None)
        ):
            safe_event = await asyncio.to_thread(
                redacted_json_safe_payload,
                {
                    "kind": "http",
                    "path": request[1],
                    "params": request_params or {},
                    "request_body": request_body or {},
                    "response": debug_response,
                },
                sensitive_sources=sensitive_sources,
                unredacted=False,
            )
        safe_response = (
            safe_event.get("response") if isinstance(safe_event, dict) else None
        )
        if isinstance(safe_response, dict) and (
            FIELD_CODE in safe_response or FIELD_MSG in safe_response
        ):
            reason = redacted_error_text(
                str(safe_response.get(FIELD_MSG)),
                entry=getattr(self, "dev_mode_entry", None),
            )
            msg = (
                f"{request[0]} {request[1]} HTTP {status} "
                f"code={self._extract_code(debug_response)} msg={reason!r}"
            )
        error = JackeryApiError(
            redacted_error_text(msg, entry=getattr(self, "dev_mode_entry", None))
        )
        self._record_operation_error(f"{request[0]} HTTP {status}", request[1], error)
        if self.payload_debug_callback is not None and captured_enabled is None:
            debug_event = await asyncio.to_thread(
                self._http_payload_debug,
                request=request,
                params=request_params,
                body=request_body,
                status=status,
                response=debug_response,
                sensitive_sources=sensitive_sources,
                capture_enabled=captured_enabled,
                capture_unredacted=captured_unredacted,
                capture_timestamp=captured_at,
            )
            await self._emit_payload_debug(debug_event)
        return error

    async def _emit_auth_rejection(self, status: int, data: object) -> None:
        """Notify the coordinator about a final HTTP auth rejection."""
        callback = self.auth_rejection_callback
        if callback is None:
            return
        try:
            result = callback(status, data)
            if inspect.isawaitable(result):
                await result
        except Exception as err:
            _LOGGER.debug(
                "Jackery auth rejection callback failed: %s", err, exc_info=True
            )

    async def _emit_payload_debug(
        self,
        event_or_factory: dict[str, Any] | Callable[[], dict[str, Any]],
    ) -> None:
        """Forward one raw/parsed payload debug event to the coordinator.

        Accepts either a pre-built event dict or a zero-arg callable that
        returns one. The callable form is forwarded as-is to the
        coordinator, which itself only invokes it when the dedicated
        ``payload_debug`` logger is at DEBUG level — saving the
        ``redacted`` walk on hot paths when DEBUG is disabled.
        """
        callback = self.payload_debug_callback
        if callback is None:
            return
        try:
            result = callback(event_or_factory)
            if inspect.isawaitable(result):
                await result
        except (
            Exception
        ) as err:  # best-effort debug logging must never break the API path
            _LOGGER.debug(
                "Jackery payload debug logging failed: %s", err, exc_info=True
            )

    def _http_payload_debug(  # ruff: ignore[too-many-parameters] - distinct event fields
        self,
        *,
        request: HttpRequestKey,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        status: int | None = None,
        response: object = None,
        sensitive_sources: tuple[object, ...] = (),
        capture_enabled: bool | None = None,
        capture_unredacted: bool | None = None,
        capture_timestamp: str | None = None,
    ) -> PayloadDebugEvent:
        """Mask HTTP credentials before callbacks and retain context for export."""
        payload = response.get(FIELD_DATA) if isinstance(response, dict) else response
        event: dict[str, Any] = {
            "kind": "http",
            "method": request[0],
            "path": request[1],
            "params": params or {},
            "request_body": body or {},
            "status": status,
            "response": response or {},
            "response_data_type": type(payload).__name__,
        }
        series_debug = chart_series_debug(payload)
        if series_debug:
            event["chart_series_debug"] = series_debug
        if capture_unredacted is False or not jackery_dev_mode_enabled(
            getattr(self, "dev_mode_entry", None)
        ):
            capture_unredacted = False
            secrets: list[object] = []
            masked = self._redact_http_diagnostic(event, secrets)
            assert isinstance(masked, dict)
            event = masked
            if secrets:
                # The export must still scrub values echoed under unrelated keys.
                sensitive_sources = (*sensitive_sources, {"secret": deepcopy(secrets)})
        return PayloadDebugEvent(
            deepcopy(event),
            sensitive_sources=sensitive_sources,
            capture_enabled=capture_enabled,
            capture_unredacted=capture_unredacted,
            capture_timestamp=capture_timestamp,
        )

    @staticmethod
    def _redact_http_diagnostic(
        value: object, secrets: list[object] | None = None
    ) -> object:
        """Recursively redact credential keys without truncating any data.

        Earlier caps (100 items per list/dict, depth 8, 128-char keys, 4 KiB
        strings) cut every 288-point day curve in the payload debug log to
        its first 100 points, so log-based curve analysis saw a third of the
        day. Only credential redaction remains here.
        """
        if isinstance(value, dict):
            result: dict[str, object] = {}
            for raw_key, item in value.items():
                key = str(raw_key)
                if any(part in key.casefold() for part in _SENSITIVE_KEY_PARTS):
                    if secrets is not None:
                        secrets.append(item)
                    result[key] = REDACTED_VALUE
                else:
                    result[key] = JackeryApi._redact_http_diagnostic(item, secrets)
            return result
        if isinstance(value, list | tuple):
            return [JackeryApi._redact_http_diagnostic(item, secrets) for item in value]
        if isinstance(value, bytes):
            return f"<binary {len(value)} bytes>"
        return value

    @staticmethod
    def _coalesced_day_stat_copy(
        data: dict[str, Any], date_type: str
    ) -> dict[str, Any]:
        """Return a diagnostics copy of a day-stat response with invalid gaps.

        Only the stored diagnostics copy is coalesced; the original ``data``
        (and the payload returned to the coordinator) is left untouched, so the
        live day-curve recorder import (``day_power_energy_points`` trailing
        zero-fill) is unaffected. Only day chart value series (``y``,
        ``y1``..``y6``) are normalized; labels (``x``), scalar totals, request
        meta and week/month/year responses pass through. A ``null``/unparseable
        bucket remains a gap (``None``) so diagnostics do not turn missing cloud
        values into fake zero energy samples; real values, including negatives,
        are preserved. ``data`` is returned unchanged when there is nothing to
        normalize.

        Args:
            data: Parsed ``{code,msg,data}`` response envelope.
            date_type: Period granularity; only ``DATE_TYPE_DAY`` is coalesced.

        Returns:
            A shallow copy with coalesced day series, or ``data`` unchanged.
        """
        if date_type != DATE_TYPE_DAY:
            return data
        section = data.get(FIELD_DATA)
        if not isinstance(section, dict):
            return data
        coalesced_series: dict[str, list[Any]] = {}
        for series_key in _DAY_CHART_SERIES_KEYS:
            series = section.get(series_key)
            if not isinstance(series, list):
                continue
            coalesced = [
                raw
                if not isinstance(raw, bool) and safe_float(raw) is not None
                else None
                for raw in series
            ]
            if coalesced != series:
                coalesced_series[series_key] = coalesced
        if not coalesced_series:
            return data
        return {**data, FIELD_DATA: {**section, **coalesced_series}}

    async def _async_owned_http_response(
        self,
        payload: dict[str, Any],
        original: dict[str, Any],
        path: str,
        request: dict[str, Any],
    ) -> _OwnedHttpResponse:
        """Retain a received envelope even if its request is cancelled."""
        if isinstance(original, _RawHttpResponse):
            return _OwnedHttpResponse(payload, original.original)
        sequence = getattr(self, "_owned_http_response_sequence", 0) + 1
        self._owned_http_response_sequence = sequence
        task = asyncio.create_task(asyncio.to_thread(deepcopy, original))
        try:
            snapshot = await asyncio.shield(task)
        except asyncio.CancelledError:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    continue
            snapshot = task.result()
            self._record_interrupted_http_response(
                f"{path}:{sequence}",
                path,
                request,
                snapshot,
            )
            raise
        return _OwnedHttpResponse(payload, snapshot)

    def _optional_object_payload(
        self, data: dict[str, Any], path: str
    ) -> dict[str, Any]:
        """Retain the raw response but expose only optional object payloads."""
        projected = self._payload_dict(data, path)
        payload = data.get(FIELD_DATA)
        if payload is None or isinstance(payload, dict):
            return projected
        _LOGGER.warning(
            "Jackery %s returned unexpected data shape for dict payload: %s",
            path,
            type(payload).__name__,
        )
        return {}

    def _payload_dict(
        self,
        data: dict[str, Any],
        path: str,
        *,
        require_object: bool = False,
        cache_response: bool = True,
    ) -> dict[str, Any]:
        """Extract an object or preserve another documented shape under ``data``.

        Jackery endpoints return ``{code,msg,data}``; some App endpoints
        legitimately return lists, strings or booleans.
        Object-only telemetry must reject malformed refreshes to keep its cache;
        both forms retain the complete original envelope independently.
        """
        if cache_response and not isinstance(data, _RawHttpResponse):
            self.last_payload_responses[path] = deepcopy(data)
        payload = data.get(FIELD_DATA)
        if isinstance(payload, dict):
            return payload
        if payload is None:
            return {}
        if require_object:
            msg = (
                f"Jackery {path} returned non-object telemetry: "
                f"{type(payload).__name__}"
            )
            raise JackeryApiError(msg)
        return {
            FIELD_DATA: (
                data.projection
                if isinstance(data, _RawHttpResponse)
                else deepcopy(payload)
            )
        }

    @staticmethod
    def _payload_list(data: dict[str, Any], path: str) -> list[dict[str, Any]]:
        """Extract the list payload from a parsed API response.

        If the response's FIELD_DATA is a list, returns only the elements that
        are dictionary objects. If FIELD_DATA is None, returns an empty list.
        For any other shape, logs a warning and returns an empty list.

        Parameters:
            data (dict): Parsed JSON response expected to contain FIELD_DATA.
            path (str): Request path used in warning messages when the payload
                shape is unexpected.

        Returns:
            list: The items from FIELD_DATA when it is a list (filtered to dict
                items), or an empty list otherwise.
        """
        payload = data.get(FIELD_DATA)
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if payload is None:
            return []
        _LOGGER.warning(
            "Jackery %s returned unexpected data shape for list payload: %s",
            path,
            type(payload).__name__,
        )
        return []

    # --- generic GET with auto re-login ------------------------------------

    async def async_check_verification_code(
        self,
        *,
        email: str,
        code: str,
        method: str = "email",
        phone: str | None = None,
    ) -> dict[str, Any]:
        """Check a verification code for the given email.

        Parameters:
            email: Account email address.
            code: Verification code from :meth:`async_send_verification_code`.
            method: ``"email"`` or ``"sms"``.
            phone: Phone number (required when method is ``"sms"``).

        Returns:
            dict: Backend response data.
        """
        payload = {
            "code": code,
            "email": email,
            "method": method,
            "phone": phone or "",
        }
        return await self._post_json(CHECK_VERIFY_CODE_PATH, payload)

    async def async_reset_password(
        self,
        *,
        email: str,
        password: str,
        confirm_password: str,
        verification_code: str,
    ) -> dict[str, Any]:
        """Reset an account password using a verification code.

        Parameters:
            email: Account email address.
            password: New password.
            confirm_password: Confirmation of the new password.
            verification_code: Email verification code.

        Returns:
            dict: Backend response data.
        """
        return await self._post_json(
            RESET_PASSWORD_PATH,
            {
                "email": email,
                "password": password,
                "confirmPassword": confirm_password,
                "verificationCode": verification_code,
            },
        )

    async def async_upload_headimg(self, image: str) -> dict[str, Any]:
        """Upload a base64-encoded profile image.

        Parameters:
            image: Base64-encoded image data.

        Returns:
            dict: Backend response data.
        """
        return await self._post_json(UPLOAD_HEADIMG_PATH, {"image": image})

    async def async_cancel_account(
        self,
        *,
        email: str,
        verification_code: str,
    ) -> dict[str, Any]:
        """Cancel the authenticated user's account using a verification code.

        Returns:
            dict: Backend response payload.
        """
        return await self._post_json(
            CANCEL_ACCOUNT_PATH,
            {"email": email, "verificationCode": verification_code},
        )

    async def async_logout(self) -> dict[str, Any]:
        """POST /v1/auth/loginOut — invalidate the current session token.

        Mirrors ``LoginOutApi`` (source-of-truth ``auth/loginOut``), which takes
        no request body — the backend identifies the session from the bearer
        token on the request. API-surface completeness only: Home Assistant runs
        on a long-lived dedicated account and never triggers logout during normal
        operation, so this endpoint method is provided for parity, not UI-wired.

        Returns:
            dict: Backend response payload (typically empty on success).
        """
        data = await self._post_json(LOGOUT_PATH, {})
        return self._payload_dict(data, LOGOUT_PATH)

    async def async_register(
        self,
        *,
        email: str,
        password: str,
        verification_code: str,
        region_code: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/auth/register — create a new Jackery cloud account.

        Mirrors ``RegisterAccountApi`` (source-of-truth ``auth/register``) with
        request fields ``email``, ``password``, ``regionCode``,
        ``registerAppId`` and ``verificationCode``. ``registerAppId`` is fixed to
        the app identifier; ``regionCode`` falls back to this client's learned
        region when not supplied. API-surface completeness only: Home Assistant
        uses an existing account, so this endpoint method is provided for parity
        with the source-of-truth catalog and is not UI-wired.

        Parameters:
            email: Account email address.
            password: Account password.
            verification_code: Email verification code from
                :meth:`async_send_verification_code`.
            region_code: Optional region/country code; falls back to the client's
                configured region when omitted.

        Returns:
            dict: Backend response payload.
        """
        params = {
            "email": email,
            "password": password,
            FIELD_REGION_CODE: region_code or self._region_code or "",
            "verificationCode": verification_code,
            FIELD_REGISTER_APP_ID: REGISTER_APP_ID,
        }
        data = await self._post_json(REGISTER_PATH, params)
        return self._payload_dict(data, REGISTER_PATH)

    async def async_send_verification_code(
        self,
        *,
        email: str,
        method: str = "email",
        phone: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/auth/verificationCode — request a verification code.

        Mirrors ``GetVerificationCodeApi`` (source-of-truth
        ``auth/verificationCode``) with request fields ``email``, ``method`` and
        ``phone``. This is the code-issuing counterpart to
        :meth:`async_check_verification_code`. API-surface completeness only:
        Home Assistant uses an existing account, so this endpoint method is
        provided for parity with the source-of-truth catalog and is not UI-wired.

        Parameters:
            email: Account email address.
            method: ``"email"`` or ``"sms"``.
            phone: Phone number (required when method is ``"sms"``).

        Returns:
            dict: Backend response payload.
        """
        data = await self._post_json(
            VERIFY_CODE_PATH,
            {"email": email, "method": method, "phone": phone or ""},
        )
        return self._payload_dict(data, VERIFY_CODE_PATH)

    # --- confirmed endpoints -----------------------------------------------
    async def async_get_system_list(self) -> list[dict[str, Any]]:
        """GET /v1/device/system/list — all systems + their devices.

        Response shape (verified):
            {"code":0, "data":[{
                "id": <systemId>, "systemName": "SolarVault",
                "deviceName": "SolarVault 3 Pro Max",
                "countryCode": "DE", "currency": "€", "timezone": "Europe/Berlin",
                "gridStandard": "103", "onlineState": 1, "bindKey": 1,
                "devices":[{"deviceId": <long>, "deviceSn": "...",
                            "devModel": "HTH...", "modelCode": 3002,
                            FIELD_RB: <SOC>, "isCloud": false, ...}],
                ...
            }]}
        """
        data = await self._get_json(SYSTEM_LIST_PATH)
        self.last_system_list_response = data
        systems = self._payload_list(data, SYSTEM_LIST_PATH)
        self._maybe_learn_region_code(systems)
        return systems

    def _cache_property_snapshot(
        self, context: _PropertyRequestContext, snapshot: dict[str, Any]
    ) -> None:
        """Keep the newest successful property envelope for its device."""
        generations: dict[str, int] = getattr(
            self, "_property_response_generations", {}
        )
        self._property_response_generations = generations
        if context.generation > generations.get(context.owner, 0):
            self.last_property_responses[context.owner] = snapshot
            generations[context.owner] = context.generation

    def _cache_property_response(
        self, context: _PropertyRequestContext, data: dict[str, Any]
    ) -> None:
        """Cache a mock or overridden request response without aliasing it."""
        generations = getattr(self, "_property_response_generations", {})
        if context.generation > generations.get(context.owner, 0):
            self._cache_property_snapshot(context, deepcopy(data))

    async def async_get_device_property(
        self,
        device_id: str | int,
    ) -> _PropertyResponse:
        """GET /v1/device/property — device + properties dict."""
        generation = getattr(self, "_property_request_generation", 0) + 1
        self._property_request_generation = generation
        context = _PropertyRequestContext(
            owner=str(device_id),
            generation=generation,
            task=asyncio.current_task(),
        )
        token = self._property_request_context.set(context)
        try:
            data = await self._get_json(
                DEVICE_PROPERTY_PATH,
                params={FIELD_DEVICE_ID: context.owner},
                profile=HttpProfile.FAST,
                retry_transport_once=True,
            )
        finally:
            context.active = False
            self._property_request_context.reset(token)
        property_data = dict(data)
        if isinstance(data, _RawPropertyResponse):
            captured = True
            received_at = data.received_at_monotonic
            original = data.original
        else:
            captured = False
            received_at = time.monotonic()
            original = deepcopy(property_data)
        self._cache_property_response(context, property_data)
        return _PropertyResponse(
            self._payload_dict(
                property_data, DEVICE_PROPERTY_PATH, cache_response=not captured
            ),
            original,
            generation,
            received_at,
        )

    async def async_get_alarm(self, system_id: str | int) -> object:
        """GET /v1/api/alarm — alarm list for a system."""
        data = await self._get_json(
            ALARM_PATH, params={FIELD_SYSTEM_ID: str(system_id)}
        )
        self.last_alarm_response = data
        return data.get(FIELD_DATA)

    async def async_get_system_statistic(
        self,
        system_id: str | int,
    ) -> dict[str, Any]:
        """GET /v1/device/stat/systemStatistic — today/total KPIs.

        Response keys (verified):
            todayLoad, todayBatteryDisChg, todayBatteryChg, todayGeneration,
            totalGeneration, totalRevenue, totalCarbon, isSetPrice
        """
        data = await self._get_json(
            SYSTEM_STATISTIC_PATH,
            params={FIELD_SYSTEM_ID: str(system_id)},
            retry_transport_once=True,
        )
        self.last_statistic_response = data
        return self._payload_dict(data, SYSTEM_STATISTIC_PATH)

    async def async_get_pv_trends(
        self,
        system_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """GET the app-version-compatible system PV historical curves."""
        begin_date, end_date = app_period_date_bounds(
            date_type, begin_date=begin_date, end_date=end_date
        )
        params = {
            FIELD_SYSTEM_ID: str(system_id),
            APP_REQUEST_DATE_TYPE: date_type,
            APP_REQUEST_BEGIN_DATE: str(begin_date),
            APP_REQUEST_END_DATE: str(end_date),
        }
        path = PV_TRENDS_PATH
        try:
            data = await self._get_json(path, params=params)
        except JackeryApiError as err:
            if "code=10600" not in str(err):
                raise
            path = PV_TRENDS_LEGACY_PATH
            data = await self._get_json(path, params=params)
        payload = dict(self._payload_dict(data, path, require_object=True))
        if not payload and path != PV_TRENDS_LEGACY_PATH:
            # The statics route can return code=0, data=null for a period.
            # Retry the documented alternative with exactly the same window;
            # never borrow another period or fabricate zero-valued shares.
            path = PV_TRENDS_LEGACY_PATH
            data = await self._get_json(path, params=params)
            payload = dict(self._payload_dict(data, path, require_object=True))
        if payload:
            payload.setdefault(
                APP_REQUEST_META,
                {k: v for k, v in params.items() if k != FIELD_SYSTEM_ID},
            )
        return payload

    async def async_get_power_price(self, system_id: str | int) -> dict[str, Any]:
        """GET /v1/device/dynamic/powerPriceConfig — tariff config."""
        data = await self._get_json(
            POWER_PRICE_PATH, params={FIELD_SYSTEM_ID: str(system_id)}
        )
        self.last_price_response = data
        return self._payload_dict(data, POWER_PRICE_PATH)

    async def async_get_price_sources(
        self, system_id: str | int
    ) -> list[dict[str, Any]]:
        """GET /v1/device/dynamic/priceCompany — dynamic-price providers.

        App decompile (ElePriceSourceListApi):
            path: device/dynamic/priceCompany
            params: systemId
            item fields: platformCompanyId, cid, country, companyName, loginAllowed
        """
        data = await self._get_json(
            PRICE_SOURCE_LIST_PATH, params={FIELD_SYSTEM_ID: str(system_id)}
        )
        self.last_price_sources_response = data
        return self._payload_list(data, PRICE_SOURCE_LIST_PATH)

    async def async_get_price_history_config(
        self, system_id: str | int
    ) -> dict[str, Any]:
        """Retrieve the price history configuration for the specified system.

        Stores the raw parsed API response in self.last_price_history_config_response.

        Returns:
            dict: The response `data` payload as a dict; empty dict if the payload is
            missing or not a dict.
        """
        data = await self._get_json(
            PRICE_HISTORY_CONFIG_PATH, params={FIELD_SYSTEM_ID: str(system_id)}
        )
        self.last_price_history_config_response = data
        return self._payload_dict(data, PRICE_HISTORY_CONFIG_PATH)

    # --- Additional app-statistic endpoints from PROTOCOL.md §2 ----------
    async def async_get_device_statistic(self, device_id: str | int) -> dict[str, Any]:
        """Retrieve current-day energy flow statistics for the specified device.

        The returned dictionary maps metric keys (strings) to their values as numeric
        strings representing kilowatt-hours (kWh). Typical keys include: `pvEgy`,
        `inEpsEgy`, `ongridOtBatEgy`, `pvOtBatEgy`, `inOngridEgy`, `outOngridEgy`,
        `batOtGridEgy`, `outEpsEgy`, `batDisChgEgy`, `acOtBatEgy`, `batOtAcEgy`, and
        `batChgEgy`. Keys present may vary by device and backend response.

        Returns:
            dict: Mapping of statistic keys to their values as strings in kWh.
        """
        data = await self._get_json(
            DEVICE_STATISTIC_PATH,
            params={FIELD_DEVICE_ID: str(device_id)},
            retry_transport_once=True,
        )
        self.last_device_statistic_responses[str(device_id)] = data
        return self._payload_dict(data, DEVICE_STATISTIC_PATH)

    async def _async_get_device_period_stat(
        self,
        path: str,
        *,
        device_id: str | int,
        query: DevicePeriodQuery = _DEFAULT_DEVICE_PERIOD_QUERY,
    ) -> dict[str, Any]:
        """Fetch period-based chart data for a specific device and date range.

        The returned value is the endpoint's `data` object normalized to a dict. If
        absent, an empty dict is returned. An `APP_REQUEST_META` entry is added (when
        missing) containing the request parameters used to fetch the data, excluding
        `deviceId` and `systemId`, so callers can correlate the payload with the
        requested period.

        Parameters:
            path (str): Endpoint path to query.
            device_id (str | int): Device identifier to request data for.
            date_type (str): Period granularity (e.g., day, month, year). `begin_date`/`end_date` are computed if omitted.
            begin_date (str | None): Start date for the period (computed if None).
            end_date (str | None): End date for the period (computed if None).
            system_id (str | int | None): Optional system identifier included in the request.
            query (DevicePeriodQuery): Period granularity, date range and the
            optional `systemId`/`type` dimensions. Dates are computed when the
            query leaves them unset.

        Returns:
            dict[str, Any]: Normalized payload dict from the endpoint's `data` field,
            augmented with `APP_REQUEST_META`.
        """  # ruff: ignore[line-too-long]
        # PROTOCOL.md §2: Periodenabfragen use explicit full ranges.
        # month/year with today..today can return day-like partial totals.
        date_type = query.date_type
        begin_date, end_date = app_period_date_bounds(
            date_type, begin_date=query.begin_date, end_date=query.end_date
        )
        params: dict[str, str] = {
            FIELD_DEVICE_ID: str(device_id),
            APP_REQUEST_DATE_TYPE: date_type,
            APP_REQUEST_BEGIN_DATE: str(begin_date),
            APP_REQUEST_END_DATE: str(end_date),
        }
        if query.system_id is not None:
            params[FIELD_SYSTEM_ID] = str(query.system_id)
        if query.stat_type is not None:
            params[APP_REQUEST_STAT_TYPE] = str(query.stat_type)
        data = await self._get_json(path, params=params)
        stored = data
        if isinstance(data, dict):
            data = {**data, APP_REQUEST_META: {"path": path, "params": dict(params)}}
            stored = self._coalesced_day_stat_copy(data, date_type)
        period_cache_key = f"{path}:{device_id}:{date_type}"
        self.last_device_period_stat_responses[period_cache_key] = stored
        payload = dict(self._payload_dict(data, path, require_object=True))
        payload.setdefault(
            APP_REQUEST_META,
            {
                k: v
                for k, v in params.items()
                if k not in {FIELD_DEVICE_ID, FIELD_SYSTEM_ID}
            },
        )
        return payload

    async def async_get_device_pv_stat(
        self,
        device_id: str | int,
        system_id: str | int | None = None,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve photovoltaic (PV) statistics for a single device within a system.

        Parameters:
            device_id (str | int): Device identifier.
            system_id (str | int): System identifier that the device belongs to.
            date_type (str): Period granularity (e.g., day, month); defaults to
            DATE_TYPE_DAY.
            begin_date (str | None): Inclusive start date for the period (format depends
            on API); when omitted the API's default period bounds are used.
            end_date (str | None): Inclusive end date for the period (format depends on
            API); when omitted the API's default period bounds are used.

        Returns:
            dict: Parsed response payload from the endpoint, typically containing chart
            series and related metadata.
        """
        return await self._async_get_device_period_stat(
            DEVICE_PV_STAT_PATH,
            device_id=device_id,
            query=DevicePeriodQuery(
                system_id=system_id,
                date_type=date_type,
                begin_date=begin_date,
                end_date=end_date,
            ),
        )

    async def async_get_device_battery_stat(
        self,
        device_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """GET /v1/device/stat/battery — app battery statistics for one device."""
        return await self._async_get_device_period_stat(
            DEVICE_BATTERY_STAT_PATH,
            device_id=device_id,
            query=DevicePeriodQuery(
                date_type=date_type,
                begin_date=begin_date,
                end_date=end_date,
            ),
        )

    async def async_get_device_home_stat(
        self,
        device_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Fetch on-grid (home) statistics for one device and date range.

        Returns:
            payload (dict): Normalized response payload containing chart/statistics
            data. When available, includes `APP_REQUEST_META` with request metadata
            (excluding `deviceId`).
        """
        return await self._async_get_device_period_stat(
            DEVICE_HOME_STAT_PATH,
            device_id=device_id,
            query=DevicePeriodQuery(
                date_type=date_type,
                begin_date=begin_date,
                end_date=end_date,
            ),
        )

    async def async_get_device_ct_stat(  # ruff: ignore[too-many-parameters]  # keyword-only period dimensions required by the App CT contract
        self,
        device_id: str | int,
        *,
        query: DevicePeriodQuery | None = None,
        system_id: str | int | None = None,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
        stat_type: int | None = CT_STAT_TYPE_L1,
    ) -> dict[str, Any]:
        """Retrieve CT (smart-meter) statistics for a device.

        Pass either a ready ``query`` or the individual period arguments.
        ``type=0`` selects Grid; ``type=1`` selects the separate Third-PV path.
        They must never substitute for one another under Grid metrics.

        Parameters:
                device_id (str | int): Device identifier passed as `deviceId` to the
                API.
                date_type (str): Period type for the chart (e.g., day, month); defaults
                to DATE_TYPE_DAY.
                begin_date (str | None): Optional start date for the period (ISO-like
                string).
                end_date (str | None): Optional end date for the period (ISO-like
                string).

        Returns:
                dict[str, Any]: Parsed payload dictionary containing CT/smart-meter
                statistics. The payload may include request metadata (APP_REQUEST_META)
                when a date range was provided.
        """
        # The App's default tab selects Grid (type 0); type 1 is Third PV.
        # Keep the physical selection explicit, even for an empty response.
        # Legacy L1/L2 constant names do not denote interchangeable phases.
        return await self._async_get_device_period_stat(
            DEVICE_CT_STAT_PATH,
            device_id=device_id,
            query=query
            or DevicePeriodQuery(
                date_type=date_type,
                begin_date=begin_date,
                end_date=end_date,
                system_id=system_id,
                stat_type=stat_type,
            ),
        )

    async def async_get_device_meter_stat(
        self,
        device_id: str | int,
        *,
        stat_type: int | None = None,
    ) -> dict[str, Any]:
        """Retrieve the Smart-Meter (CT accessory) panel totals for the given device.

        Parameters:
            device_id: Smart-Meter / CT accessory deviceId (not the SolarVault main
            deviceId).
            stat_type: Optional App panel path, 0 or 1. None omits the selection.

        Returns:
            A dictionary containing the parsed payload with the meter panel totals from
            the device meter statistics endpoint.

        GET /v1/device/stat/meter
        """
        params = {FIELD_DEVICE_ID: str(device_id)}
        cache_key = f"{DEVICE_METER_STAT_PATH}:{device_id}:panel"
        if stat_type is not None:
            if (
                not isinstance(stat_type, int)
                or isinstance(stat_type, bool)
                or stat_type not in {0, 1}
            ):
                msg = "Meter panel type must be 0, 1 or None"
                raise ValueError(msg)
            params[APP_REQUEST_STAT_TYPE] = str(stat_type)
            cache_key += f":{stat_type}"
        data = await self._get_json(DEVICE_METER_STAT_PATH, params=params)
        self.last_device_period_stat_responses[cache_key] = data
        return self._payload_dict(data, DEVICE_METER_STAT_PATH)

    async def async_get_battery_pack_list(self, device_sn: str) -> list[dict[str, Any]]:
        """Get normalized battery-pack dictionaries for one device serial.

        The raw parsed API response is saved to
        self.last_battery_pack_responses[device_sn]. Handles multiple backend response
        shapes and returns an empty list when no pack data is found.

        Parameters:
            device_sn (str): Device serial number to query.

        Returns:
            list[dict]: Battery pack dictionaries extracted from the response; empty
            list if no packs are found or the response shape is unrecognized.
        """
        params = {FIELD_DEVICE_SN: str(device_sn)}
        generation = getattr(self, "_battery_pack_request_generation", 0) + 1
        self._battery_pack_request_generation = generation
        data = await self._get_json(BATTERY_PACK_PATH, params=params)
        original_payload = deepcopy(data)
        if isinstance(data, dict):
            data = {
                **data,
                APP_REQUEST_META: {
                    "path": BATTERY_PACK_PATH,
                    "params": dict(params),
                },
            }
        response_generations: dict[str, int] = getattr(
            self, "_battery_pack_response_generations", {}
        )
        self._battery_pack_response_generations = response_generations
        serial = str(device_sn)
        if generation > response_generations.get(serial, 0):
            self.last_battery_pack_responses[serial] = data
            response_generations[serial] = generation
        raw = data.get(FIELD_DATA)
        if isinstance(raw, list):
            return _BatteryPackRows(
                [item for item in raw if isinstance(item, dict)],
                original_payload,
                generation,
            )
        if isinstance(raw, dict):
            raw_body = raw.get(FIELD_BODY)
            candidates = [
                raw.get(FIELD_BATTERY_PACKS),
                raw_body if isinstance(raw_body, list) else None,
                raw_body.get(FIELD_BATTERY_PACKS)
                if isinstance(raw_body, dict)
                else None,
            ]
            for candidate in candidates:
                if isinstance(candidate, list):
                    return _BatteryPackRows(
                        [item for item in candidate if isinstance(item, dict)],
                        original_payload,
                        generation,
                    )
            # Some API variants return a single body object directly.
            if any(
                key in raw
                for key in (
                    FIELD_BAT_SOC,
                    FIELD_CELL_TEMP,
                    FIELD_IN_PW,
                    FIELD_OUT_PW,
                    FIELD_RB,
                    FIELD_IP,
                    FIELD_OP,
                    FIELD_EC,
                    FIELD_IT,
                    FIELD_OT,
                    FIELD_VERSION,
                    FIELD_CURRENT_VERSION,
                    FIELD_IS_FIRMWARE_UPGRADE,
                    FIELD_UPDATE_STATUS,
                )
            ):
                return _BatteryPackRows([raw], original_payload, generation)
        if raw is not None:
            _LOGGER.warning(
                "Jackery %s returned unexpected data shape for battery packs: %s",
                BATTERY_PACK_PATH,
                type(raw).__name__,
            )
        return _BatteryPackRows([], original_payload, generation)

    async def async_get_battery_passport(self, device_sn: str) -> dict[str, Any]:
        """Read all App 2.4.7 battery metrics without automatic polling."""
        if not isinstance(device_sn, str) or not device_sn.strip():
            msg = "deviceSn is required for battery passport"
            raise ValueError(msg)
        response = await self._get_json(
            BATTERY_PASSPORT_PATH,
            params={FIELD_DEVICE_SN: device_sn},
        )
        return self._payload_dict(response, BATTERY_PASSPORT_PATH, require_object=True)

    async def async_get_fault_log(
        self,
        device_sn: str,
        *,
        page_num: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Read an app fault-history page, preserving all original fields."""
        if not isinstance(device_sn, str) or not device_sn.strip():
            msg = "deviceSn is required for fault log"
            raise ValueError(msg)
        if (
            isinstance(page_num, bool)
            or not isinstance(page_num, int)
            or not 1 <= page_num <= FAULT_LOG_MAX_PAGE_NUM
        ):
            msg = "page_num must be between 1 and 10000"
            raise ValueError(msg)
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= FAULT_LOG_MAX_PAGE_SIZE
        ):
            msg = "page_size must be between 1 and 100"
            raise ValueError(msg)
        response = await self._get_json(
            FAULT_LOG_PATH,
            params={
                FIELD_DEVICE_SN: device_sn,
                "pageNum": page_num,
                "pageSize": page_size,
            },
        )
        return self._payload_dict(response, FAULT_LOG_PATH, require_object=True)

    async def async_get_ota_info(self, device_sn: str) -> dict[str, Any]:
        """Retrieve OTA information for the device identified by `device_sn`.

        Normalizes multiple backend response shapes and selects the matching OTA item
        when available.

        Returns:
            dict: OTA information object for the device, or an empty dict if no suitable
            item is found.
        """
        data = await self._get_json(
            OTA_LIST_PATH, params={FIELD_DEVICE_SN_LIST: device_sn}
        )
        self.last_ota_responses[device_sn] = data
        raw = data.get(FIELD_DATA)
        if isinstance(raw, list):
            items = self._payload_list(data, OTA_LIST_PATH)
            if items:
                return self._select_ota_item(items, device_sn)
        if isinstance(raw, dict):
            if not self._select_ota_item([raw], device_sn):
                return {}
            raw_body = raw.get(FIELD_BODY)
            if isinstance(raw_body, list):
                body_items = [item for item in raw_body if isinstance(item, dict)]
                selected = self._select_ota_item(body_items, device_sn)
                if selected:
                    return selected
            candidates: list[Any] = [
                raw_body if isinstance(raw_body, dict) else None,
                raw,
            ]
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                if any(
                    key in candidate
                    for key in (
                        FIELD_CURRENT_VERSION,
                        FIELD_VERSION,
                        FIELD_TARGET_VERSION,
                        FIELD_TARGET_MODULE_VERSION,
                        FIELD_UPDATE_STATUS,
                        FIELD_UPDATE_CONTENT,
                        FIELD_IS_FIRMWARE_UPGRADE,
                        FIELD_UPGRADE_TYPE,
                    )
                ):
                    return self._select_ota_item([candidate], device_sn)
        items = self._payload_list(data, OTA_LIST_PATH)
        if items:
            return self._select_ota_item(items, device_sn)
        return {}

    async def async_get_location(
        self,
        device_id: str | int,
    ) -> dict[str, Any]:
        """Retrieve the GPS coordinates previously set for the specified device.

        Returns:
            dict: The API payload's `data` object containing location fields (e.g.,
            `latitude`, `longitude`); an empty dict if `data` is missing or not a dict.

        GET /v1/device/location
        """
        data = await self._get_json(
            LOCATION_PATH, params={FIELD_DEVICE_ID: str(device_id)}
        )
        self.last_location_responses[str(device_id)] = data
        return self._payload_dict(data, LOCATION_PATH)

    async def async_update_location(
        self,
        *,
        device_id: str | int,
        latitude: float,
        longitude: float,
    ) -> dict[str, Any]:
        """Update GPS coordinates for storm/location features.

        Source-of-truth: ``StormUpdateAddressApi`` on ``device/location`` with
        request fields ``deviceId``, ``latitude`` and ``longitude``.
        """
        data = await self._post_form(
            LOCATION_PATH,
            {
                FIELD_DEVICE_ID: str(device_id),
                "latitude": latitude,
                "longitude": longitude,
            },
        )
        self.last_location_responses[str(device_id)] = data
        return self._payload_dict(data, LOCATION_PATH)

    # --- HTTP write endpoints documented in APP_POLLING_MQTT.md --------------
    async def async_bind_device(
        self,
        *,
        bind_key: int,
        dev_id: str,
        guid: str,
        timezone_offset: int,
    ) -> dict[str, Any]:
        """POST /v1/device/bind — bind a device to the account.

        Known limitation (own-hardware onboarding, RE-blocked): binding a
        brand-new *unprovisioned* unit requires ``bind_key`` and ``guid``, which
        the vendor app derives from a Nordic BLE Wi-Fi-provisioning exchange.
        That provisioning protocol — the GATT service/characteristic UUIDs, the
        ``WRITE_WIFI_INFO``/``READ_WIFI_LIST`` payload schema, and the origin of
        ``guid`` plus its bootstrap crypto — is absent from source-of-truth and
        only observable with a physical unprovisioned device and a capture rig
        (nRF Connect GATT dump + Frida). Until those captures exist there is no
        HA config-flow onboarding for a factory-fresh unit: users pair once in
        the Jackery app and HA then discovers the bound device. This method is
        wired and correct; it is simply unreachable without ``guid``. See the
        deferred BLE-provisioning epic in the pairing workstream plan.
        """
        return await self._post_form(
            DEVICE_BIND_PATH,
            {
                "bindKey": bind_key,
                "devId": dev_id,
                "guid": guid,
                "timezoneOffset": timezone_offset,
            },
        )

    async def async_unbind_device(self, device_id: str | int) -> dict[str, Any]:
        """Unbind a device from the account.

        Parameters:
            device_id (str | int): Identifier of the device to unbind.

        Returns:
            dict[str, Any]: Backend response data.
        """
        return await self._post_form(DEVICE_UNBIND_PATH, {"deviceId": str(device_id)})

    async def async_set_device_nickname(
        self,
        device_id: str | int,
        nickname: str,
    ) -> dict[str, Any]:
        """Set a custom nickname for a device.

        Parameters:
            device_id: Device identifier.
            nickname: Display name for the device.

        Returns:
            dict: Backend response data.
        """
        return await self._post_form(
            DEVICE_NICKNAME_PATH,
            {"deviceId": str(device_id), "nickname": nickname},
        )

    async def async_set_ac_nickname(
        self,
        *,
        device_sn: str,
        ac_port: int,
        name: str,
    ) -> dict[str, Any]:
        """Rename one AC output port of a portable device.

        Mirrors the 2.4.0 app helper (DeviceAcNickNameApi) which sets exactly
        one of ``oac1Name``/``oac2Name`` per call.

        Parameters:
            device_sn: Serial number of the portable device.
            ac_port: AC output port index, 1 or 2.
            name: New display name for the port.

        Returns:
            dict: Backend response data.
        """
        if ac_port not in {1, 2}:
            msg = f"ac_port must be 1 or 2, got {ac_port!r}"
            raise ValueError(msg)
        field = "oac1Name" if ac_port == 1 else "oac2Name"
        return await self._post_form(
            AC_NICKNAME_PATH,
            {"deviceSn": device_sn, field: name},
        )

    async def async_report_device_timezone(
        self,
        *,
        device_id: str,
        zone_id: str,
        time_offset: int,
    ) -> dict[str, Any]:
        """Report the device's timezone to the cloud (2.4.0 ReporeTimeZoneApi).

        Parameters:
            device_id: Device identifier.
            zone_id: IANA zone id (for example ``Europe/Berlin``).
            time_offset: UTC offset in the unit the app reports (minutes).

        Returns:
            dict: Backend response data.
        """
        return await self._post_form(
            DEVICE_TIMEZONE_PATH,
            {
                "deviceId": str(device_id),
                "timeOffset": int(time_offset),
                "zoneId": zone_id,
            },
        )

    async def async_accept_shared_device(
        self,
        *,
        dev_id: str,
        qr_code_id: str,
    ) -> dict[str, Any]:
        """Accept a shared device invitation.

        Parameters:
            dev_id: Device identifier from the sharing invitation.
            qr_code_id: QR code identifier from the invitation.

        Returns:
            dict: Backend response data.
        """
        return await self._post_form(
            DEVICE_ACCEPT_BIND_PATH,
            {"devId": dev_id, "qrCodeId": self._share_qr_identifier(qr_code_id)},
        )

    @staticmethod
    def _share_qr_identifier(invitation: str) -> str:
        """Extract the App bean identifier without fetching an invitation URL."""
        raw = invitation.strip()
        value: object = raw
        if raw.startswith("{"):
            try:
                decoded = json.loads(raw)
            except json.JSONDecodeError as err:
                msg = "Invalid sharing invitation JSON"
                raise JackeryApiError(msg) from err
            value = decoded.get("qrCodeId") if isinstance(decoded, dict) else None
        elif raw.startswith(("https://", "http://")):
            try:
                values = parse_qs(urlsplit(raw).query).get("qrCodeId", [])
            except ValueError as err:
                msg = "Invalid sharing invitation URL"
                raise JackeryApiError(msg) from err
            value = values[0] if len(values) == 1 else None
        if not isinstance(value, str) or not value.strip():
            msg = "Sharing invitation requires a nonempty qrCodeId"
            raise JackeryApiError(msg)
        return value.strip()

    async def async_get_device_shared_list(self) -> list[dict[str, Any]]:
        """Return the list of devices shared with the current account.

        The backend bean is ``{receive: list, share: list}`` (see
        ``DeviceSharedListApi$Bean`` in the reference), but older/edge
        responses may also return a bare list. Both shapes are unwrapped
        leniently so a shape change never breaks shared-device discovery.

        Returns:
            list[dict[str, Any]]: Shared device entries as extracted from the
            backend payload.
        """
        data = await self._get_json(DEVICE_SHARED_LIST_PATH)
        payload = data.get(FIELD_DATA)
        if isinstance(payload, dict):
            merged: list[dict[str, Any]] = []
            for key in ("receive", "share"):
                entries = payload.get(key)
                if isinstance(entries, list):
                    merged.extend(e for e in entries if isinstance(e, dict))
            return merged
        return self._payload_list(data, DEVICE_SHARED_LIST_PATH)

    async def async_get_qr_code(self) -> dict[str, Any]:
        """Return the share QR code for the current account.

        Returns:
            dict[str, Any]: QR code payload (``qrCodeId``, ``userId``) extracted from
            the backend response.
        """
        data = await self._get_json(DEVICE_QR_CODE_PATH)
        return self._payload_dict(data, DEVICE_QR_CODE_PATH)

    async def async_get_device_shared_managers(
        self,
        *,
        bind_user_id: str,
        level: int = 0,
    ) -> list[dict[str, Any]]:
        """Return the list of managers for a shared device binding.

        Parameters:
            bind_user_id (str): User ID that owns the binding.
            level (int): Share level filter; only managers at this level are returned.

        Returns:
            list[dict[str, Any]]: List of manager entries as dictionaries.
        """
        data = await self._post_form(
            DEVICE_SHARED_MANAGER_PATH,
            {"bindUserId": bind_user_id, "level": level},
        )
        return self._payload_list(data, DEVICE_SHARED_MANAGER_PATH)

    async def async_remove_shared_access(
        self,
        *,
        bind_user_id: str,
        device_id: str | int,
    ) -> dict[str, Any]:
        """Remove a single shared device access.

        Parameters:
            bind_user_id: User ID whose access is being removed.
            device_id: Device identifier.

        Returns:
            dict: Backend response data.
        """
        return await self._post_form(
            DEVICE_SHARED_REMOVE_PATH,
            {"bindUserId": bind_user_id, "deviceId": str(device_id)},
        )

    async def async_remove_all_shared_access(
        self,
        *,
        bind_user_id: str,
        level: int = 0,
    ) -> dict[str, Any]:
        """Remove all shared access entries for a user at the specified share level.

        Parameters:
            bind_user_id (str): ID of the user whose shared access entries will be
            removed.
            level (int): Share level to remove (defaults to 0).

        Returns:
            dict: Backend response data.
        """
        return await self._post_form(
            DEVICE_SHARED_REMOVE_ALL_PATH,
            {"bindUserId": bind_user_id, "level": level},
        )

    async def async_check_system_bound(
        self,
        *,
        bind_key: str,
        device_sn: str,
        guid: str,
    ) -> dict[str, Any]:
        """Return whether the bind key, serial, and GUID identify a bound system.

        Parameters:
            bind_key (str): Device bind key.
            device_sn (str): Device serial number.
            guid (str): Device GUID.

        Returns:
            dict: Backend response data from the system existence endpoint.
        """
        return await self._get_json(
            SYSTEM_EXIST_PATH,
            params={"bindKey": bind_key, "deviceSn": device_sn, "guid": guid},
        )

    async def async_get_device_bluetooth_key(
        self,
        *,
        device_sn: str,
        guid: str,
    ) -> dict[str, Any]:
        """Fetch the app Bluetooth key payload for a device.

        Mirrors ``DeviceBluetoothApi`` (source-of-truth
        ``device/bluetoothKey``) with request fields ``deviceSn`` and ``guid``.
        The response carries ``bluetoothKey``, ``modelCode`` and ``region`` and
        is HTTP/API-owned because BLE/MQTT decryption must never trigger login or
        reauth themselves.

        Returns:
            dict[str, Any]: Bluetooth-key payload extracted from ``data``.
        """
        data = await self._get_json(
            DEVICE_BLUETOOTH_KEY_PATH,
            {"deviceSn": device_sn, "guid": guid},
        )
        return self._payload_dict(data, DEVICE_BLUETOOTH_KEY_PATH)

    async def async_create_system(self, **kwargs: object) -> dict[str, Any]:
        """Create or configure a system using backend-provided parameters.

        Parameters:
            **kwargs: Arbitrary keyword arguments forwarded directly to the backend API
            as the system creation/configuration payload.

        Returns:
            dict[str, Any]: The backend response data.
        """
        return await self._post_form(SYSTEM_CREATE_PATH, kwargs)

    async def async_modify_device_name(
        self,
        *,
        device_name: str,
        id: str | int,
    ) -> dict[str, Any]:
        """Set the device's display name.

        Parameters:
            device_name (str): New device name.
            id (str | int): Device identifier; converted to string for the request.

        Returns:
            dict[str, Any]: Response data from the backend.
        """
        return await self._post_form(
            SYSTEM_DEVICE_NAME_PATH,
            {"deviceName": device_name, "id": str(id)},
        )

    async def async_modify_pv_name(
        self,
        *,
        device_sn: str,
        index: int,
        name: str,
    ) -> dict[str, Any]:
        """Rename a PV input.

        Parameters:
            device_sn: Device serial number.
            index: PV input index (0-based).
            name: New PV name.

        Returns:
            dict: Backend response data.
        """
        return await self._post_form(
            PV_NAME_PATH,
            {"deviceSn": device_sn, "index": index, "name": name},
        )

    async def async_get_ble_ota_link(
        self,
        *,
        device_sn: str,
        sub_device_sn: str,
        target_firmware_ids: str,
        target_version_id: str,
    ) -> dict[str, Any]:
        """Query BLE OTA link for a sub-device.

        Parameters:
            device_sn: Parent device serial number.
            sub_device_sn: Sub-device serial number.
            target_firmware_ids: Target firmware IDs.
            target_version_id: Target version ID.

        Returns:
            dict: Backend response data.
        """
        return await self._get_json(
            BLE_OTA_LINK_PATH,
            params={
                FIELD_DEVICE_SN: device_sn,
                FIELD_SUB_DEVICE_SN: sub_device_sn,
                FIELD_TARGET_FIRMWARE_IDS: target_firmware_ids,
                FIELD_TARGET_VERSION_ID: target_version_id,
            },
        )

    async def async_download_ble_ota_firmware(
        self, url: str, *, max_bytes: int
    ) -> bytes:
        """Download a bounded firmware image without forwarding API headers."""
        if (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or max_bytes <= 0
        ):
            msg = "Invalid BLE firmware size limit"
            raise ValueError(msg)
        parsed = _firmware_url_parts(url)
        host = parsed.hostname
        assert host is not None
        address = await _firmware_public_address(self._session, host)
        address_host = (
            f"[{address}]" if isinstance(address, IPv6Address) else str(address)
        )
        authority = (
            f"{address_host}:{parsed.port}" if parsed.port is not None else address_host
        )
        pinned_url = urlunsplit((
            parsed.scheme,
            authority,
            parsed.path,
            parsed.query,
            parsed.fragment,
        ))
        permitted_headers = {"accept", "accept-encoding", "content-type", "user-agent"}
        if (
            self._session.auth is not None
            or any(
                name.casefold() not in permitted_headers
                for name in self._session.headers
            )
            or self._session.cookie_jar.filter_cookies(URL(pinned_url))
        ):
            msg = "BLE firmware shared session contains credentials"
            raise JackeryApiError(msg)
        request_headers = {"Host": parsed.netloc, "Accept-Encoding": "identity"}
        if self._session.trust_env:
            request_headers["Authorization"] = ""
        try:  # ruff: ignore[too-many-statements-in-try-clause]
            async with self._session.get(
                pinned_url,
                headers=request_headers,
                server_hostname=host,
                allow_redirects=False,
                timeout=self._policy().timeout(),
            ) as response:
                if response.status != HTTPStatus.OK:
                    msg = "BLE firmware download returned an unexpected status"
                    raise JackeryApiError(msg)
                headers = getattr(response, "headers", {})
                encoding = headers.get("Content-Encoding", "").strip().casefold()
                if encoding not in {"", "identity"}:
                    msg = "BLE firmware download has an unsupported encoding"
                    raise JackeryApiError(msg)
                firmware = await self._read_limited_bytes(response, limit=max_bytes)
                if (
                    response.content_length is not None
                    and len(firmware) != response.content_length
                ):
                    msg = "BLE firmware download has an incomplete length"
                    raise JackeryApiError(msg)
        except (aiohttp.ClientError, TimeoutError, ValueError) as _ignored:
            msg = "BLE firmware download failed"
            raise JackeryApiError(msg) from None
        if not firmware:
            msg = "BLE firmware download is empty"
            raise JackeryApiError(msg)
        return firmware

    async def async_get_ble_ota_versions(self, version_list: object) -> dict[str, Any]:
        """Retrieve available BLE OTA versions for the specified version list.

        Parameters:
            version_list: Device-reported BLE firmware version list.

        Returns:
            dict[str, Any]: Backend response data containing OTA version information.
        """
        if not isinstance(version_list, list):
            msg = "BLE OTA versions must be a list"
            raise TypeError(msg)
        return await self._post_json(BLE_OTA_VERSIONS_PATH, {FIELD_LIST: version_list})

    async def async_start_ota_update(
        self,
        *,
        device_sn: str,
        sub_device_sn: str,
        target_firmware_ids: str,
        target_version_id: str,
    ) -> dict[str, Any]:
        """Initiates an OTA firmware update for a device or its sub-device.

        Parameters:
            device_sn (str): Device serial number.
            sub_device_sn (str): Sub-device serial number; use an empty string for the
            main device.
            target_firmware_ids (str): Comma-separated target firmware IDs or
            identifier accepted by the backend.
            target_version_id (str): Target firmware version ID.

        Returns:
            dict: Backend response data.
        """
        return await self._post_form(
            OTA_UPDATE_PATH,
            {
                FIELD_DEVICE_SN: device_sn,
                FIELD_SUB_DEVICE_SN: sub_device_sn,
                FIELD_TARGET_FIRMWARE_IDS: target_firmware_ids,
                FIELD_TARGET_VERSION_ID: target_version_id,
            },
        )

    async def async_get_charge_report(
        self,
        *,
        device_sn: str,
        page_index: int = 1,
    ) -> dict[str, Any]:
        """Fetch charge report history for a device.

        Parameters:
            device_sn: Device serial number.
            page_index: Page number, starting at 1.

        Returns:
            dict: Charge report payload for the requested page, or an empty dict if no
            payload is present.
        """
        data = await self._get_json(
            CHARGE_REPORT_PATH,
            {"deviceSn": device_sn, "pageIndex": page_index},
        )
        return self._payload_dict(data, CHARGE_REPORT_PATH)

    async def async_get_device_eps_stat(
        self,
        device_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve device EPS input/output energy for a specified period.

        Returns:
            dict: Payload containing aggregated totals (e.g., `totalInEpsEnergy`,
            `totalOutEpsEnergy`), chart series arrays (`x`, `y`, `y1`, `y2`), and, when
            present, an `APP_REQUEST_META` dict with the request parameters used.
        """
        return await self._async_get_device_period_stat(
            DEVICE_EPS_STAT_PATH,
            device_id=device_id,
            query=DevicePeriodQuery(
                date_type=date_type,
                begin_date=begin_date,
                end_date=end_date,
            ),
        )

    async def async_get_today_energy(self, device_sn: str) -> dict[str, Any]:
        """Retrieve today's compact energy KPIs for a device.

        Parameters:
            device_sn (str): Device serial number; sent as the `deviceSn` query
            parameter.

        Returns:
            dict: Parsed JSON response containing KPI fields `de` (battery),
            `dg` (grid import), `dh` (home load), and `ds` (solar energy).
        """
        data = await self._get_json(
            DEVICE_TODAY_ENERGY_PATH,
            params={FIELD_DEVICE_SN: str(device_sn)},
        )
        return self._payload_dict(data, DEVICE_TODAY_ENERGY_PATH)

    async def async_get_portable_ct_stat(
        self,
        device_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """GET /v1/device/stat/ct/statics — portable device CT phase totals.

        Parameters:
            device_id (str | int): Portable device identifier.

        Returns:
            dict: Parsed payload with phase totals (l1, l2, total).
        """
        data = await self._get_json(
            DEVICE_PORTABLE_CT_STAT_PATH,
            params={
                FIELD_DEVICE_ID: str(device_id),
                APP_REQUEST_STAT_TYPE: str(CT_STAT_TYPE_L1),
            },
        )
        return self._payload_dict(data, DEVICE_PORTABLE_CT_STAT_PATH)

    async def async_get_device_socket_statistic(
        self,
        smart_socket_id: str | int,
    ) -> dict[str, Any]:
        """Fetches socket panel totals for the given smart socket.

        The endpoint takes the accessory id alone; it has no period parameters.

        Parameters:
            smart_socket_id (str | int): Smart-socket accessory identifier passed to the
            API.

        Returns:
            dict[str, Any]: The response `data` payload as a dictionary (empty if
            missing or not a dict).
        """
        data = await self._get_json(
            DEVICE_SOCKET_STATISTIC_PATH,
            params={FIELD_SMART_SOCKET_ID: str(smart_socket_id)},
        )
        self.last_device_period_stat_responses[
            f"{DEVICE_SOCKET_STATISTIC_PATH}:{smart_socket_id}:panel"
        ] = data
        return self._payload_dict(data, DEVICE_SOCKET_STATISTIC_PATH)

    async def async_get_device_socket_stat(
        self,
        device_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve socket-chart statistics for a device for a given period.

        If the returned payload is non-empty, the payload will include
        `APP_REQUEST_META` with the request parameters (`dateType`, `beginDate`,
        `endDate`) used to produce the chart (excluding `deviceId`/`systemId`).

        Returns:
            dict: The normalized `data` payload for the device socket chart.
        """
        return await self._async_get_device_period_stat(
            DEVICE_SOCKET_STAT_PATH,
            device_id=device_id,
            query=DevicePeriodQuery(
                date_type=date_type,
                begin_date=begin_date,
                end_date=end_date,
            ),
        )

    async def async_get_home_trends(
        self,
        system_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """GET /v1/device/stat/sys/home/trends — home consumption breakdown."""
        begin_date, end_date = app_period_date_bounds(
            date_type, begin_date=begin_date, end_date=end_date
        )
        params = {
            FIELD_SYSTEM_ID: str(system_id),
            APP_REQUEST_DATE_TYPE: date_type,
            APP_REQUEST_BEGIN_DATE: str(begin_date),
            APP_REQUEST_END_DATE: str(end_date),
        }
        data = await self._get_json(HOME_TRENDS_PATH, params=params)
        payload = dict(self._payload_dict(data, HOME_TRENDS_PATH, require_object=True))
        if payload:
            payload.setdefault(
                APP_REQUEST_META,
                {k: v for k, v in params.items() if k != FIELD_SYSTEM_ID},
            )
        return payload

    async def async_get_battery_trends(
        self,
        system_id: str | int,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """GET /v1/device/stat/sys/battery/trends — battery charge/discharge history."""
        begin_date, end_date = app_period_date_bounds(
            date_type, begin_date=begin_date, end_date=end_date
        )
        params = {
            FIELD_SYSTEM_ID: str(system_id),
            APP_REQUEST_DATE_TYPE: date_type,
            APP_REQUEST_BEGIN_DATE: str(begin_date),
            APP_REQUEST_END_DATE: str(end_date),
        }
        data = await self._get_json(BATTERY_TRENDS_PATH, params=params)
        payload = dict(
            self._payload_dict(data, BATTERY_TRENDS_PATH, require_object=True)
        )
        if payload:
            payload.setdefault(
                APP_REQUEST_META,
                {k: v for k, v in params.items() if k != FIELD_SYSTEM_ID},
            )
        return payload

    async def async_get_symmetry_stat(
        self,
        *,
        device_sn: str,
        portable: bool = False,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve charge and discharge symmetry statistics for a device.

        Parameters:
            device_sn (str): Device serial number.
            portable (bool): Select the Portable App metric lists; defaults to False.
            date_type (str): Period granularity (e.g., "day").
            begin_date (str | None): Start date for the period; computed if None.
            end_date (str | None): End date for the period; computed if None.

        Returns:
            dict[str, Any]: Normalized symmetry statistics payload.
        """
        if not device_sn.strip():
            msg = "Symmetry statistics require a device serial"
            raise JackeryApiError(msg)
        begin, end = app_period_date_bounds(
            date_type,
            begin_date=begin_date,
            end_date=end_date,
        )
        data = await self._get_json(
            SYMMETRY_STAT_PATH,
            params={
                APP_REQUEST_BEGIN_DATE: str(begin),
                APP_REQUEST_DATE_TYPE: date_type,
                FIELD_DEVICE_SN: str(device_sn),
                APP_REQUEST_END_DATE: str(end),
                "negative": SYMMETRY_PORTABLE_NEGATIVE_METRICS
                if portable
                else SYMMETRY_NEGATIVE_METRICS,
                "positive": SYMMETRY_PORTABLE_POSITIVE_METRICS
                if portable
                else SYMMETRY_POSITIVE_METRICS,
            },
        )
        return self._payload_dict(data, SYMMETRY_STAT_PATH)

    async def async_get_cutoff_stat(
        self,
        *,
        device_sn: str,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve cutoff (power outage) statistics for a device over a period.

        Parameters:
            device_sn (str): Device serial number.
            begin_date (str | None): Start date for the period; computed if None.
            end_date (str | None): End date for the period; computed if None.

        Returns:
            dict[str, Any]: Dictionary containing cutoff statistics for the requested
            period.
        """
        begin, end = app_period_date_bounds(
            date_type,
            begin_date=begin_date,
            end_date=end_date,
        )
        params = {
            APP_REQUEST_BEGIN_DATE: str(begin),
            FIELD_DEVICE_SN: str(device_sn),
            APP_REQUEST_END_DATE: str(end),
        }
        data = await self._get_json(CUTOFF_STAT_PATH, params=params)
        payload = dict(self._payload_dict(data, CUTOFF_STAT_PATH))
        payload.setdefault(
            APP_REQUEST_META,
            {
                APP_REQUEST_BEGIN_DATE: str(begin),
                APP_REQUEST_END_DATE: str(end),
            },
        )
        return payload

    async def async_get_soc_stat(
        self,
        *,
        device_id: str | int,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Fetches state-of-charge (SOC) statistics for a device.

        Parameters:
            device_id (str | int): Device identifier.

        Returns:
            dict[str, Any]: Normalized SOC statistics payload.
        """
        data = await self._get_json(
            SOC_STAT_PATH,
            params={FIELD_DEVICE_ID: str(device_id)},
        )
        return self._payload_dict(data, SOC_STAT_PATH)

    async def async_get_carbon_stat(
        self,
        *,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
        device_sn: str,
    ) -> dict[str, Any]:
        """Retrieve carbon offset statistics for the specified device.

        Parameters:
            device_sn (str): Device serial number.

        Returns:
            dict[str, Any]: Normalized carbon statistics payload.
        """
        data = await self._get_json(
            CARBON_STAT_PATH,
            params={FIELD_DEVICE_SN: str(device_sn)},
        )
        return self._payload_dict(data, CARBON_STAT_PATH)

    async def async_get_profit_stat(
        self,
        *,
        device_id: str | int,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve profit and revenue statistics for a device.

        Parameters:
            device_id (str | int): Device identifier.

        Returns:
            dict[str, Any]: Profit statistics payload.
        """
        data = await self._get_json(
            PROFIT_STAT_PATH,
            params={FIELD_DEVICE_ID: str(device_id)},
        )
        return self._payload_dict(data, PROFIT_STAT_PATH)

    async def async_get_box_stat(
        self,
        *,
        device_sn: str,
        date_type: str = DATE_TYPE_DAY,
        begin_date: str | None = None,
        end_date: str | None = None,
        key: str = "",
    ) -> dict[str, Any]:
        """Fetch box electricity statistics for a device.

        ``device/stat`` is the app's generic ``key``-selector electricity
        endpoint; its ``total``/``unit``/``x``/``y`` payload duplicates the typed
        per-metric period stats (pv/battery/home/eps/ct) already surfaced as
        sensors, so it is intentionally NOT wired as an entity — retained and
        covered by an API contract test for source-of-truth completeness.

        Parameters:
            device_sn (str): Device serial number.
            date_type (str): Period granularity (e.g., "day", "month").
            begin_date (str | None): Start date; computed if None.
            end_date (str | None): End date; computed if None.
            key (str): Optional stat key filter; included in the request only if
            non-empty.

        Returns:
            dict[str, Any]: Normalized payload containing the box statistics.
        """
        begin_date, end_date = app_period_date_bounds(
            date_type,
            begin_date=begin_date,
            end_date=end_date,
        )
        params: dict[str, str] = {
            "deviceSn": device_sn,
            APP_REQUEST_DATE_TYPE: date_type,
            APP_REQUEST_BEGIN_DATE: str(begin_date),
            APP_REQUEST_END_DATE: str(end_date),
            "key": key or "",
        }
        data = await self._get_json(BOX_STAT_PATH, params=params)
        return self._payload_dict(data, BOX_STAT_PATH)

    async def async_get_smart_schedule_prediction(
        self,
        *,
        system_id: str | int,
    ) -> dict[str, Any]:
        """Retrieve the AI smart schedule prediction for the specified system.

        Parameters:
            system_id: Identifier of the system to retrieve the prediction for.

        Returns:
            dict: Smart schedule prediction payload returned by the backend.
        """
        data = await self._get_json(
            SMART_SCHEDULE_PATH,
            params={FIELD_SYSTEM_ID: str(system_id)},
        )
        projected = self._payload_dict(data, SMART_SCHEDULE_PATH)
        return await self._async_owned_http_response(
            projected, data, SMART_SCHEDULE_PATH, {FIELD_SYSTEM_ID: str(system_id)}
        )

    async def async_get_aiems_mode_status(
        self, *, system_id: str | int
    ) -> dict[str, object]:
        """Return the complete AI-EMS status body for one system."""
        data = await self._get_json(
            AIEMS_MODE_STATUS_PATH,
            params={FIELD_SYSTEM_ID: str(system_id)},
        )
        projected = self._payload_dict(data, AIEMS_MODE_STATUS_PATH)
        return await self._async_owned_http_response(
            projected, data, AIEMS_MODE_STATUS_PATH, {FIELD_SYSTEM_ID: str(system_id)}
        )

    async def async_get_aiems_energy_prediction(
        self, *, system_id: str | int
    ) -> dict[str, Any]:
        """Return the complete 2.4.2 forecast body for one system."""
        data = await self._get_json(
            AIEMS_ENERGY_PREDICTION_PATH,
            params={FIELD_SYSTEM_ID: str(system_id)},
        )
        projected = self._payload_dict(data, AIEMS_ENERGY_PREDICTION_PATH)
        return await self._async_owned_http_response(
            projected,
            data,
            AIEMS_ENERGY_PREDICTION_PATH,
            {FIELD_SYSTEM_ID: str(system_id)},
        )

    async def async_set_single_mode(
        self,
        *,
        system_id: str | int,
        single_price: float | str,
        currency: str,
    ) -> bool:
        """Set the system's fixed electricity price for dynamic pricing mode.

        Parameters:
            single_price (float | str): Price value that must be greater than or equal
            to 0; will be formatted to at most four decimal places before sending.
            currency (str): Non-empty currency code or label.

        Returns:
            `true` if the backend indicates the change was accepted, `false` otherwise.

        Raises:
            JackeryApiError: If `single_price` is negative or `currency` is empty.
        """
        try:
            price = float(single_price)
        except ValueError as err:
            msg = "single_price must be a valid number"
            raise JackeryApiError(
                msg,
            ) from err
        except TypeError as err:
            msg = "single_price must be a valid number"
            raise JackeryApiError(
                msg,
            ) from err
        if not (price >= 0):
            msg = "single_price must be >= 0"
            raise JackeryApiError(msg)
        cur = str(currency or "").strip()
        if not cur:
            msg = "currency must be a non-empty string"
            raise JackeryApiError(msg)
        # Keep stable decimal formatting for backend parsing.
        price_text = f"{price:.4f}".rstrip("0").rstrip(".")
        data = await self._post_form(
            SAVE_SINGLE_MODE_PATH,
            {
                FIELD_SYSTEM_ID: str(system_id),
                FIELD_SINGLE_PRICE: price_text,
                FIELD_CURRENCY: cur,
            },
        )
        # Endpoint can return bool or null-like payload depending on backend.
        # Only explicit false markers (False, "false", 0) indicate failure.
        value = data.get(FIELD_DATA)
        return not (value is False or value in {"false", 0})

    async def async_set_dynamic_mode(
        self,
        *,
        system_id: str | int,
        platform_company_id: int | str,
        system_region: str,
    ) -> bool:
        """Enable or update dynamic pricing mode for a system.

        Parameters:
            system_id (str | int): Identifier of the target system.
            platform_company_id (int): Platform company identifier required by the API.
            system_region (str): Region code for the system; must be a non-empty string.

        Returns:
            True if the server accepted the change, False otherwise.

        Raises:
            JackeryApiError: If `system_region` is empty.
        """
        company_id = first_nonblank_int(platform_company_id)
        if company_id is None:
            msg = "platform_company_id must be an integer"
            raise JackeryApiError(msg)
        region = str(system_region or "").strip()
        if not region:
            msg = "system_region must be a non-empty string"
            raise JackeryApiError(msg)
        data = await self._post_form(
            SAVE_DYNAMIC_MODE_PATH,
            {
                FIELD_SYSTEM_ID: str(system_id),
                FIELD_PLATFORM_COMPANY_ID: company_id,
                FIELD_SYSTEM_REGION: region,
            },
        )
        # Endpoint can return bool or null-like payload depending on backend.
        # Only explicit false markers (False, "false", 0) indicate failure.
        value = data.get(FIELD_DATA)
        return not (value is False or value in {"false", 0})

    async def async_get_dynamic_price_login_url(
        self,
        *,
        platform_company_id: int,
        system_id: str | int,
    ) -> dict[str, Any]:
        """Return the login URL payload for the dynamic pricing platform.

        Returns:
            dict: Payload containing the login URL and related metadata.
        """
        data = await self._get_json(
            DYNAMIC_PRICE_LOGIN_URL_PATH,
            {"platformCompanyId": platform_company_id, "systemId": str(system_id)},
        )
        return self._payload_dict(data, DYNAMIC_PRICE_LOGIN_URL_PATH)

    async def async_get_device_currency(self, device_id: str | int) -> dict[str, Any]:
        """Get the currency configuration for a device.

        Returns:
            dict[str, Any]: The currency configuration payload for the device.
        """
        data = await self._get_json(
            DEVICE_CURRENCY_PATH,
            params={FIELD_DEVICE_ID: str(device_id)},
        )
        return self._payload_dict(data, DEVICE_CURRENCY_PATH)

    async def async_save_contract_auth(
        self,
        *,
        contract_id: str,
        custom_id: str,
        platform_company_id: int,
        system_id: str | int,
    ) -> dict[str, Any]:
        """Save a contract authorization record for dynamic pricing.

        Parameters:
            contract_id (str): Identifier of the contract to save.
            custom_id (str): Client/custom identifier associated with the contract.
            platform_company_id (int): Platform company identifier used by the
            dynamic-pricing service.
            system_id (str | int): System identifier; will be converted to a string in
            the request payload.

        Returns:
            dict[str, Any]: The JSON response returned by the API.
        """
        return await self._post_form(
            SAVE_CONTRACT_AUTH_PATH,
            {
                "contractId": contract_id,
                "customId": custom_id,
                "platformCompanyId": platform_company_id,
                "systemId": str(system_id),
            },
        )

    async def async_get_contract_list(
        self,
        *,
        customer_number: str,
        platform_company_id: int,
    ) -> list[dict[str, Any]]:
        """Retrieve the list of available dynamic-pricing contracts for a customer.

        Parameters:
            customer_number (str): Customer number used to query contracts.
            platform_company_id (int): Platform company identifier that scopes the
            contract list.

        Returns:
            list[dict[str, Any]]: Contract objects extracted from the response payload.
        """
        data = await self._get_json(
            CONTRACT_LIST_PATH,
            {
                "customerNumber": customer_number,
                "platformCompanyId": platform_company_id,
            },
        )
        return self._payload_list(data, CONTRACT_LIST_PATH)

    async def async_cancel_contract_auth(
        self,
        *,
        platform_company_id: int,
        system_id: str | int,
    ) -> dict[str, Any]:
        """Cancel a platform company's contract authorization for a system.

        Parameters:
            platform_company_id (int): Identifier of the platform company owning the
            contract.
            system_id (str | int): Identifier of the target system; will be sent as a
            string.

        Returns:
            dict[str, Any]: Parsed JSON response from the cancel contract API.
        """
        return await self._post_form(
            CANCEL_CONTRACT_PATH,
            {
                "platformCompanyId": platform_company_id,
                "systemId": str(system_id),
            },
        )

    async def async_get_dynamic_price(self, system_id: str | int) -> dict[str, Any]:
        """Fetch dynamic pricing configuration for the given system.

        Returns:
            dict: The dynamic pricing configuration payload extracted from the service
            response.
        """
        data = await self._get_json(
            DYNAMIC_PRICE_PATH,
            params={FIELD_SYSTEM_ID: str(system_id)},
        )
        return self._payload_dict(data, DYNAMIC_PRICE_PATH)

    async def async_save_location_id(self, *, connect_token: str) -> dict[str, Any]:
        """Save Flatpeak location ID using the provided connect token.

        Parameters:
            connect_token (str): Flatpeak connect token used to save/associate the
            location ID.

        Returns:
            dict[str, Any]: Parsed JSON response from the API.
        """
        return await self._post_form(
            SAVE_LOCATION_ID_PATH,
            {"connectToken": connect_token},
        )

    async def async_save_tou_plan(
        self,
        *,
        device_id: str | int,
        tasks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Save a Time-of-Use (TOU) schedule for a device.

        Parameters:
            device_id (str | int): Device identifier to which the TOU plan will be
            applied.
            tasks (list[dict[str, Any]]): List of TOU task objects formatted for the
            API.

        Returns:
            dict[str, Any]: Parsed JSON response from the API.
        """
        return await self._post_json(
            SAVE_TOU_PLAN_PATH,
            {"deviceId": str(device_id), "tasks": tasks},
        )

    async def async_query_tou_plan(self, *, device_id: str | int) -> dict[str, Any]:
        """Retrieve the Time-of-Use (TOU) schedule for the given device.

        Returns:
            dict: The TOU schedule payload returned by the API.
        """
        data = await self._get_json(
            QUERY_TOU_PLAN_PATH,
            params={FIELD_DEVICE_ID: str(device_id)},
        )
        projected = self._payload_dict(data, QUERY_TOU_PLAN_PATH)
        return await self._async_owned_http_response(
            projected, data, QUERY_TOU_PLAN_PATH, {FIELD_DEVICE_ID: str(device_id)}
        )

    async def async_get_currency_list(self) -> list[dict[str, Any]]:
        """Retrieve the list of available currencies.

        Returns:
            list[dict[str, Any]]: The list of currency records extracted from the API
            payload.
        """
        data = await self._get_json(CURRENCY_LIST_PATH)
        return self._payload_list(data, CURRENCY_LIST_PATH)

    async def async_bind_currency(
        self,
        *,
        currency: str,
        device_id: str | int,
        system_id: str | int,
    ) -> dict[str, Any]:
        """Bind a currency to a specific device and system.

        Parameters:
            currency (str): Currency code or identifier to bind.
            device_id (str | int): Device identifier; will be sent as a string.
            system_id (str | int): System identifier; will be sent as a string.

        Returns:
            dict: Server response JSON.
        """
        return await self._post_form(
            BIND_CURRENCY_PATH,
            {
                "currency": currency,
                "deviceId": str(device_id),
                "systemId": str(system_id),
            },
        )

    async def async_get_shelly_devices(self) -> list[dict[str, Any]]:
        """Retrieve a normalized list of Shelly devices linked to the account.

        Accepts multiple backend response shapes for the `data` field: a list of device
        dicts; a dict containing `boundDevices` or `devices` lists; or a single device
        dict identified by `deviceId`. Non-dict entries are ignored.

        Returns:
            A list of Shelly device objects; empty list if none are present.
        """
        data = await self._get_json(SHELLY_DEVICES_PATH)
        raw = data.get(FIELD_DATA)
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict)]
        if isinstance(raw, dict):
            bound_devices = raw.get("boundDevices")
            if isinstance(bound_devices, list):
                return [item for item in bound_devices if isinstance(item, dict)]
            devices = raw.get("devices")
            if isinstance(devices, list):
                return [item for item in devices if isinstance(item, dict)]
            if raw.get(FIELD_DEVICE_ID) is not None:
                return [raw]
        return []

    async def async_get_shelly_realtime_power(
        self,
        device_id: str | int,
    ) -> dict[str, Any]:
        """Fetches realtime power metrics for a Shelly accessory linked to the account.

        Parameters:
            device_id (str | int): The Shelly device identifier.

        Returns:
            dict: The response `data` object parsed as a dictionary (empty dict if the
            payload is missing or not a dict).
        """
        data = await self._get_json(
            SHELLY_REALTIME_POWER_PATH,
            params={FIELD_DEVICE_ID: str(device_id)},
        )
        return self._payload_dict(data, SHELLY_REALTIME_POWER_PATH)

    async def async_control_shelly_device(
        self,
        device_id: str | int,
        *,
        action: str,
        function: str,
        control_allowed: bool = True,
    ) -> bool:
        """Send a control command to a Shelly device.

        Parameters:
            device_id (str | int): Identifier of the Shelly device to control.
            action (str): Action name to perform as provided by the Shelly app.
            function (str): Function name associated with the action as provided by the
            Shelly app.
            control_allowed (bool): If `False`, the call will raise a `JackeryApiError`
            and no request will be sent.

        Returns:
            bool: `true` if the backend indicates the control request was accepted,
            `false` otherwise.

        Raises:
            JackeryApiError: If `control_allowed` is `False`.
        """
        if not control_allowed:
            msg = "Shelly control is not allowed for this device"
            raise JackeryApiError(msg)
        data = await self._post_json(
            SHELLY_CONTROL_PATH,
            {
                FIELD_DEVICE_ID: str(device_id),
                FIELD_ACTION: str(action),
                FIELD_FUNCTION: str(function),
            },
        )
        return _data_field_accepted(data)

    async def async_get_shelly_auth_url(self) -> dict[str, Any]:
        """Retrieve the Shelly OAuth URL and redirect state.

        Returns:
            dict: Contains `authUrl` (str) and `state` (str) for the Shelly OAuth
            redirect flow.
        """
        data = await self._post_form(SHELLY_AUTH_URL_PATH, {})
        return self._payload_dict(data, SHELLY_AUTH_URL_PATH)

    async def async_unbind_shelly_device(
        self,
        binding_id: int | str,
        device_id: str | int,
    ) -> bool:
        """Unbind a Shelly device from the user's Shelly binding list.

        Parameters:
            binding_id (int | str): Binding identifier from the Shelly devices list.
            device_id (str | int): Shelly device identifier to unbind.

        Returns:
            bool: True if the backend accepted the unbind request, False otherwise.
        """
        data = await self._post_form(
            SHELLY_UNBIND_DEVICE_PATH,
            {
                "bindingId": str(binding_id),
                FIELD_DEVICE_ID: str(device_id),
            },
        )
        return _data_field_accepted(data)

    async def async_unbind_shelly_account(self) -> bool:
        """Unbinds the Shelly account associated with the current user.

        Returns:
            True if the account unbind succeeded, False otherwise.
        """
        data = await self._post_form(SHELLY_UNBIND_ACCOUNT_PATH, {})
        payload = self._payload_dict(data, SHELLY_UNBIND_ACCOUNT_PATH)
        return payload.get("success") is True

    async def async_get_shelly_binding_failures(
        self,
        state: str = "",
    ) -> dict[str, Any]:
        """Retrieve a summary of Shelly binding failures.

        Parameters:
            state (str): Optional state filter to narrow the binding failures query.

        Returns:
            dict: Response payload containing `bindCount` (int), `failedDeviceSns`
            (list[str]), and `successDeviceSns` (list[str]).
        """
        params: dict[str, str] = {"state": state or ""}
        data = await self._get_json(SHELLY_BINDING_FAILURES_PATH, params=params)
        return self._payload_dict(data, SHELLY_BINDING_FAILURES_PATH)

    async def async_add_accessories(
        self,
        *,
        devices: Sequence[Mapping[str, Any]],
        parent_device_id: str | int,
    ) -> dict[str, Any]:
        """Add smart accessories to a parent device.

        Parameters:
            devices: App-shaped accessory descriptors.
            parent_device_id: Parent device identifier.

        Returns:
            dict: The normalized response payload.
        """
        data = await self._post_json(
            ACCESSORIES_PATH,
            {
                "devices": [dict(device) for device in devices],
                "parentDeviceId": str(parent_device_id),
            },
        )
        return self._payload_dict(data, ACCESSORIES_PATH)

    async def async_remove_accessory(
        self, *, accessory_id: str | int
    ) -> dict[str, Any]:
        """Remove one smart accessory by its backend identifier."""
        data = await self._delete_json(
            ACCESSORIES_PATH,
            {"id": str(accessory_id)},
        )
        return self._payload_dict(data, ACCESSORIES_PATH)

    async def async_check_accessories_exist(self, *, devices: str) -> dict[str, Any]:
        """Determine accessory existence for the specified device IDs.

        Parameters:
            devices (str): Comma-separated device IDs to check.

        Returns:
            dict[str, Any]: Mapping of each device ID to the existence information
            returned by the backend.

        Note:
            Orphaned accessory-existence endpoint; covered by a contract test rather
            than surfaced as an entity.
        """
        data = await self._get_json(ACCESSORIES_EXIST_PATH, params={"devices": devices})
        return self._optional_object_payload(data, ACCESSORIES_EXIST_PATH)

    async def async_get_accessories_list(
        self,
        device_id: str | int,
    ) -> list[dict[str, Any]]:
        """List accessories for a device.

        Parameters:
            device_id (str | int): Identifier of the device whose accessories will be
            listed.

        Returns:
            list[dict[str, Any]]: List of accessory entries as dictionaries from the
            API response.
        """
        data = await self._get_json(
            ACCESSORIES_LIST_PATH,
            params={FIELD_DEVICE_ID: str(device_id)},
        )
        return self._payload_list(data, ACCESSORIES_LIST_PATH)

    async def async_set_accessories_name(
        self,
        *,
        device_name: str,
        id: str | int,
    ) -> dict[str, Any]:
        """Set the display name for an accessory.

        Parameters:
            device_name (str): New accessory name.
            id (str | int): Accessory identifier; will be sent as a string.

        Returns:
            dict: JSON response from the backend.
        """
        return await self._post_json(
            ACCESSORIES_NAME_PATH,
            {"deviceName": device_name, "id": str(id)},
        )

    async def async_check_jackery_accessories_exist(
        self,
        *,
        device_sn_infos: str,
    ) -> dict[str, Any]:
        """Return whether accessories exist for the provided device serials.

        Parameters:
            device_sn_infos (str): Device serial number info string as accepted by the
            API.

        Returns:
            dict: The API response payload for the existence check.

        Note:
            Orphaned Jackery-accessory-existence endpoint; covered by a contract test
            rather than surfaced as an entity.
        """
        data = await self._get_json(
            ACCESSORIES_JACKERY_EXIST_PATH,
            params={"deviceSnInfos": device_sn_infos},
        )
        return self._payload_dict(data, ACCESSORIES_JACKERY_EXIST_PATH)

    async def async_sync_smart_accessories(
        self,
        *,
        parent_device_id: str | int | None = None,
        dev_type: int | None = None,
        devices: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Synchronize smart accessories data.

        Mirrors ``SynchronizeSmartAccessoriesDataApi``. The endpoint accepts a
        request body with ``parentDeviceId``, ``devType`` and a ``devices`` list
        containing app-shaped accessory descriptors (``deviceSn``, ``scanName``,
        ``subType``, ``typeName``, ``bindKey``, ``deviceName``). Existing callers
        may still perform the historical account-wide sync by passing no body.

        Returns:
            dict: Backend response data.
        """
        payload: dict[str, Any] = {}
        if parent_device_id is not None:
            payload["parentDeviceId"] = str(parent_device_id)
        if dev_type is not None:
            payload["devType"] = dev_type
        if devices is not None:
            payload["devices"] = [dict(device) for device in devices]
        return await self._post_json(ACCESSORIES_SYNC_PATH, payload)

    async def async_bind_accessories(
        self,
        *,
        accessories: Sequence[Mapping[str, Any]],
        parent_device_sn: str | None = None,
        parent_model_code: int | None = None,
    ) -> dict[str, Any]:
        """Bind one or more smart accessories to a parent device.

        Mirrors ``DeviceAccessoriesBindApi`` (source-of-truth
        ``device/accessories/bind``), a POST carrying ``accessories``,
        ``parentDeviceSn`` and ``parentModelCode`` in the request body.

        Parameters:
            accessories: Accessory descriptors to bind, passed through
                unmodified.
            parent_device_sn: Optional parent device serial number.
            parent_model_code: Optional parent device model code.

        Returns:
            dict: Backend response data.

        Note:
            Orphaned accessory-bind endpoint; covered by a contract test
            rather than surfaced as an entity (RQ-4 config-flow wiring is
            gated on live verification). ``AccessoryItem`` fields
            ``deviceSn``, ``devType``, ``subType``, ``scanName``, ``bindKey``,
            ``params`` and ``modelCode`` are confirmed by the decompiled DTO
            and ``docs/APP_2_4_2_fields.csv:518-524``. Hardware binding and
            provisioning remain separate from this request contract.
        """
        payload: dict[str, Any] = {
            "accessories": [dict(item) for item in accessories],
        }
        if parent_device_sn is not None:
            payload["parentDeviceSn"] = parent_device_sn
        if parent_model_code is not None:
            payload["parentModelCode"] = parent_model_code
        return await self._post_json(ACCESSORIES_BIND_PATH, payload)

    async def async_unbind_accessories(
        self,
        *,
        bind_ids: Sequence[str],
    ) -> dict[str, Any]:
        """Unbind smart accessories from their parent device by bind ids.

        Returns:
            dict: Backend response whose ``data`` carries ``successCount``,
            ``failCount`` and ``failItems`` (``bindId``, ``errorCode``,
            ``errorMsg``) per the 2.4.0 DeviceAccessoriesUnbindApi result.
        """
        return await self._post_json(
            ACCESSORIES_UNBIND_PATH,
            {"bindIds": [str(item) for item in bind_ids]},
        )

    async def async_check_scannable_accessories(
        self,
        *,
        devices: Sequence[Mapping[str, Any]],
        parent_model_code: int | None = None,
    ) -> dict[str, Any]:
        """Check which scanned accessories are bindable to a parent device.

        Mirrors ``DeviceAccessoriesScannableApi`` (source-of-truth
        ``device/accessories/scannable``), a POST carrying ``devices`` and
        ``parentModelCode`` in the request body.

        Parameters:
            devices: Scanned device descriptors to check, passed through
                unmodified.
            parent_model_code: Optional parent device model code.

        Returns:
            dict: Backend response data.

        Note:
            Orphaned accessory-scannable endpoint; covered by a contract
            test rather than surfaced as an entity (RQ-4 config-flow wiring
            is gated on live verification). ``RequestBean`` is not in any
            source-of-truth field catalog, so the descriptor shape
            (``deviceSn``, ``bindKey``, ``modelCode``, ``scanName``) is
            inferred from the decompiled DTO rather than catalog-confirmed.
        """
        payload: dict[str, Any] = {"devices": [dict(item) for item in devices]}
        if parent_model_code is not None:
            payload["parentModelCode"] = parent_model_code
        return await self._post_json(ACCESSORIES_SCANNABLE_PATH, payload)

    async def async_get_sub_shadow(
        self,
        *,
        dev_type: str,
        device_sn: str,
        sub_device_sn: str,
    ) -> dict[str, Any]:
        """Retrieve the property shadow for a sub-device.

        Parameters:
            dev_type (str): Device type identifier.
            device_sn (str): Parent device serial number.
            sub_device_sn (str): Sub-device serial number.

        Returns:
            dict[str, Any]: Shadow payload for the specified sub-device.
        """
        data = await self._get_json(
            SUB_SHADOW_PATH,
            {
                "devType": dev_type,
                "deviceSn": device_sn,
                "subDeviceSn": sub_device_sn,
            },
            retry_transport_once=True,
        )
        payload = data.get(FIELD_DATA)
        rows = (
            [item for item in payload if item is not None]
            if isinstance(payload, list)
            else []
        )
        if rows and all(
            isinstance(item, dict) and "name" in item and "value" in item
            for item in rows
        ):
            # Skip only null gaps in App PropertyBean lists; preserve the
            # existing name coercion and last-value-wins projection.
            projected = {str(item["name"]): item["value"] for item in rows}
        else:
            projected = self._payload_dict(data, SUB_SHADOW_PATH)
        return await self._async_owned_http_response(
            projected,
            data,
            SUB_SHADOW_PATH,
            {"devType": dev_type, "deviceSn": device_sn, "subDeviceSn": sub_device_sn},
        )

    async def async_get_system_shadow(
        self,
        *,
        device_sn: str,
        diy_sn: str,
    ) -> dict[str, Any]:
        """Retrieve the system property shadow for a device.

        Parameters:
            device_sn (str): Device serial number.
            diy_sn (str): DIY device serial number.

        Returns:
            dict[str, Any]: System shadow data.
        """
        data = await self._get_json(
            SYSTEM_SHADOW_PATH,
            {"deviceSn": device_sn, "diySn": diy_sn},
        )
        projected = self._payload_dict(data, SYSTEM_SHADOW_PATH)
        return await self._async_owned_http_response(
            projected,
            data,
            SYSTEM_SHADOW_PATH,
            {"deviceSn": device_sn, "diySn": diy_sn},
        )

    async def async_get_notify_list(
        self,
        *,
        current_time: int = 0,
        device_sn: str = "",
        page_no: int = 1,
        page_size: int = 20,
    ) -> list[dict[str, Any]]:
        """Retrieve a paginated list of push notifications.

        Parameters:
            current_time (int): Current timestamp in milliseconds (Unix ms) used for
            server-side filtering.
            device_sn (str): Device serial number to filter notifications; empty string
            for no filtering.
            page_no (int): 1-based page number to retrieve.
            page_size (int): Number of items per page.

        Returns:
            list[dict[str, Any]]: List of notification entries represented as
            dictionaries.
        """
        params: dict[str, Any] = {
            "currentTime": current_time,
            "deviceSn": device_sn,
            "pageNo": page_no,
            "pageSize": page_size,
        }
        data = await self._get_json(NOTIFY_LIST_PATH, params=params)
        return self._payload_list(data, NOTIFY_LIST_PATH)

    async def async_get_unread_count(self) -> dict[str, Any]:
        """Retrieve unread notification counts.

        Returns:
            dict[str, Any]: Mapping of unread count fields from the response (for
            example, total unread count and related metadata).
        """
        data = await self._get_json(UNREAD_COUNT_PATH)
        return self._payload_dict(data, UNREAD_COUNT_PATH)

    async def async_set_push_config(self, *, set: int) -> dict[str, Any]:
        """Set the device's push configuration on the server.

        Parameters:
            set (int): Integer configuration value accepted by the app API.

        Returns:
            dict[str, Any]: Response data returned by the backend.
        """
        return await self._post_form(PUSH_CONFIG_SET_PATH, {"set": set})

    async def async_get_push_config(self) -> dict[str, Any]:
        """Get push notification configuration.

        Returns:
            dict: Push configuration data.
        """
        data = await self._get_json(PUSH_CONFIG_GET_PATH)
        return self._payload_dict(data, PUSH_CONFIG_GET_PATH)

    async def async_check_smart_mode_set(
        self,
        *,
        device_id: str | int,
        system_id: str | int,
    ) -> dict[str, Any]:
        """Determine whether smart mode is configured for the given device and system.

        Parameters:
            device_id (str | int): Device identifier.
            system_id (str | int): System identifier.

        Returns:
            dict[str, Any]: Smart mode check result as a dictionary.
        """
        data = await self._post_json(
            SMART_MODE_CHECK_PATH,
            {FIELD_DEVICE_ID: str(device_id), FIELD_SYSTEM_ID: str(system_id)},
        )
        return self._payload_dict(data, SMART_MODE_CHECK_PATH)

    async def async_get_smart_mode_info(self, system_id: str | int) -> dict[str, Any]:
        """Retrieve smart mode configuration for the specified system.

        Parameters:
            system_id (str | int): Identifier of the system to fetch configuration for.

        Returns:
            dict[str, Any]: Dictionary containing the smart mode configuration for the
            system.
        """
        data = await self._get_json(
            SMART_MODE_INFO_PATH,
            params={FIELD_SYSTEM_ID: str(system_id)},
        )
        projected = self._payload_dict(data, SMART_MODE_INFO_PATH)
        return await self._async_owned_http_response(
            projected, data, SMART_MODE_INFO_PATH, {FIELD_SYSTEM_ID: str(system_id)}
        )

    async def async_start_smart_mode(self, system_id: str | int) -> dict[str, Any]:
        """Enable smart mode for the specified system.

        Parameters:
            system_id (str | int): Identifier of the target system.

        Returns:
            dict[str, Any]: Backend response data.
        """
        return await self._post_form(
            SMART_MODE_START_PATH,
            {FIELD_SYSTEM_ID: str(system_id)},
        )

    async def async_check_app_version(
        self,
        *,
        type: str = APP_VERSION_QUERY_TYPE,
        version_name: str = APP_VERSION_QUERY_NAME,
    ) -> dict[str, Any]:
        """Check whether a newer app version is available.

        Returns:
            dict[str, Any]: Dictionary containing the backend's normalized version
            information.
        """
        params: dict[str, str] = {}
        if type:
            params["type"] = type
        if version_name:
            params["versionName"] = version_name
        data = await self._get_json(APP_VERSION_PATH, params=params or None)
        return self._payload_dict(data, APP_VERSION_PATH)

    async def async_get_banner_list(self) -> list[dict[str, Any]]:
        """Get the list of banner entries from the backend.

        Each item is a dictionary representing a banner and has been normalized via the
        client's payload parser.

        Returns:
            list[dict[str, Any]]: Banner entry dictionaries.
        """
        data = await self._get_json(BANNER_LIST_PATH)
        return self._payload_list(data, BANNER_LIST_PATH)

    async def async_submit_feedback(
        self,
        *,
        contact_info: str,
        content: str,
        device_sn: str = "",
        images: Sequence[tuple[str, bytes, str | None]] = (),
    ) -> dict[str, Any]:
        """Send user feedback to the backend.

        Parameters:
            contact_info (str): Contact information to include with the feedback.
            content (str): Feedback message.
            device_sn (str): Device serial number to associate with the feedback, if
            any.
            images: Up to three ``(filename, content, content_type)`` image tuples.
                The App 2.4.0 request model declares ``image`` as ``List<File>`` and
                sends every file as a separate multipart part named ``image``.

        Returns:
            dict: Response data returned by the backend.
        """
        if len(images) > _MAX_FEEDBACK_IMAGES:
            msg = "Jackery App 2.4.0 supports at most three feedback images"
            raise JackeryApiError(msg)
        fields: dict[str, Any] = {
            "contactInfo": contact_info,
            "content": content,
            "deviceSn": device_sn,
        }
        multipart_files: tuple[_MultipartFile, ...] = tuple(
            ("image", filename, image, content_type)
            for filename, image, content_type in images
        )
        return await self._post_form(
            FEEDBACK_PATH,
            fields,
            multipart=True,
            multipart_files=multipart_files,
        )

    async def async_get_faq_list(self) -> list[dict[str, Any]]:
        """Retrieve the list of FAQ entries.

        Returns:
            list[dict[str, Any]]: List of FAQ entry objects returned by the backend.
        """
        data = await self._get_json(FAQ_LIST_PATH)
        return self._payload_list(data, FAQ_LIST_PATH)

    async def async_get_faq_answer(self) -> list[dict[str, Any]]:
        """Retrieve FAQ answers from the backend.

        Returns:
            list[dict[str, Any]]: List of FAQ answer entries as dictionaries.
        """
        data = await self._get_json(FAQ_ANSWER_PATH)
        return self._payload_list(data, FAQ_ANSWER_PATH)

    async def async_agree_privacy_consent(
        self,
        *,
        pending_agree_version_ids: Sequence[int],
    ) -> dict[str, Any]:
        """Record agreement to one or more privacy consent versions.

        Parameters:
            pending_agree_version_ids: Numeric privacy version IDs to agree to.

        Returns:
            dict: Response payload returned by the backend.
        """
        return await self._post_json(
            PRIVACY_CONSENT_PATH,
            {
                "pendingAgreeVersionIds": [
                    int(version_id) for version_id in pending_agree_version_ids
                ]
            },
        )

    async def async_check_privacy_update(self) -> dict[str, Any]:
        """Determine whether the backend requires an updated privacy consent.

        Returns:
            dict: Server response containing privacy update information, including
            whether an update is required and any related metadata.
        """
        data = await self._get_json(PRIVACY_CHECK_PATH)
        return self._payload_dict(data, PRIVACY_CHECK_PATH)

    async def async_get_product_instruction(
        self,
        *,
        dev_sn: str,
        type: str = "",
    ) -> dict[str, Any]:
        """Retrieve product instructions for a given device.

        Parameters:
            dev_sn (str): Device serial number used to query instructions.
            type (str): Optional instruction type filter; when empty, no type filter is
            applied.

        Returns:
            dict[str, Any]: Normalized instruction payload returned by the backend.
        """
        params: dict[str, str] = {"devSn": dev_sn, "type": type or ""}
        data = await self._get_json(INSTRUCTION_PATH, params=params)
        return self._payload_dict(data, INSTRUCTION_PATH)

    async def async_get_zone_list(self) -> list[dict[str, Any]]:
        """Retrieve the list of country/zone entries for DIY devices.

        Returns:
            list[dict[str, Any]]: Zone entry dictionaries returned by the backend.
        """
        data = await self._get_json(ZONE_LIST_PATH)
        return self._payload_list(data, ZONE_LIST_PATH)

    async def async_get_gcs_list(self, *, country: str) -> list[dict[str, Any]]:
        """Retrieve grid-connection standards for a country.

        Parameters:
            country (str): Country code.

        Returns:
            list[dict[str, Any]]: List of grid standard entries, each represented as a
            dictionary.
        """
        data = await self._get_json(GCS_LIST_PATH, params={"country": country})
        return self._payload_list(data, GCS_LIST_PATH)

    async def async_get_alarm_detail(self, *, alarm_key: str) -> dict[str, Any]:
        """Retrieve detailed information for a specific alarm.

        Parameters:
            alarm_key (str): Alarm identifier to fetch.

        Returns:
            alarm_detail (dict[str, Any]): Dictionary of alarm detail fields and their
            values.
        """
        data = await self._get_json(ALARM_DETAIL_PATH, params={"alarmKey": alarm_key})
        return self._payload_dict(data, ALARM_DETAIL_PATH)

    async def async_sync_alerts(self, *, content: str, id: str | int) -> dict[str, Any]:
        """Sync device faults and alarms.

        Parameters:
            content: Alert content (JSON).
            id: Device/system identifier.

        Returns:
            dict: Backend response data.
        """
        return await self._post_json(
            ALERT_SYNC_PATH,
            {"content": content, "id": str(id)},
        )

    async def async_sync_offline_statistics(self, body: Mapping[str, Any]) -> bool:
        """Upload an original offline device body and return its acknowledgement."""
        if not body:
            msg = "Offline statistics sync requires a non-empty device body"
            raise ValueError(msg)
        response = await self._post_json(OFFLINE_STAT_PATH, dict(body))
        accepted = response.get(FIELD_DATA)
        if not isinstance(accepted, bool):
            msg = "Offline statistics sync returned a non-boolean acknowledgement"
            raise JackeryApiError(msg)
        return accepted

    async def async_upload_power_report(
        self,
        *,
        device_sn: str,
        properties: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Upload a Power3 property report for a device.

        Parameters:
            device_sn (str): Device serial number.
            properties: Property names and values reported by the device.

        Returns:
            dict: Normalized response payload returned by the backend.
        """
        data = await self._post_json(
            POWER3_PATH,
            {"deviceSn": device_sn, "properties": dict(properties)},
        )
        return self._payload_dict(data, POWER3_PATH)

    @staticmethod
    def _select_ota_item(
        items: list[dict[str, Any]],
        device_sn: str,
    ) -> dict[str, Any]:
        """Selects the OTA update entry that matches the given device serial number.

        Searches the provided list of OTA item dictionaries for the first item whose
        `FIELD_DEVICE_SN`
        stringified value equals `device_sn`. If no matching item is found, returns the
        sole anonymous item as a request-scoped fallback; returns an empty dict
        when no suitable item exists.

        Parameters:
            items (list[dict[str, Any]]): List of OTA item dictionaries; each may
            contain `FIELD_DEVICE_SN`.
            device_sn (str): Device serial number to match (compared as a string).

        Returns:
            dict[str, Any]: The matching OTA item, a sole anonymous item, or `{}`
            when the response cannot be assigned to the requested device.
        """
        requested_sn = str(device_sn)
        for item in items:
            if str(item.get(FIELD_DEVICE_SN) or "") == requested_sn:
                return item
        if len(items) == 1 and not items[0].get(FIELD_DEVICE_SN):
            return items[0]
        return {}

    async def _get_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        request_timeout: int | None = None,
        profile: HttpProfile = HttpProfile.DEFAULT,
        retry_transport_once: bool = False,
    ) -> dict[str, Any]:
        """Perform an authenticated GET and return its parsed response.

        Parameters:
            path (str): API path (appended to the base URL).
            params (dict | None): Optional query parameters to include in the request.
            request_timeout (int | None): Override the default request timeout in
            seconds.

        Returns:
            dict: Parsed JSON response body.

        Raises:
            JackeryAuthError: When the response indicates an
            authentication/authorization failure.
            JackeryApiError: For network/timeout errors, non-200 HTTP responses, or
            backend errors.
        """
        token_used = await self._ensure_token()
        request_tokens: set[str] = set()
        debug_params = deepcopy(params)
        url = f"{BASE_URL}{path}"
        policy = self._policy(profile)
        effective_timeout = request_timeout or policy.total_timeout

        def _request_headers() -> dict[str, str]:
            """Build authenticated JSON headers for the current GET attempt."""
            headers = self._headers(with_token=True)
            if token := headers.get(FIELD_TOKEN):
                request_tokens.add(token)
            headers[HTTP_HEADER_CONTENT_TYPE] = HTTP_CONTENT_TYPE_JSON
            return headers

        async def _do() -> tuple[int, Any]:
            """Perform one GET attempt and return status plus decoded JSON."""
            async with self._session.get(
                url,
                params=debug_params,
                headers=_request_headers(),
                timeout=policy.timeout(effective_timeout),
            ) as resp:
                return await self._decode_authenticated_json_attempt(
                    resp,
                    policy=policy,
                )

        started_at = time.monotonic()
        status, data = await self._perform_authenticated_json_request(
            method=HTTP_METHOD_GET,
            path=path,
            request=_do,
            token_used=token_used,
            retry_transport_once=retry_transport_once,
            debug_request_params=debug_params,
            debug_request_tokens=request_tokens,
        )
        debug_response = data.original
        received_at = time.monotonic()
        if path == DEVICE_PROPERTY_PATH and data.property_snapshot is not None:
            context = self._property_request_context.get()
            if (
                context is not None
                and context.active
                and context.task is asyncio.current_task()
                and params is not None
                and str(params.get(FIELD_DEVICE_ID)) == context.owner
            ):
                self._cache_property_snapshot(context, data.property_snapshot)
        debug_sources = self._http_sensitive_sources(token_used, request_tokens)
        code = self._extract_code(data)
        body = data.get(FIELD_DATA)
        _LOGGER.debug(
            "Jackery HTTP RX %s: code=%s in %.2fs, body=%s",
            path,
            code,
            time.monotonic() - started_at,
            _log_body(body),
        )
        await self._emit_payload_debug(
            lambda: self._http_payload_debug(
                request=(HTTP_METHOD_GET, path),
                params=debug_params,
                status=status,
                response=debug_response,
                sensitive_sources=debug_sources,
            ),
        )
        if path == DEVICE_PROPERTY_PATH:
            return _RawPropertyResponse(data, debug_response, received_at)
        return data

    # --- HTTP write endpoints documented in APP_POLLING_MQTT.md --------------
    async def _put_json(
        self,
        path: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Generic JSON PUT helper with token re-login on expiry."""
        token_used = await self._ensure_token()
        request_tokens: set[str] = set()
        debug_body = deepcopy(payload)
        url = f"{BASE_URL}{path}"

        def _request_headers() -> dict[str, str]:
            headers = self._headers(with_token=True)
            if token := headers.get(FIELD_TOKEN):
                request_tokens.add(token)
            headers[HTTP_HEADER_CONTENT_TYPE] = HTTP_CONTENT_TYPE_JSON
            return headers

        async def _do() -> tuple[int, object]:
            async with self._session.put(
                url,
                json=debug_body,
                headers=_request_headers(),
                timeout=_HTTP_POLICY.timeout(),
            ) as resp:
                return await self._decode_authenticated_json_attempt(resp)

        status, data = await self._perform_authenticated_json_request(
            method=HTTP_METHOD_PUT,
            path=path,
            request=_do,
            token_used=token_used,
            debug_request_body=debug_body,
            debug_request_tokens=request_tokens,
        )
        debug_response = data.original
        debug_sources = self._http_sensitive_sources(token_used, request_tokens)
        await self._emit_payload_debug(
            lambda: self._http_payload_debug(
                request=(HTTP_METHOD_PUT, path),
                body=debug_body,
                status=status,
                response=debug_response,
                sensitive_sources=debug_sources,
            )
        )
        return data

    async def async_set_system_name(
        self, system_id: str | int, system_name: str
    ) -> bool:
        """Rename the specified system to the given name.

        Parameters:
            system_id (str | int): Identifier of the system to rename.
            system_name (str): New name for the system; must be a non-empty string.

        Returns:
            bool: `true` if the server acknowledged the rename, `false` otherwise.

        Raises:
            JackeryApiError: If `system_name` is empty after trimming or if the API
            request fails.
        """
        if not system_name or not system_name.strip():
            msg = "system_name must be a non-empty string"
            raise JackeryApiError(msg)
        data = await self._put_json(
            SYSTEM_NAME_PATH,
            {FIELD_SYSTEM_NAME: system_name.strip(), FIELD_ID: str(system_id)},
        )
        return data.get(FIELD_DATA) is True

    # ------------------------------------------------------------------
    # Experimental app-captured writers
    # ------------------------------------------------------------------
    # These endpoints were discovered via PCAPdroid captures but only failed
    # responses have been seen so far. They're kept as best-effort helpers;
    # the integration surfaces the server's full error response so the user
    # can troubleshoot. See const.py for caveats.

    async def _post_form(
        self,
        path: str,
        fields: dict[str, Any],
        *,
        multipart: bool = False,
        multipart_files: Sequence[_MultipartFile] = (),
    ) -> dict[str, Any]:
        """Send a form POST, retrying once after automatic expired-token login.

        Parameters:
            path (str): API endpoint path appended to the base URL.
            fields (dict[str, Any]): Form fields to send; all values will be converted
            to strings.
            multipart (bool): Force a multipart/form-data request body.
            multipart_files: ``(field_name, filename, content, content_type)`` file
                parts. Binary content is never included in payload debug output.

        Returns:
            dict: Parsed JSON response from the API, or a dict containing raw truncated
            text under `FIELD_RAW_TEXT` if JSON decoding fails.

        Raises:
            JackeryApiError: On network/timeout failures, non-200 HTTP status, or when
            the response `code` indicates an error.
            JackeryAuthError: When the response indicates an authentication or
            authorization failure.
        """
        token_used = await self._ensure_token()
        request_tokens: set[str] = set()
        url = f"{BASE_URL}{path}"

        def _request_headers() -> dict[str, str]:
            """Build HTTP headers for a form-encoded POST, including the auth token."""
            headers = self._headers(with_token=True)
            if token := headers.get(FIELD_TOKEN):
                request_tokens.add(token)
            if not multipart:
                headers[HTTP_HEADER_CONTENT_TYPE] = HTTP_CONTENT_TYPE_FORM
            return headers

        body = {k: str(v) for k, v in fields.items()}

        def _request_body() -> dict[str, str] | aiohttp.FormData:
            """Build the configured URL-encoded or multipart form body."""
            if not multipart:
                return body
            form = aiohttp.FormData(default_to_multipart=True)
            for name, value in body.items():
                form.add_field(name, value)
            for name, filename, content, content_type in multipart_files:
                form.add_field(
                    name,
                    content,
                    filename=filename,
                    content_type=content_type,
                )
            return form

        debug_body: dict[str, Any] = dict(body)
        if multipart_files:
            debug_body["_multipart_files"] = [
                {
                    "field": name,
                    "filename": filename,
                    "content_type": content_type,
                    "size": len(content),
                }
                for name, filename, content, content_type in multipart_files
            ]

        async def _do() -> tuple[int, object]:
            async with self._session.post(
                url,
                data=_request_body(),
                headers=_request_headers(),
                timeout=_HTTP_POLICY.timeout(),
            ) as resp:
                return await self._decode_authenticated_json_attempt(resp)

        status, data = await self._perform_authenticated_json_request(
            method=HTTP_METHOD_POST,
            path=path,
            request=_do,
            token_used=token_used,
            debug_request_body=debug_body,
            debug_request_tokens=request_tokens,
        )
        debug_response = data.original
        debug_sources = self._http_sensitive_sources(token_used, request_tokens)
        await self._emit_payload_debug(
            lambda: self._http_payload_debug(
                request=(HTTP_METHOD_POST, path),
                body=debug_body,
                status=status,
                response=debug_response,
                sensitive_sources=debug_sources,
            )
        )
        return data

    def _record_operation_error(
        self, method: str, path: str, err: Exception, *, safe_detail: str | None = None
    ) -> None:
        """Log final transport errors at the HTTP ownership boundary."""
        evidence = getattr(self, "_operation_errors", None)
        if evidence is None:
            evidence = self._operation_errors = OperationErrors(_LOGGER, "http_api")
        evidence.record(
            err,
            operation=method,
            target=path,
            qos=None,
            entry=getattr(self, "dev_mode_entry", None),
            error_text=(
                f"{type(err).__name__}: {safe_detail}"
                if safe_detail is not None
                else None
            ),
        )

    async def async_set_max_power(self, device_id: str | int, max_power: int) -> bool:
        """Set device maximum power through the experimental endpoint.

        Validates that `max_power` is an integer greater than or equal to 0 before
        sending the request.

        Parameters:
            device_id (str | int): Device identifier (serial or numeric id) used by the
            backend.
            max_power (int): Desired maximum power in watts; must be an integer greater
            than or equal to 0.

        Returns:
            bool: `True` if the backend acknowledged success (truthy `FIELD_DATA`),
            `False` otherwise.

        Raises:
            JackeryApiError: If `max_power` is invalid or the API call fails.
        """
        if not isinstance(max_power, int) or max_power < 0:
            msg = "max_power must be a non-negative integer"
            raise JackeryApiError(msg)
        data = await self._post_form(
            MAX_POWER_SAVE_PATH,
            {FIELD_MAX_POWER: max_power, FIELD_DEVICE_ID: str(device_id)},
        )
        return bool(data.get(FIELD_DATA))

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Provide in-memory transport counters for the HTTP API diagnostic sensor.

        Returns:
            dict[str, int]: Physical API/login request attempts, including
            retries; failed attempts include transport, decoding and rejected
            HTTP/API responses. Timeouts and auth retries remain separate.
        """
        return {
            "requests_total": self._requests_total,
            "requests_failed": self._requests_failed,
            "timeouts_total": self._timeouts_total,
            "auth_retries": self._auth_retries,
            "operation_errors": (
                self._operation_errors.snapshot()
                if getattr(self, "_operation_errors", None) is not None
                else {"errors": 0, "last_error": None}
            ),
        }

    def hydrate_mqtt_session(
        self,
        *,
        user_id: str,
        seed_b64: str,
        mac_id: str,
        mac_id_source: str | None = None,
    ) -> None:
        """Restore MQTT session fields from cached values.

        Parameters:
            user_id (str): MQTT user identifier; falsy values are stored as None.
            seed_b64 (str): Base64-encoded MQTT seed; falsy values are stored as None.
            mac_id (str): MQTT MAC identifier; falsy values are stored as None.
            mac_id_source (str | None): Optional source descriptor for the MAC
            identifier; if provided, sets the MAC ID source.
        """
        self._mqtt_user_id = user_id or None
        self._mqtt_seed_b64 = seed_b64 or None
        self._mqtt_mac_id = mac_id or None
        if mac_id_source:
            self._mqtt_mac_id_source = mac_id_source

    def mqtt_session_snapshot(self) -> MqttSessionSnapshot | None:
        """Return a serializable snapshot of the current MQTT session.

        Returns:
            MqttSessionSnapshot if all required fields are present, or None if
            incomplete.
        """
        if not (self._mqtt_user_id and self._mqtt_seed_b64 and self._mqtt_mac_id):
            return None
        return MqttSessionSnapshot(
            user_id=self._mqtt_user_id,
            seed_b64=self._mqtt_seed_b64,
            mac_id=self._mqtt_mac_id,
            mac_id_source=self._mqtt_mac_id_source,
        )

    async def async_get_user_info(self) -> dict[str, Any]:
        """Retrieve the authenticated user's profile information.

        Returns:
            dict[str, Any]: User profile data as returned by the backend.
        """
        data = await self._get_json(USER_INFO_PATH)
        return self._payload_dict(data, USER_INFO_PATH)

    async def async_update_register_id(self, register_id: str) -> dict[str, Any]:
        """POST /v1/auth/updateRegisterId — update push notification registration ID."""
        return await self._post_json(
            UPDATE_REGISTER_ID_PATH,
            {"registerId": register_id},
        )

    # --- legacy fallback ----------------------------------------------------
    async def async_list_devices_legacy(self) -> list[dict[str, Any]]:
        """Fetches the legacy device bind list used by Explorer-series devices.

        Propagates request and authentication failures so discovery can distinguish a
        failed source from an authoritative empty list. The complete raw response is
        retained for the coordinator's schema validation, matching ``system/list``.

        Returns:
            list[dict[str, Any]]: Device objects parsed from the response.

        GET /v1/device/bind/list
        """
        data = await self._get_json(DEVICE_LIST_PATH, retry_transport_once=True)
        self.last_legacy_device_list_response = data
        return self._payload_list(data, DEVICE_LIST_PATH)

    async def async_update_user_info(self, *, nick_name: str) -> dict[str, Any]:
        """Update the user's display name.

        Parameters:
            nick_name (str): New display name; sent to the backend as the `nickName`
            field.

        Returns:
            dict[str, Any]: Decoded backend response data.
        """
        return await self._post_json(MODIFY_INFO_PATH, {"nickName": nick_name})

    async def _delete_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send an authenticated JSON-body DELETE with one automatic re-login."""
        token_used = await self._ensure_token()
        request_tokens: set[str] = set()
        debug_body = deepcopy(payload)
        url = f"{BASE_URL}{path}"

        def _request_headers() -> dict[str, str]:
            """Build authenticated JSON headers for the DELETE request."""
            headers = self._headers(with_token=True)
            if token := headers.get(FIELD_TOKEN):
                request_tokens.add(token)
            headers[HTTP_HEADER_CONTENT_TYPE] = HTTP_CONTENT_TYPE_JSON
            return headers

        async def _do() -> tuple[int, Any]:
            """Perform one DELETE attempt and return its status and body."""
            async with self._session.delete(
                url,
                json=debug_body,
                headers=_request_headers(),
                timeout=_HTTP_POLICY.timeout(),
            ) as resp:
                return await self._decode_authenticated_json_attempt(resp)

        status, data = await self._perform_authenticated_json_request(
            method=_HTTP_METHOD_DELETE,
            path=path,
            request=_do,
            token_used=token_used,
            debug_request_body=debug_body,
            debug_request_tokens=request_tokens,
        )
        debug_response = data.original
        debug_sources = self._http_sensitive_sources(token_used, request_tokens)
        await self._emit_payload_debug(
            lambda: self._http_payload_debug(
                request=(_HTTP_METHOD_DELETE, path),
                body=debug_body,
                status=status,
                response=debug_response,
                sensitive_sources=debug_sources,
            )
        )
        return data

    async def _post_json(
        self, path: str, payload: dict[str, Any]
    ) -> dict[
        str, Any
    ]:  # linear re-login ladder; splitting would thread session state through helpers
        """Generic JSON-body POST with auto re-login on expiry."""
        token_used = await self._ensure_token()
        request_tokens: set[str] = set()
        debug_body = deepcopy(payload)
        url = f"{BASE_URL}{path}"

        def _request_headers() -> dict[str, str]:
            """Build authenticated JSON headers for the current POST attempt."""
            headers = self._headers(with_token=True)
            if token := headers.get(FIELD_TOKEN):
                request_tokens.add(token)
            headers[HTTP_HEADER_CONTENT_TYPE] = HTTP_CONTENT_TYPE_JSON
            return headers

        async def _do() -> tuple[int, Any]:
            """Perform one JSON POST attempt and return status plus decoded JSON."""
            async with self._session.post(
                url,
                json=debug_body,
                headers=_request_headers(),
                timeout=_HTTP_POLICY.timeout(),
            ) as resp:
                return await self._decode_authenticated_json_attempt(resp)

        status, data = await self._perform_authenticated_json_request(
            method=HTTP_METHOD_POST,
            path=path,
            request=_do,
            token_used=token_used,
            debug_request_body=debug_body,
            debug_request_tokens=request_tokens,
        )
        debug_response = data.original
        debug_sources = self._http_sensitive_sources(token_used, request_tokens)
        await self._emit_payload_debug(
            lambda: self._http_payload_debug(
                request=(HTTP_METHOD_POST, path),
                body=debug_body,
                status=status,
                response=debug_response,
                sensitive_sources=debug_sources,
            ),
        )
        return data
