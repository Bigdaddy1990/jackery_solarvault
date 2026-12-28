"""App-compatible codec for ThirdPartMQTTConfig credential fields."""

import base64
import logging
import secrets
from typing import TYPE_CHECKING, Any

from ..const import (
    CONF_THIRD_PARTY_MQTT_ENABLE,
    CONF_THIRD_PARTY_MQTT_IP,
    CONF_THIRD_PARTY_MQTT_PASSWORD,
    CONF_THIRD_PARTY_MQTT_PORT,
    CONF_THIRD_PARTY_MQTT_TOKEN,
    CONF_THIRD_PARTY_MQTT_USERNAME,
    DEFAULT_THIRD_PARTY_MQTT_ENABLE,
    DEFAULT_THIRD_PARTY_MQTT_IP,
    DEFAULT_THIRD_PARTY_MQTT_PASSWORD,
    DEFAULT_THIRD_PARTY_MQTT_PORT,
    DEFAULT_THIRD_PARTY_MQTT_TOKEN,
    DEFAULT_THIRD_PARTY_MQTT_USERNAME,
    FIELD_THIRD_PARTY_MQTT_ENABLE,
    FIELD_THIRD_PARTY_MQTT_IP,
    FIELD_THIRD_PARTY_MQTT_PASSWORD,
    FIELD_THIRD_PARTY_MQTT_PORT,
    FIELD_THIRD_PARTY_MQTT_TOKEN,
    FIELD_THIRD_PARTY_MQTT_USERNAME,
    PAYLOAD_THIRD_PARTY_MQTT_CONFIG,
)
from ..util import safe_bool
from .ble import BLE_AES_IV_LEN, aes_decrypt, aes_encrypt

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER = logging.getLogger(__name__)


class ThirdPartyMqttCodecError(ValueError):
    """App credential codec input is invalid or cannot be decoded."""

    @classmethod
    def invalid_key(cls, operation: str, length: int) -> ThirdPartyMqttCodecError:
        """Build an error for an invalid decoded Bluetooth-key length."""
        return cls(
            "third-party MQTT codec requires a 16-byte decoded bluetoothKey "
            f"for {operation}, got {length} bytes"
        )

    @classmethod
    def invalid_field(cls) -> ThirdPartyMqttCodecError:
        """Build an error for invalid ciphertext or plaintext encoding."""
        return cls("invalid app-encoded third-party MQTT field")


def encode_third_party_mqtt_field(value: str, bluetooth_key: bytes) -> str:
    """Encode one ThirdPartMQTTConfig secret like ``bb/e.d(String)``.

    Smali source:
    ``HomeDeviceController.g1`` runs ``userName``, ``password`` and ``token``
    through ``Lbb/c;->d(String)``. For SolarVault home devices ``bb/e.d``
    performs AES/CBC/PKCS7 with the decoded ``bluetoothKey`` as AES key and IV,
    then Base64-encodes the ciphertext without line wrapping.
    """
    if len(bluetooth_key) != BLE_AES_IV_LEN:
        msg = (
            "third-party MQTT codec requires a 16-byte decoded bluetoothKey "
            f"for bb/e.d(String), got {len(bluetooth_key)} bytes"
        )
        raise ValueError(msg)
    ciphertext = aes_encrypt(value.encode("utf-8"), bluetooth_key, bluetooth_key)
    return base64.b64encode(ciphertext).decode("ascii")


def decode_third_party_mqtt_field(value: str, bluetooth_key: bytes) -> str:
    """Decode one ThirdPartMQTTConfig secret like ``bb/e.c(String)``."""
    if len(bluetooth_key) != BLE_AES_IV_LEN:
        msg = (
            "third-party MQTT codec requires a 16-byte decoded bluetoothKey "
            f"for bb/e.c(String), got {len(bluetooth_key)} bytes"
        )
        raise ValueError(msg)
    try:
        ciphertext = base64.b64decode(value)
        plaintext = aes_decrypt(ciphertext, bluetooth_key, bluetooth_key)
        return plaintext.decode("utf-8")
    except (ValueError, UnicodeDecodeError) as err:
        msg = "invalid app-encoded third-party MQTT field"
        raise ValueError(msg) from err


def generate_third_party_mqtt_token() -> str:
    """Generate a 9-digit numeric token used as the app fallback token.

    Returns:
        str: A 9-character string consisting only of decimal digits (0-9).
    """
    return "".join(str(secrets.randbelow(10)) for _ in range(9))


def _broker_port(options: Mapping[str, Any]) -> int:
    """Return the configured broker port, falling back to the MQTT default.

    A malformed stored value must not abort building the whole config body —
    that would take the device offline over a typo in one option.
    """
    raw = (
        options.get(CONF_THIRD_PARTY_MQTT_PORT, DEFAULT_THIRD_PARTY_MQTT_PORT)
        or DEFAULT_THIRD_PARTY_MQTT_PORT
    )
    try:
        return int(raw)
    except (TypeError, ValueError) as _ignored:
        return DEFAULT_THIRD_PARTY_MQTT_PORT


def third_party_mqtt_config_from_options(
    options: dict[str, Any],
    generated_token: str | None,
) -> dict[str, Any]:
    """Build a device-ready app field mapping for ThirdPartMQTTConfig from Home.

    Assistant options.

    Selects the token from options (trimmed); if that token is empty and
    `generated_token`
    is provided, uses `generated_token`. Local listener options
    (``local_mqtt_*``) are preferred for enable/host/port/user/password and
    the legacy ``third_party_mqtt_*`` values are used as fallback. Maps option
    values into app fields:
    - enable: `1` if configured truthy, else `0`
    - ip: string (empty if absent/falsey)
    - port: integer (defaults if absent/falsey)
    - username/password: strings (empty if absent/falsey)
    - token: selected token

    Parameters:
        options (dict[str, Any]): Home Assistant config-entry options.
        generated_token (str | None): Fallback token to use when the configured token
        is empty.

    Returns:
        dict[str, Any]: Mapping of app field constants to values ready for publishing
        to the device.
    """
    # Kept verbatim — the App feeds a stored token straight back into its
    # UTF-8/AES codec, so trimming it would change the bytes on the wire.
    token = str(
        options.get(CONF_THIRD_PARTY_MQTT_TOKEN, DEFAULT_THIRD_PARTY_MQTT_TOKEN) or "",
    )
    if not token.strip() and generated_token is not None:
        token = generated_token
    enabled_value = options.get(
        CONF_THIRD_PARTY_MQTT_ENABLE, DEFAULT_THIRD_PARTY_MQTT_ENABLE
    )
    parsed_enabled = safe_bool(enabled_value)
    enabled = (
        DEFAULT_THIRD_PARTY_MQTT_ENABLE if parsed_enabled is None else parsed_enabled
    )
    return {
        FIELD_THIRD_PARTY_MQTT_ENABLE: 1 if enabled else 0,
        FIELD_THIRD_PARTY_MQTT_IP: str(
            options.get(CONF_THIRD_PARTY_MQTT_IP, DEFAULT_THIRD_PARTY_MQTT_IP) or "",
        ),
        FIELD_THIRD_PARTY_MQTT_PORT: _broker_port(options),
        FIELD_THIRD_PARTY_MQTT_USERNAME: str(
            options.get(
                CONF_THIRD_PARTY_MQTT_USERNAME, DEFAULT_THIRD_PARTY_MQTT_USERNAME
            )
            or "",
        ),
        FIELD_THIRD_PARTY_MQTT_PASSWORD: str(
            options.get(
                CONF_THIRD_PARTY_MQTT_PASSWORD, DEFAULT_THIRD_PARTY_MQTT_PASSWORD
            )
            or "",
        ),
        FIELD_THIRD_PARTY_MQTT_TOKEN: token,
    }


def stable_third_party_mqtt_token(
    token: object,
    generated_token: str | None,
) -> tuple[str, bool, str | None]:
    """Return the ThirdParty MQTT token to use, generating one when absent.

    An existing token is reused **verbatim** — no stripping, no shape check.
    ``docs/ENV.md`` documents ``third_party_mqtt_token`` as an App-generated
    string, and App 2.4.x feeds a decoded token straight back into its UTF-8/AES
    codec without validating it. Requiring nine decimal digits here rejected
    tokens the device itself had issued.

    Parameters:
        token: Candidate token value; coerced to string and used as-is.
        generated_token: Previously generated token, or `None` if none exists.

    Returns:
        (token_str, use_generated, new_generated_token):
            - token_str: The token to use.
            - use_generated: `True` when the token is one we generated.
            - new_generated_token: A newly generated token, else `None`.
    """
    raw_token = "" if token is None else str(token)
    if raw_token.strip():
        if raw_token == generated_token:
            return raw_token, True, None
        return raw_token, False, None

    if generated_token is None or not generated_token.strip():
        new_token = generate_third_party_mqtt_token()
        return new_token, True, new_token
    return generated_token, True, None


def decode_third_party_mqtt_config_body(
    body: dict[str, Any],
    bluetooth_key: bytes | None,
) -> dict[str, Any]:
    """Decode encrypted credential fields in a ThirdPartMQTTConfig body and return a.

    new dict containing plaintext values and decode metadata.

    When `bluetooth_key` is None the returned dict will have `_ha_plaintext = False`
    and `_decode_error = "missing_bluetooth_key"`.
    If `bluetooth_key` is provided, the function attempts to decode the username,
    password, and token fields (when present as non-empty strings). Successfully
    decoded fields replace the original values; fields that fail to decode are listed
    in `_decode_failed_fields`. The `_ha_plaintext` flag is `True` only when at least
    one field was decoded and no field failed decoding.

    Parameters:
        body (dict[str, Any]): The input config/body to decode; not mutated.
        bluetooth_key (bytes | None): 16-byte AES key/IV used to decode fields, or
        `None` to indicate decoding cannot be performed.

    Returns:
        dict[str, Any]: A new dict copying `body` with decoded credential fields (when
        decoded) and metadata keys `_ha_plaintext`, and either `_decode_failed_fields`
        or `_decode_error` as described above.
    """
    config = dict(body)
    if bluetooth_key is None:
        config["_ha_plaintext"] = False
        config["_decode_error"] = "missing_bluetooth_key"
        return config

    decoded_fields: set[str] = set()
    failed_fields: list[str] = []
    credential_keys = (
        FIELD_THIRD_PARTY_MQTT_USERNAME,
        FIELD_THIRD_PARTY_MQTT_PASSWORD,
        FIELD_THIRD_PARTY_MQTT_TOKEN,
    )
    for key in credential_keys:
        value = body.get(key)
        if not isinstance(value, str) or not value:
            continue
        try:
            config[key] = decode_third_party_mqtt_field(value, bluetooth_key)
        except ValueError as err:
            _LOGGER.debug(
                "failed to decode third-party MQTT credential field %s: %s", key, err
            )
            failed_fields.append(key)
            continue
        decoded_fields.add(key)

    config["_ha_plaintext"] = bool(decoded_fields) and not failed_fields
    if decoded_fields:
        config["_decoded_fields"] = sorted(decoded_fields)
    if failed_fields:
        config["_decode_failed_fields"] = failed_fields
    return config


def third_party_mqtt_config_plaintext(
    options: dict[str, Any],
    generated_token: str | None,
    device_data: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build a plaintext ThirdPartMQTTConfig dictionary by merging HA options with.

    device-reported values.

    Starts from the config derived from `options` and `generated_token`. If
    `device_data` contains a `PAYLOAD_THIRD_PARTY_MQTT_CONFIG` mapping, values for
    enable, IP, and port present in the device payload overwrite the corresponding
    entries. If that device payload has `_ha_plaintext` set to `True`, present
    credential fields (username, password, token) also overwrite the config. Inputs are
    not mutated.

    Parameters:
        options (dict[str, Any]): Home Assistant option values used to build the base
        config.
        generated_token (str | None): A pre-generated 9-digit token to use when the
        options token is empty.
        device_data (dict[str, Any] | None): Device GET payload that may contain the
        current ThirdPartMQTTConfig.

    Returns:
        dict[str, Any]: The merged plaintext ThirdPartMQTTConfig ready for entity
        setters.
    """
    # Audit note (transport layers, const.py): this builds the entity-setter
    # view only. The encrypted MQTT/BLE wire body is built separately in
    # coordinator._third_party_mqtt_config_payloads; the formats are not
    # merged.
    config = third_party_mqtt_config_from_options(options, generated_token)
    if isinstance(device_data, dict):
        current = device_data.get(PAYLOAD_THIRD_PARTY_MQTT_CONFIG)
        if isinstance(current, dict):
            for key in (
                FIELD_THIRD_PARTY_MQTT_ENABLE,
                FIELD_THIRD_PARTY_MQTT_IP,
                FIELD_THIRD_PARTY_MQTT_PORT,
            ):
                if current.get(key) is not None:
                    config[key] = current[key]
            decoded_fields = set(current.get("_decoded_fields") or ())
            failed_fields = set(current.get("_decode_failed_fields") or ())
            # Only successfully decoded credential fields may overwrite HA
            # options; failed or absent decodes never replace configured
            # plaintext (see test_plaintext_merge_keeps_unverified_...).
            if current.get("_ha_plaintext") is True or decoded_fields:
                for key in (
                    FIELD_THIRD_PARTY_MQTT_USERNAME,
                    FIELD_THIRD_PARTY_MQTT_PASSWORD,
                    FIELD_THIRD_PARTY_MQTT_TOKEN,
                ):
                    if key in failed_fields:
                        continue
                    if decoded_fields and key not in decoded_fields:
                        continue
                    value = current.get(key)
                    if value is None:
                        continue
                    # An unconfigured device reports an empty token. The app
                    # supplies its generated token instead of replacing it
                    # with the empty readback; empty broker credentials remain
                    # valid for anonymous brokers.
                    if key == FIELD_THIRD_PARTY_MQTT_TOKEN and not str(value).strip():
                        continue
                    config[key] = value
    return config
