"""Unit tests for ``custom_components.jackery_solarvault.client.ble``.

The wire-format constants and crypto come from reverse-engineered Jackery
app smali. These tests lock down the bit-level layout, the CRC reference
vector and the AES round-trip so future refactors cannot silently break
compatibility with the Jackery firmware.

No real Bluetooth I/O happens here — everything is pure Python so the
tests run on every supported platform without bleak or BlueZ.
"""

import asyncio
import base64
from collections import deque
import contextlib
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

import pytest

from custom_components.jackery_solarvault.client.ble import (
    BLE_AES_IV_LEN,
    BLE_AES_KEY_LEN,
    BLE_AES_KEY_LENGTHS,
    BLE_AES_KEY_LEN_AES128,
    BLE_AES_KEY_LEN_AES256,
    BLE_FRAME_MAGIC,
    BLE_FRAME_PAYLOAD_MARKER,
    BLE_FRAME_VERSION,
    BLE_MANUFACTURER_ID,
    BLE_NOTIFY_CHAR_UUID,
    BLE_SERVICE_UUID,
    BLE_WRITE_CHAR_UUID,
    DEFAULT_BLE_MTU,
    BleBinaryFrame,
    BleFrame,
    aes_decrypt,
    aes_encrypt,
    build_binary_frame,
    build_plaintext_frame,
    chunk_size_for_mtu,
    crc16_hex,
    crc16_modbus,
    decrypt_binary_notify,
    decrypt_frame,
    encrypt_binary_notify,
    encrypt_frame,
    hex16,
    hex_decode,
    hex_encode,
    parse_hex16,
    parse_plaintext_frame,
    random_iv,
    split_body_for_mtu,
    split_payload_into_frames,
)
from custom_components.jackery_solarvault.client.ble_transport import (
    BleFrameObservation,
    JackeryBleListener,  # isort: skip
)
from custom_components.jackery_solarvault.const import (
    CONF_ENABLE_BLE_TRANSPORT,
    DEFAULT_BLE_ACK_TIMEOUT_SEC,
    FIELD_BLUETOOTH_KEY,
    FIELD_CMD,
    FIELD_DEVICE_SN,
    PAYLOAD_DEVICE_META,
    PAYLOAD_SYSTEM_META,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
)
from custom_components.jackery_solarvault.models import BleProcessDisposition
from homeassistant.exceptions import ServiceValidationError

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from bleak import BleakClient

    from custom_components.jackery_solarvault.client.ble_transport import _GattSession  # isort: skip

# ---------------------------------------------------------------------------
# Constants — pinned to the smali-verified literals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ["cmd", "flags"], [[107, 3031], [120, 3037], [120, 3042], [121, 3037]]
)
def test_ble_header_action_collisions_keep_telemetry(cmd: int, flags: int) -> None:
    """Captured telemetry header values must not select MQTT feature routes."""

    async def _run() -> None:
        coordinator = object.__new__(JackerySolarVaultCoordinator)
        coordinator._ble_listener = None
        coordinator._device_index = {}
        coordinator.data = {"dev": {"properties": {}}}
        coordinator._ble_ota_battery = {}
        coordinator._ble_ota_recovered = {}
        payload = {"batDisChgEgy": 72483, "pvEgy": 100, "acOtBatEgy": 0}
        observation = BleFrameObservation(
            received_at=datetime.now(UTC),
            raw_bytes=b"frame",
            base64_encoded="ZnJhbWU=",
            parsed=BleBinaryFrame(
                frame_index=1,
                chunk_count=1,
                flags=flags,
                cmd=cmd,
                body=json.dumps(payload).encode(),
                trailer=b"\x00\x00\x00\x00",
            ),
        )
        with (
            patch.object(JackerySolarVaultCoordinator, "_schedule_payload_debug_event"),
            patch.object(
                JackerySolarVaultCoordinator,
                "_ble_partial_update_base",
                return_value=coordinator.data["dev"],
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_merge_main_properties_for_device",
                side_effect=lambda _device, current, incoming, **_options: {
                    **current,
                    **incoming,
                },
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_schedule_ble_partial_update",
                return_value=True,
            ) as commit,
        ):
            result = await coordinator._async_ingest_ble_observation_once(
                "dev", observation
            )

        assert result is BleProcessDisposition.CONFIRMED
        assert commit.call_args.args[1]["properties"] == payload
        assert "device_alert" not in commit.call_args.args[1]

    asyncio.run(_run())


def test_wire_format_constants_match_smali() -> None:
    """Wire-format string literals match HomeControlFormat.smali."""
    assert BLE_FRAME_MAGIC == "DFED"
    assert BLE_FRAME_VERSION == "0001"
    assert BLE_FRAME_PAYLOAD_MARKER == "0001"
    assert BLE_AES_IV_LEN == 16  # ruff: ignore[magic-value-comparison]  # isort: skip
    # Both AES-128 (16 bytes) and AES-256 (32 bytes) are accepted; the
    # length is selected per-device from the base64-decoded bluetoothKey.
    # A synthetic 16-byte key exercises the AES-128 compatibility path.
    assert BLE_AES_KEY_LEN_AES128 == 16  # ruff: ignore[magic-value-comparison]
    assert BLE_AES_KEY_LEN_AES256 == 32  # ruff: ignore[magic-value-comparison]
    assert set(BLE_AES_KEY_LENGTHS) == {16, 32}
    # The legacy single-value alias points at AES-128 because that is the
    # observed wild-type for SolarVault.
    assert BLE_AES_KEY_LEN == BLE_AES_KEY_LEN_AES128


def test_gatt_uuids_match_smali_and_live_capture() -> None:
    """GATT service/char UUIDs match sb/v.smali and the live HA scan capture."""
    assert BLE_SERVICE_UUID == "0000bdee-0000-1000-8000-00805f9b34fb"
    assert BLE_WRITE_CHAR_UUID == "0000ee01-0000-1000-8000-00805f9b34fb"
    assert BLE_NOTIFY_CHAR_UUID == "0000ee02-0000-1000-8000-00805f9b34fb"
    assert BLE_MANUFACTURER_ID == 0x4802  # 18434 — confirmed in adv data  # ruff: ignore[magic-value-comparison]  # isort: skip


# ---------------------------------------------------------------------------
# Hex helpers
# ---------------------------------------------------------------------------


def test_hex16_upper_case_4_digit_format() -> None:
    """``hex16`` produces a 4-char upper-case hex string (matches ``sb/d.d``)."""
    assert hex16(0) == "0000"
    assert hex16(1) == "0001"
    assert hex16(0xBEE) == "0BEE"  # actionId 3046 = 0x0BEE
    assert hex16(0x71) == "0071"  # cmd 113 = 0x71
    assert hex16(0xFFFF) == "FFFF"


def test_hex16_rejects_out_of_range() -> None:
    """``hex16`` refuses values that do not fit into 16 bits."""
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        hex16(-1)
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        hex16(0x10000)


def test_parse_hex16_round_trips() -> None:
    """``parse_hex16`` inverts ``hex16``."""
    for value in (0, 1, 0x1234, 0xBEE, 0xFFFF):
        assert parse_hex16(hex16(value)) == value


def test_parse_hex16_rejects_wrong_width() -> None:
    """``parse_hex16`` enforces the 4-char width."""
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        parse_hex16("BEE")
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        parse_hex16("00BEE")


def test_parse_hex16_rejects_non_hex_characters_with_context() -> None:
    """``parse_hex16`` reports malformed 4-char fields with parser context."""
    with pytest.raises(ValueError, match="parse_hex16: expected hex chars"):
        parse_hex16("00GG")


def test_hex_encode_decode_round_trip() -> None:
    """``hex_encode`` and ``hex_decode`` are inverse for arbitrary bytes."""
    data = bytes(range(256))
    assert hex_decode(hex_encode(data)) == data


# ---------------------------------------------------------------------------
# CRC-16 (Modbus) — pin the reference vector
# ---------------------------------------------------------------------------


def test_crc16_modbus_reference_vector() -> None:
    """Standard Modbus CRC-16 of ``"123456789"`` is ``0x4B37``."""
    # https://crccalc.com — CRC-16/MODBUS (poly 0xA001, init 0xFFFF, reflected).
    assert crc16_modbus(b"123456789") == 0x4B37  # ruff: ignore[magic-value-comparison]  # isort: skip


def test_crc16_hex_is_4_chars_upper() -> None:
    """``crc16_hex`` returns the CRC as a 4-char upper-case hex string."""
    assert crc16_hex(b"123456789") == "4B37"


# ---------------------------------------------------------------------------
# AES-256-CBC-PKCS7
# ---------------------------------------------------------------------------


def test_aes_round_trip_with_deterministic_iv_aes256() -> None:
    """AES-256 encrypt + decrypt with a fixed IV recovers the plaintext."""
    key = bytes(range(BLE_AES_KEY_LEN_AES256))
    iv = bytes(BLE_AES_IV_LEN)
    plaintext = b"Hello, Jackery!" * 4
    ciphertext = aes_encrypt(plaintext, key, iv)
    assert aes_decrypt(ciphertext, key, iv) == plaintext


def test_aes_round_trip_with_synthetic_aes128_key() -> None:
    """AES-128 with the SolarVault-shaped 16-byte key round-trips too.

    Pinned input is a synthetic 16-byte ``bluetoothKey`` fixture:
    ``base64.b64decode("MDEyMzQ1Njc4OWFiY2RlZg==")``
    → ``b"0123456789abcdef"``. This is the regression that motivated
    accepting both key lengths.
    """
    key = base64.b64decode("MDEyMzQ1Njc4OWFiY2RlZg==")
    assert len(key) == BLE_AES_KEY_LEN_AES128
    iv = bytes(BLE_AES_IV_LEN)
    plaintext = b"DFED0001000100010BEE007100010000"
    ciphertext = aes_encrypt(plaintext, key, iv)
    assert aes_decrypt(ciphertext, key, iv) == plaintext


def test_aes_rejects_wrong_key_or_iv_length() -> None:
    """Length validation catches caller mistakes before they hit OpenSSL."""
    # Reject key lengths that are neither AES-128 nor AES-256.
    for bad_key_len in (15, 17, 24, 31, 33, 64):
        with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
            aes_encrypt(b"x", b"\x00" * bad_key_len, b"\x00" * 16)
        with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
            aes_decrypt(b"x", b"\x00" * bad_key_len, b"\x00" * 16)
    # Reject wrong IV lengths.
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        aes_encrypt(b"x", b"\x00" * 32, b"\x00" * 15)
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        aes_decrypt(b"x", b"\x00" * 32, b"\x00" * 17)


def test_random_iv_returns_fresh_16_byte_values() -> None:
    """``random_iv`` returns 16 bytes that differ between calls."""
    iv1 = random_iv()
    iv2 = random_iv()
    assert len(iv1) == BLE_AES_IV_LEN
    assert len(iv2) == BLE_AES_IV_LEN
    assert iv1 != iv2


# ---------------------------------------------------------------------------
# Plaintext frame builder / parser
# ---------------------------------------------------------------------------


def test_build_plaintext_frame_smali_layout() -> None:
    """Verify the exact frame string against the smali format string.

    The string must match ``"DFED" + "0001" + 4*hex16(idx,cnt,actionId,bleCmd)
    + "0001" + hex16(len) + chunk_hex`` exactly, byte by byte.
    """
    frame = BleFrame(
        frame_index=1,
        chunk_count=1,
        action_id=0x0BEE,  # 3046
        ble_cmd=0x0071,  # 113
        chunk_payload=b'{"enable":1}',
    )
    text = build_plaintext_frame(frame)
    expected = (
        "DFED"  # magic
        "0001"  # version
        "0001"  # frame_index
        "0001"  # chunk_count
        "0BEE"  # action_id 3046
        "0071"  # ble_cmd 113
        "0001"  # payload marker
        "000C"  # chunk_len 12 bytes
        "7B22656E61626C65223A317D"  # '{"enable":1}' hex
    )
    assert text == expected


def test_parse_plaintext_frame_inverts_builder() -> None:
    """Builder + parser round-trips frame metadata + payload bytes."""
    for chunk in (b"", b"x", b"hello", bytes(range(64))):
        frame = BleFrame(
            frame_index=3,
            chunk_count=7,
            action_id=3019,
            ble_cmd=120,
            chunk_payload=chunk,
        )
        text = build_plaintext_frame(frame)
        assert parse_plaintext_frame(text) == frame


def test_parse_plaintext_frame_rejects_bad_magic_or_marker() -> None:
    """Unexpected magic or payload marker raises ``ValueError``."""
    valid = build_plaintext_frame(
        BleFrame(
            frame_index=1,
            chunk_count=1,
            action_id=1,
            ble_cmd=107,
            chunk_payload=b"",
        )
    )
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        parse_plaintext_frame("BEEF" + valid[4:])
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad, pytest-raises-with-multiple-statements]  # isort: skip
        # Corrupt the payload marker (position after header fields).
        broken = valid[:24] + "BEEF" + valid[28:]
        parse_plaintext_frame(broken)


def test_parse_plaintext_frame_detects_truncation() -> None:
    """Truncated payload raises rather than silently returning short data."""
    valid = build_plaintext_frame(
        BleFrame(
            frame_index=1,
            chunk_count=1,
            action_id=1,
            ble_cmd=107,
            chunk_payload=b"deadbeef",
        )
    )
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        parse_plaintext_frame(valid[:-4])


# ---------------------------------------------------------------------------
# Full encrypt/decrypt pipeline
# ---------------------------------------------------------------------------


def test_encrypt_decrypt_round_trip_recovers_frame_aes256() -> None:
    """``encrypt_frame`` + ``decrypt_frame`` recovers the original BleFrame."""
    key = bytes.fromhex("00112233445566778899AABBCCDDEEFF" * 2)
    frame = BleFrame(
        frame_index=1,
        chunk_count=1,
        action_id=3046,
        ble_cmd=113,
        chunk_payload=(
            b'{"enable":1,"ip":"192.168.2.212","port":1883,'
            b'"userName":"mqtt_user","password":"12345678","token":""}'
        ),
    )
    blob = encrypt_frame(frame, key, iv=bytes(BLE_AES_IV_LEN), random16=0x1234)
    assert blob[:BLE_AES_IV_LEN] == bytes(BLE_AES_IV_LEN)
    parsed = decrypt_frame(blob, key)
    assert parsed == frame


def test_encrypt_decrypt_round_trip_with_solarvault_aes128_key() -> None:
    """End-to-end frame round-trip with a synthetic 16-byte device key."""
    key = base64.b64decode("MDEyMzQ1Njc4OWFiY2RlZg==")
    frame = BleFrame(
        frame_index=1,
        chunk_count=1,
        action_id=3019,  # READ_SYSTEM_INFO
        ble_cmd=120,
        chunk_payload=b"{}",
    )
    blob = encrypt_frame(frame, key, iv=bytes(BLE_AES_IV_LEN), random16=0xABCD)
    parsed = decrypt_frame(blob, key)
    assert parsed == frame


def test_encrypt_frame_uses_random_iv_when_omitted() -> None:
    """Each call without ``iv=`` produces a fresh IV (no nonce reuse)."""
    key = bytes(BLE_AES_KEY_LEN_AES128)
    frame = BleFrame(
        frame_index=1,
        chunk_count=1,
        action_id=3019,
        ble_cmd=120,
        chunk_payload=b"{}",
    )
    blob1 = encrypt_frame(frame, key)
    blob2 = encrypt_frame(frame, key)
    assert blob1[:BLE_AES_IV_LEN] != blob2[:BLE_AES_IV_LEN]


def test_decrypt_rejects_crc_tampering() -> None:
    """Flipping a bit in the ciphertext trips the CRC check on decrypt."""
    key = bytes(BLE_AES_KEY_LEN_AES128)
    frame = BleFrame(
        frame_index=1,
        chunk_count=1,
        action_id=3019,
        ble_cmd=120,
        chunk_payload=b"{}",
    )
    blob = bytearray(encrypt_frame(frame, key, iv=bytes(BLE_AES_IV_LEN)))
    blob[-1] ^= 0x01
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        decrypt_frame(bytes(blob), key)


# ---------------------------------------------------------------------------
# Chunking helper
# ---------------------------------------------------------------------------


def test_chunk_size_matches_smali_formula() -> None:
    """``chunk_size_for_mtu(mtu) == mtu - 60`` exactly."""
    assert chunk_size_for_mtu(247) == 187  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert chunk_size_for_mtu(100) == 40  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert chunk_size_for_mtu(61) == 1


def test_chunk_size_refuses_too_small_mtu() -> None:
    """MTU at or below the 60-byte overhead is rejected."""
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        chunk_size_for_mtu(60)
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        chunk_size_for_mtu(0)


def test_split_payload_emits_correct_number_of_frames() -> None:
    """A 500-byte payload at MTU=247 splits into ceil(500/187)=3 chunks."""
    payload = bytes(range(256)) + bytes(range(244))  # exactly 500 bytes
    frames = split_payload_into_frames(
        payload,
        action_id=3019,
        ble_cmd=120,
        mtu=247,
    )
    assert len(frames) == 3  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert frames[0].frame_index == 1
    assert frames[0].chunk_count == 3  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert frames[-1].frame_index == 3  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert b"".join(f.chunk_payload for f in frames) == payload
    # All but the last chunk are at the MTU-derived max length.
    for f in frames[:-1]:
        assert len(f.chunk_payload) == chunk_size_for_mtu(247)
    assert len(frames[-1].chunk_payload) <= chunk_size_for_mtu(247)


def test_split_payload_handles_empty_payload() -> None:
    """An empty payload still produces one frame so query messages round-trip."""
    frames = split_payload_into_frames(b"", action_id=3046, ble_cmd=113, mtu=247)
    assert len(frames) == 1
    assert frames[0].chunk_count == 1
    assert frames[0].chunk_payload == b""


# ---------------------------------------------------------------------------
# Live-format binary notify decoder (device → app on char 0xEE02)
# ---------------------------------------------------------------------------


_SYNTHETIC_KEY_B64 = "MDEyMzQ1Njc4OWFiY2RlZg=="  # b"0123456789abcdef"

_SANITIZED_NOTIFY_SAMPLES: tuple[tuple[str, int, int, str], ...] = (
    # (raw_hex, expected_cmd, expected_body_len, first_body_byte_marker)
    # Captured frames re-encrypted with the public synthetic key above.
    (
        (
            "32373731383339313431373738393000d267c47b972262f9133252b378358c2e"
            "3263d6065c76a3e3064be86e0d7ad057096750291e7808a1d79f3f0ab745f4c4"
            "f977815c7b86248c3dea76352f221efce8720a29a83a1a37a1afe97b017616b0"
            "9d65894ebad9a4ccf1120bef77e70298ffe09d72f607de31eb50381ec36001c9"
            "1f8794954a499f61ae401c23ef6b50590b864472a854723b900b8987f5b2a7d7"
            "b555cf34fd14145cb24ac9b1387a3f402642708f713056978598bbae297e5b18"
            "da04d2f426599b3c7cb19ff527829324c10b1ba0188bf5b6110617f7e04d67e5"
            "3fd47988c22210bc2ac58d0815d2b04cc1a8b1d0b553bb03659db482a12cf5f0"
            "bcf7a33db0b57b322f2a11f46c6842154b330d8fa574b3686c15c996f5c3d00b"
            "754b306c7ceaef4e373213d2cc0f25f6e6b7541d4dee65e5ffb93e08586e8656"
        ),
        107,  # DevicePropertyChange
        272,
        "{",
    ),
    (
        (
            "31343733393630343431313737383900a244389a9fa76d76a33cf5e042b03857"
            "8d33177643e5ab4838b829ddb10dd09a3eb455042fb85cae6ae882b5e2d6044c"
            "425a2218dd39524cceb821fcdffd4e9a57bc7f728a72f84b168d4955f5c03047"
            "3f941a650d8abf0b5657018fcf9080d7a0896c454c7c82a0070617f17ca7716a"
            "d1f50c686183e5e7f399eb5307e34b29080d44161e9047b781629696bcd2b150"
        ),
        111,  # ControlSubDevice (sub-device incremental property)
        118,
        "{",
    ),
    (
        (
            "39393633353932363431373738393000a28188ef0d1c4e8a08740878f48fc193"
            "0e4fdec9006195379cd6bf69a38abe0bad81bcce684065d393c1bd9a2080b9d3"
            "76f3db655eaf1bb59c792f1b8189c1006db4f686088c6d959e3f62344aba8cce"
            "97f812d96659147e02a0eb9cd99b463b490d28ce5f0150bc35dfa5f8b23a292e"
        ),
        111,
        78,
        "{",
    ),
)


def test_decrypt_binary_notify_recovers_sanitized_telemetry() -> None:
    """The binary decoder reproduces the sanitized device JSON bodies.

    Pinned inputs preserve the captured frame layout and plaintext behavior,
    but their ciphertext is generated with a public synthetic key.
    """
    key = base64.b64decode(_SYNTHETIC_KEY_B64, validate=True)
    assert len(key) == BLE_AES_KEY_LEN_AES128

    for (
        raw_hex,
        expected_cmd,
        expected_body_len,
        body_marker,
    ) in _SANITIZED_NOTIFY_SAMPLES:
        raw = bytes.fromhex(raw_hex)
        frame = decrypt_binary_notify(raw, key)
        assert isinstance(frame, BleBinaryFrame)
        assert frame.cmd == expected_cmd, (frame.cmd, expected_cmd)
        assert frame.frame_index == 1
        assert frame.chunk_count == 1
        assert len(frame.body) == expected_body_len
        body_text = frame.body.decode("utf-8")
        assert body_text.startswith(body_marker)
        # The bodies are always JSON dicts that include the ``cmd`` field
        # mirroring the binary header — the integration's sink strips it.
        payload = json.loads(body_text)
        assert isinstance(payload, dict)
        assert payload.get("cmd") == expected_cmd
        # Trailer is always 4 bytes — assumed CRC; opaque for now.
        assert len(frame.trailer) == 4  # ruff: ignore[magic-value-comparison]  # isort: skip


@pytest.mark.parametrize(
    "raw_hex",
    [sample[0] for sample in _SANITIZED_NOTIFY_SAMPLES],
    ids=lambda raw_hex: f"iv-{raw_hex[:32]}",
)
def test_sanitized_notify_samples_reject_a_different_aes128_key(raw_hex: str) -> None:
    """Sanitized captures are cryptographically bound to the public test key."""
    synthetic_key = base64.b64decode(_SYNTHETIC_KEY_B64, validate=True)
    unrelated_key = b"fedcba9876543210"

    assert synthetic_key == b"0123456789abcdef"
    with pytest.raises(ValueError, match="Invalid padding bytes"):
        decrypt_binary_notify(bytes.fromhex(raw_hex), unrelated_key)


def test_decrypt_binary_notify_rejects_short_frame() -> None:
    """Frames smaller than ``IV + header + trailer`` raise ``ValueError``."""
    key = base64.b64decode(_SYNTHETIC_KEY_B64)
    with pytest.raises(ValueError, match="notify too short"):
        decrypt_binary_notify(b"too short", key)


def test_decrypt_binary_notify_rejects_unknown_version() -> None:
    """Frames with an unknown protocol version raise ``ValueError``."""
    key = base64.b64decode(_SYNTHETIC_KEY_B64)
    plain = build_binary_frame(cmd=107, body=b'{"cmd":107}', security=0x1234)
    mutated = plain[:2] + b"\x99\x99" + plain[4:]
    blob = encrypt_binary_notify(mutated, key, iv=bytes(BLE_AES_IV_LEN))
    with pytest.raises(ValueError, match="unexpected protocol version"):
        decrypt_binary_notify(blob, key)


def test_build_then_decrypt_binary_frame_round_trips() -> None:
    """Encode a frame, encrypt it, then run the live decoder to recover it.

    Pins the symmetry between :func:`build_binary_frame` /
    :func:`encrypt_binary_notify` and the read-path
    :func:`decrypt_binary_notify`. The trailer is opaque (see
    :class:`.ble.BleBinaryFrame` docstring); the round-trip test uses
    explicit zero bytes that the decoder simply passes through.
    """
    key = base64.b64decode(_SYNTHETIC_KEY_B64)
    body = b'{"cmd":107,"swEps":1}'
    plain = build_binary_frame(cmd=107, body=body, flags=42, security=0x1234)
    blob = encrypt_binary_notify(plain, key, iv=bytes(BLE_AES_IV_LEN))
    parsed = decrypt_binary_notify(blob, key)
    assert parsed.cmd == 107  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert parsed.flags == 42  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert parsed.frame_index == 1
    assert parsed.chunk_count == 1
    assert parsed.body == body
    assert parsed.trailer[:2] == b"\x12\x34"
    assert parsed.trailer[2:] != b"\x00\x00"


def test_listener_async_send_command_returns_false_without_client() -> None:
    """``async_send_command`` falls back to ``False`` when no GATT session exists.

    This is the contract callers (coordinator setter routing) rely on to
    decide whether to fall back to the cloud-MQTT pipeline when the BLE
    proxy hasn't (re-)connected yet.
    """

    async def _run() -> None:
        """Call async_send_command with no active GATT session and expect False."""
        listener = _build_bare_listener(b"x" * 16)
        sent = await listener.async_send_command(
            "573702884982521856",
            msg_id=3011,
            ble_msg_type=106,
            body=b'{"swEps":1}',
        )
        assert sent is False

    asyncio.run(_run())


def test_listener_async_send_command_writes_through_fake_client() -> None:
    """The writer path encrypts the right body and writes to char 0xEE01.

    Drives ``async_send_command`` against an in-memory client double that
    captures the ``write_gatt_char`` invocation, then decrypts the captured
    blob with the same key to confirm it round-trips through the live
    binary decoder.
    """
    captured: dict[str, object] = {}

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, uuid: str, blob: bytes, *, response: bool
        ) -> None:
            """Record a GATT characteristic write attempt into `captured`."""
            captured["uuid"] = uuid
            captured["blob"] = bytes(blob)
            captured["response"] = response

    async def _run() -> None:
        """Send over a fake GATT session and assert the frame round-trips.

        The wire header carries the actionId in ``flags`` and the BLE
        message type in ``cmd`` (source-backed home-frame mapping), so
        ``msg_id=3011`` / ``ble_msg_type=106`` must come back as
        ``flags==3011`` / ``cmd==106`` after decryption.
        """
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        _attach_session(listener, "573702884982521856", _FakeClient())
        ok = await listener.async_send_command(
            "573702884982521856",
            msg_id=3011,
            ble_msg_type=106,
            body=b'{"swEps":1}',
        )
        assert ok is True
        assert captured["uuid"] == BLE_WRITE_CHAR_UUID
        assert captured["response"] is False
        parsed = decrypt_binary_notify(cast("bytes", captured["blob"]), key)
        assert parsed.cmd == 106  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert parsed.flags == 3011  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert parsed.body == b'{"swEps":1}'

    asyncio.run(_run())


def test_build_binary_frame_rejects_oversized_fields() -> None:
    """Every header field is range-checked before encryption."""
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        build_binary_frame(cmd=107, body=b"x", frame_index=0)
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        build_binary_frame(cmd=107, body=b"x", chunk_count=0x1_0000)
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        build_binary_frame(cmd=107, body=b"x", flags=-1)
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        build_binary_frame(cmd=0x1_0000, body=b"x")
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        build_binary_frame(cmd=107, body=b"x" * 0x1_0001)
    with pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]  # isort: skip
        build_binary_frame(cmd=107, body=b"x", trailer=b"\x00\x00\x00")


# ---------------------------------------------------------------------------
# Integration plumbing — coordinator + manifest + config option
# ---------------------------------------------------------------------------


def test_manifest_declares_bluetooth_matcher_without_core_requirement() -> None:
    """Assert the BLE matcher without duplicating HA's Bluetooth dependency.

    Core provides `bleak-retry-connector`; custom manifests must not redeclare it.
    """
    import json  # ruff: ignore[import-outside-top-level]  # isort: skip
    from pathlib import Path  # ruff: ignore[import-outside-top-level]  # isort: skip

    root = Path(__file__).resolve().parents[1]
    manifest = json.loads(
        (root / "custom_components" / "jackery_solarvault" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    matchers = manifest.get("bluetooth", [])
    assert any(
        m.get("service_uuid", "").lower() == BLE_SERVICE_UUID for m in matchers
    ), matchers
    assert any(m.get("manufacturer_id") == BLE_MANUFACTURER_ID for m in matchers), (
        matchers
    )
    assert "bluetooth" in (manifest.get("after_dependencies") or [])
    assert not any(
        req.startswith("bleak-retry-connector")
        for req in manifest.get("requirements", [])
    ), manifest.get("requirements")


def test_const_exposes_ble_option_and_field() -> None:
    """Config option + bluetoothKey field constants exist in const.py."""
    from custom_components.jackery_solarvault import const  # ruff: ignore[import-outside-top-level]  # isort: skip

    assert const.CONF_ENABLE_BLE_TRANSPORT == "enable_ble_transport"
    assert const.DEFAULT_ENABLE_BLE_TRANSPORT is False
    assert const.FIELD_BLUETOOTH_KEY == "bluetoothKey"


def test_coordinator_surfaces_ble_diagnostic_hooks() -> None:
    """Coordinator class exposes the BLE listener / diagnostics helpers."""
    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    for attr in (
        "device_bluetooth_key",
        "async_start_ble_transport",
        "async_send_ble_command",
        "ble_observations",
    ):
        assert hasattr(JackerySolarVaultCoordinator, attr), attr


def test_ble_transport_module_exports_listener() -> None:
    """``client.ble_transport`` exports the listener + observation classes."""
    from custom_components.jackery_solarvault.client import ble_transport  # ruff: ignore[import-outside-top-level]  # isort: skip

    for symbol in (
        "JackeryBleListener",
        "BleFrameObservation",
        "BleListenerStats",
    ):
        assert hasattr(ble_transport, symbol), symbol


def test_coordinator_ble_delivery_id_is_applied_exactly_once() -> None:
    """A transport retry cannot repeat a committed coordinator mutation."""

    async def _run() -> None:
        coordinator = object.__new__(JackerySolarVaultCoordinator)
        coordinator._ble_delivery_results = {}  # isort: skip
        coordinator._ble_delivery_result_order = deque()  # isort: skip
        calls = 0

        async def _once(  # ruff: ignore[unused-async]  # isort: skip
            _self: JackerySolarVaultCoordinator,
            _device_id: str,
            _observation: BleFrameObservation,
        ) -> BleProcessDisposition:
            nonlocal calls
            calls += 1
            return BleProcessDisposition.CONFIRMED

        observation = BleFrameObservation(
            received_at=datetime.now(UTC),
            raw_bytes=b"frame",
            base64_encoded="ZnJhbWU=",
            parsed=None,
            delivery_id="listener:dev:1:1",
        )
        with patch.object(
            JackerySolarVaultCoordinator,
            "_async_ingest_ble_observation_once",
            new=_once,
        ):
            first = await coordinator._async_ingest_ble_observation("dev", observation)  # isort: skip
            retry = await coordinator._async_ingest_ble_observation("dev", observation)  # isort: skip

        assert first is BleProcessDisposition.CONFIRMED
        assert retry is BleProcessDisposition.CONFIRMED
        assert calls == 1

    asyncio.run(_run())


def test_coordinator_ble_ingest_returns_actual_commit_result() -> None:
    """A decoded frame is not acknowledged when its coordinator commit is rejected."""

    async def _run() -> None:
        coordinator = object.__new__(JackerySolarVaultCoordinator)
        coordinator._ble_listener = None
        coordinator._device_index = {}
        coordinator.data = {"dev": {"properties": {}}}
        coordinator._ble_ota_battery = {}
        coordinator._ble_ota_recovered = {}
        observation = BleFrameObservation(
            received_at=datetime.now(UTC),
            raw_bytes=b"frame",
            base64_encoded="ZnJhbWU=",
            parsed=BleBinaryFrame(
                frame_index=1,
                chunk_count=1,
                flags=0,
                cmd=107,
                body=b'{"outPw":596}',
                trailer=b"\x00\x00\x00\x00",
            ),
        )

        with (
            patch.object(
                JackerySolarVaultCoordinator,
                "_schedule_payload_debug_event",
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_ble_partial_update_base",
                return_value={"properties": {}},
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_is_subdevice_payload",
                return_value=False,
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_normalize_live_property_payload",
                return_value={"outPw": 596},
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_merge_main_properties_for_device",
                return_value={"outPw": 596},
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_schedule_ble_partial_update",
                return_value=False,
            ),
        ):
            committed = await coordinator._async_ingest_ble_observation_once(  # isort: skip
                "dev",
                observation,
            )

        assert committed is BleProcessDisposition.RETRY

    asyncio.run(_run())


def test_unparsed_ble_frame_keeps_raw_bytes_without_redaction_switch() -> None:
    """A failed BLE decode still leaves its exact wire bytes in raw capture."""

    async def _run() -> None:
        coordinator = object.__new__(JackerySolarVaultCoordinator)
        coordinator._ble_listener = None
        coordinator._device_index = {}
        coordinator.data = {"dev": {"properties": {}}}
        coordinator._ble_ota_battery = {}
        coordinator._ble_ota_recovered = {}
        cast("Any", coordinator).entry = SimpleNamespace(
            options={"enable_unredacted_debug": True}
        )
        received_at = datetime.now(UTC)
        observation = BleFrameObservation(
            received_at=received_at,
            raw_bytes=b"\xde\xad",
            base64_encoded="3q0=",
            parsed=None,
            decode_error="invalid frame",
            session_generation=2,
            notify_sequence=4,
        )
        with patch.object(
            JackerySolarVaultCoordinator, "_schedule_payload_debug_event"
        ) as capture:
            result = await coordinator._async_ingest_ble_observation_once(
                "dev", observation
            )
        assert result is BleProcessDisposition.INVALID
        event = capture.call_args.args[0]()
        assert event["raw_hex"] == "dead"
        assert event["received_at"] == received_at.isoformat()
        assert event["session_generation"] == 2  # ruff: ignore[magic-value-comparison]
        assert event["notify_sequence"] == 4  # ruff: ignore[magic-value-comparison]
        assert event["decode_error"] == "invalid frame"

        cast("Any", coordinator).entry = SimpleNamespace(options={})
        assert capture.call_args.args[0]()["raw_hex"] == "dead"

    asyncio.run(_run())


def test_coordinator_ble_retry_result_is_not_cached() -> None:
    """A temporary rejection with one delivery ID remains recoverable in-process."""

    async def _run() -> None:
        coordinator = object.__new__(JackerySolarVaultCoordinator)
        coordinator._ble_delivery_results = {}  # isort: skip
        coordinator._ble_delivery_result_order = deque()  # isort: skip
        results = deque((
            BleProcessDisposition.RETRY,
            BleProcessDisposition.CONFIRMED,
        ))
        calls = 0

        def _once(
            _self: JackerySolarVaultCoordinator,
            _device_id: str,
            _observation: BleFrameObservation,
        ) -> BleProcessDisposition:
            nonlocal calls
            calls += 1
            return results.popleft()

        observation = BleFrameObservation(
            received_at=datetime.now(UTC),
            raw_bytes=b"frame",
            base64_encoded="ZnJhbWU=",
            parsed=None,
            delivery_id="listener:dev:1:retry",
        )
        with patch.object(
            JackerySolarVaultCoordinator,
            "_async_ingest_ble_observation_once",
            new=_once,
        ):
            first = await coordinator._async_ingest_ble_observation(  # isort: skip
                "dev",
                observation,
            )
            second = await coordinator._async_ingest_ble_observation(  # isort: skip
                "dev",
                observation,
            )

        assert first is BleProcessDisposition.RETRY
        assert second is BleProcessDisposition.CONFIRMED
        assert calls == 2  # ruff: ignore[magic-value-comparison]  # isort: skip

    asyncio.run(_run())


def test_coordinator_ble_valid_unchanged_frame_is_confirmed() -> None:
    """A valid idempotent replay is acknowledged without another state write."""

    async def _run() -> None:
        coordinator = object.__new__(JackerySolarVaultCoordinator)
        coordinator._ble_listener = None
        coordinator._device_index = {}
        coordinator._ble_ota_battery = {}
        coordinator._ble_ota_recovered = {}
        observation = BleFrameObservation(
            received_at=datetime.now(UTC),
            raw_bytes=b"frame",
            base64_encoded="ZnJhbWU=",
            parsed=BleBinaryFrame(
                frame_index=1,
                chunk_count=1,
                flags=0,
                cmd=107,
                body=b'{"outPw":596}',
                trailer=b"\x00\x00\x00\x00",
            ),
        )
        current = {"properties": {"outPw": 596}}
        coordinator.data = {"dev": current}

        with (
            patch.object(
                JackerySolarVaultCoordinator,
                "_schedule_payload_debug_event",
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_ble_partial_update_base",
                return_value=current,
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_is_subdevice_payload",
                return_value=False,
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_normalize_live_property_payload",
                return_value={"outPw": 596},
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_merge_main_properties_for_device",
                return_value={"outPw": 596},
            ),
            patch.object(
                JackerySolarVaultCoordinator,
                "_schedule_ble_partial_update",
            ) as schedule,
        ):
            disposition = await coordinator._async_ingest_ble_observation_once(  # isort: skip
                "dev",
                observation,
            )

        assert disposition is BleProcessDisposition.CONFIRMED
        schedule.assert_not_called()

    asyncio.run(_run())


def test_coordinator_ble_shutdown_drain_allows_accepted_commit() -> None:
    """Shutdown fencing still commits a frame accepted before the BLE cutoff."""
    coordinator = object.__new__(JackerySolarVaultCoordinator)
    coordinator._shutdown_started = True  # isort: skip
    coordinator._ble_shutdown_drain_active = True  # isort: skip
    coordinator.data = {"dev": {"properties": {"outPw": 0}}}
    pushed: list[dict[str, dict[str, object]]] = []

    def _push(
        _self: JackerySolarVaultCoordinator,
        update: dict[str, dict[str, object]],
        **_kwargs: object,
    ) -> bool:
        pushed.append(update)
        return True

    with patch.object(
        JackerySolarVaultCoordinator,
        "_push_partial_update",
        new=_push,
    ):
        committed = coordinator._schedule_ble_partial_update(  # isort: skip
            "dev",
            {"properties": {"outPw": 596}},
            observed_at=datetime.now(UTC),
        )

    assert committed is True
    assert pushed == [{"dev": {"properties": {"outPw": 596}}}]


def test_ble_listener_async_stop_cancels_runner_tasks_promptly() -> None:
    """``async_stop()`` cancels stuck runners without blocking shutdown.

    The runner sits in ``asyncio.wait_for(_stop_event.wait(), 30s)`` while
    backing off after a disconnect. HA's shutdown logs "tasks still
    pending" if cancellation does not take effect quickly. This test
    pins that behaviour: a task parked at the backoff wait must be done
    well within the listener's own ``_STOP_TIMEOUT_SEC`` budget after
    ``async_stop()`` is awaited.
    """

    async def _runner() -> None:
        listener = _build_bare_listener()

        async def _stuck() -> None:
            # Mimic the real runner's backoff wait. Without
            # cancellation propagation this would park 30s.
            """Simulate a runner task that waits for the listener stop event with a 30-second backoff.

            This coroutine blocks on listener._stop_event until it is set or the 30.0 second timeout elapses,
            and is intended for tests that assert prompt cancellation of long-running runner tasks.
            """  # ruff: ignore[line-too-long]  # isort: skip
            await asyncio.wait_for(listener._stop_event.wait(), timeout=30.0)  # ruff: ignore[private-member-access]  # isort: skip

        task = asyncio.create_task(_stuck())
        listener._connections["dev"] = task  # ruff: ignore[private-member-access]  # isort: skip
        # Give the loop a tick so the task actually parks at the wait.
        await asyncio.sleep(0)
        loop = asyncio.get_running_loop()
        before = loop.time()
        await listener.async_stop()
        elapsed = loop.time() - before
        assert task.done(), "stuck runner task was not cancelled"
        # Must be far under the 5 s hard stop budget; in practice this
        # finishes in single-digit milliseconds.
        assert elapsed < 1.0, f"async_stop took {elapsed:.3f}s — too slow"

    asyncio.run(_runner())


def test_coordinator_send_ble_command_requires_write_option() -> None:
    """The public BLE sender is inert until both BLE options are enabled."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    class _Entry:
        data: dict[str, object] = {}  # ruff: ignore[mutable-class-default]  # isort: skip
        options = {  # ruff: ignore[mutable-class-default]  # isort: skip
            CONF_ENABLE_BLE_TRANSPORT: True,
            "enable_ble_writes": False,
        }

    class _Listener:
        async def async_send_command(self, *_args: object, **_kwargs: object) -> bool:  # ruff: ignore[unused-self]  # isort: skip
            """Stub method that fails immediately to indicate the BLE listener must not be invoked.

            Raises:
                AssertionError: Always raised with the message "BLE listener must not be called".
            """  # ruff: ignore[line-too-long]  # isort: skip
            raise AssertionError("BLE listener must not be called")  # ruff: ignore[raise-exception-with-message]  # isort: skip

    async def _run() -> None:
        """Verify that async_send_ble_command returns False when invoked on a coordinator stub with no BLE listener.

        Constructs a minimal JackerySolarVaultCoordinator instance, sets up a placeholder config entry and listener, calls `async_send_ble_command` for device "dev1" with `cmd=107` and a matching body, and asserts the call reports that the BLE send did not occur (`False`).
        """  # ruff: ignore[line-too-long]  # isort: skip
        self = cast(
            "Any",
            JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
        )
        self.entry = _Entry()
        self._ble_listener = _Listener()
        sent = await JackerySolarVaultCoordinator.async_send_ble_command(
            self,
            "dev1",
            cmd=107,
            body={"cmd": 107},
        )
        assert sent is False

    asyncio.run(_run())


def test_ble_observations_include_known_devices_without_frames() -> None:
    """BLE diagnostics should not be empty before the first advertisement."""
    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    class _Entry:
        data: dict[str, object] = {}  # ruff: ignore[mutable-class-default]  # isort: skip
        options = {  # ruff: ignore[mutable-class-default]  # isort: skip
            CONF_ENABLE_BLE_TRANSPORT: True,
            "enable_ble_writes": False,
        }

    class _Listener:
        def all_stats(self) -> dict[str, object]:  # ruff: ignore[unused-self]  # isort: skip
            """Return a snapshot of listener statistics as a mapping of statistic names to values.

            The returned dictionary contains current monitoring fields (counters, timestamps, and optional diagnostic strings) keyed by their descriptive names; callers may read but should not assume mutability of internal state.

            Returns:
                stats (dict[str, object]): A snapshot mapping statistic names to their current values.
            """  # ruff: ignore[line-too-long]  # isort: skip
            return {}

        def mtu_for_device(self, device_id: str) -> int:  # ruff: ignore[unused-self]  # isort: skip
            """Get the negotiated MTU size for the specified device.

            Returns:
                int: MTU size in bytes for the device.
            """
            assert device_id == "dev1"
            return 517

    coordinator = cast(
        "Any",
        JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
    )
    coordinator.entry = _Entry()
    coordinator._device_index = {"dev1": {}}  # ruff: ignore[private-member-access]  # isort: skip
    coordinator._ble_listener = None  # ruff: ignore[private-member-access]  # isort: skip

    idle = JackerySolarVaultCoordinator.ble_observations(coordinator)["dev1"]
    assert idle["enabled"] is True
    # Single-gate design: enabling the BLE transport enables writes with
    # it (the enable_ble_writes second gate was removed on purpose —
    # see coordinator._ble_writes_enabled).
    assert idle["write_enabled"] is True
    assert idle["running"] is False
    assert idle["frames_decoded"] == 0
    assert idle["mtu"] is None

    coordinator._ble_listener = _Listener()  # ruff: ignore[private-member-access]  # isort: skip
    running = JackerySolarVaultCoordinator.ble_observations(coordinator)["dev1"]
    assert running["enabled"] is True
    assert running["running"] is True
    assert running["frames_decoded"] == 0
    assert running["mtu"] == 517  # ruff: ignore[magic-value-comparison]  # isort: skip


def test_coordinator_send_ble_command_json_compacts_dict_body() -> None:
    """Dict service bodies are compact-JSON encoded before GATT write."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    class _Entry:
        data: dict[str, object] = {}  # ruff: ignore[mutable-class-default]  # isort: skip
        options = {  # ruff: ignore[mutable-class-default]  # isort: skip
            CONF_ENABLE_BLE_TRANSPORT: True,
            "enable_ble_writes": True,
        }

    captured: dict[str, object] = {}

    class _Listener:
        async def async_send_command(  # ruff: ignore[too-many-parameters, unused-self]  # isort: skip
            self,
            device_id: str,
            *,
            msg_id: int,
            ble_msg_type: int,
            body: bytes,
            timeout_sec: float = 10.0,
            wait_for_ack: bool = False,
            ack_timeout_sec: float = 5.0,
            mtu_override: int | None = None,
            expected_profile: str | None = None,
        ) -> bool:
            """Capture the listener-level write parameters."""
            captured["device_id"] = device_id
            captured["msg_id"] = msg_id
            captured["ble_msg_type"] = ble_msg_type
            captured["body"] = body
            captured["wait_for_ack"] = wait_for_ack
            captured["ack_timeout_sec"] = ack_timeout_sec
            captured["mtu_override"] = mtu_override
            captured["expected_profile"] = expected_profile
            return True

    async def _run() -> None:
        """Verify async_send_ble_command JSON-compacts dict bodies.

        The wrapper keeps the wire-header parameter names (``cmd`` is the
        BLE message type, ``flags`` carries the actionId) and must map
        them onto the listener's ``ble_msg_type``/``msg_id``. Only
        catalog-known (actionId, bleMsgType) pairs pass the gate, so the
        test uses the READ_DEVICE_INFO pair (3011, 106) which still has
        BLE support in FW 2.4.1.
        """
        self = cast(
            "Any",
            JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
        )
        self.entry = _Entry()
        self._ble_listener = _Listener()
        sent = await JackerySolarVaultCoordinator.async_send_ble_command(
            self,
            "dev1",
            cmd=106,
            body={"cmd": 106, "swEps": 1},
            flags=3011,
        )
        assert sent is True

        assert captured == {
            "device_id": "dev1",
            "msg_id": 3011,
            "ble_msg_type": 106,
            "body": b'{"cmd":106,"swEps":1}',
            "wait_for_ack": False,
            "ack_timeout_sec": DEFAULT_BLE_ACK_TIMEOUT_SEC,
            "mtu_override": None,
            "expected_profile": "home",
        }

    asyncio.run(_run())


def test_coordinator_ble_first_leaves_cmd_zero_mqtt_only() -> None:
    """cmd=0 actions are not sent through the experimental BLE writer."""
    captured: dict[str, object] = {}

    async def _run() -> None:
        self = cast(
            "Any",
            JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
        )

        async def _send_ble(*_args: object, **_kwargs: object) -> bool:  # ruff: ignore[unused-async]  # isort: skip
            """Guard that prevents attempting BLE sends for command 0.

            Raises:
                AssertionError: Always raised with message "cmd=0 must not attempt BLE" to indicate command 0 must not be sent over BLE.
            """  # ruff: ignore[line-too-long]  # isort: skip
            raise AssertionError("cmd=0 must not attempt BLE")  # ruff: ignore[raise-exception-with-message]  # isort: skip

        async def _publish_mqtt(  # ruff: ignore[too-many-parameters, unused-async]  # isort: skip
            device_id: str,
            *,
            message_type: str,
            action_id: int,
            cmd: int,
            body_fields: dict[str, object],
            cloud_attempt: object | None = None,
            ensure_mqtt: bool = True,
        ) -> None:
            """Publish a device-specific command message to MQTT with the given action, command, and body fields.

            Parameters:
                device_id (str): Unique identifier of the target device.
                message_type (str): MQTT message topic suffix or type identifier used for routing.
                action_id (int): Protocol action identifier associated with this message.
                cmd (int): Numeric command identifier included in the message body.
                body_fields (dict[str, object]): Additional payload fields to include in the MQTT message.
                ensure_mqtt (bool): If True, ensure the message is delivered via MQTT (fallback behavior may be enforced); if False, allow non-MQTT delivery paths.
            """  # ruff: ignore[line-too-long]  # isort: skip
            del cloud_attempt
            captured["device_id"] = device_id
            captured["message_type"] = message_type
            captured["action_id"] = action_id
            captured["cmd"] = cmd
            captured["body_fields"] = body_fields
            captured["ensure_mqtt"] = ensure_mqtt

        self.async_send_ble_command = _send_ble
        self._async_publish_command = _publish_mqtt
        await JackerySolarVaultCoordinator._async_publish_command_ble_first(  # ruff: ignore[private-member-access]  # isort: skip
            self,
            "dev1",
            message_type="SendWeatherAlert",
            action_id=3040,
            cmd=0,
            body_fields={"wpc": 30},
        )
        assert captured == {
            "device_id": "dev1",
            "message_type": "SendWeatherAlert",
            "action_id": 3040,
            "cmd": 0,
            "body_fields": {"wpc": 30},
            "ensure_mqtt": True,
        }


def test_command_body_for_transport_parses_cmd_defensively() -> None:
    """Transport command bodies accept integral text and reject bad values."""
    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    assert JackerySolarVaultCoordinator._command_body_for_transport(  # ruff: ignore[private-member-access]  # isort: skip
        {"swEps": 1},
        cmd="107.0",
    ) == {"swEps": 1, FIELD_CMD: 107}
    assert JackerySolarVaultCoordinator._command_body_for_transport(  # ruff: ignore[private-member-access]  # isort: skip
        {"wpc": 30},
        cmd=0,
    ) == {"wpc": 30}

    for bad_cmd in (True, float("nan"), "107.5"):
        with pytest.raises(ValueError, match="cmd must be an integer"):
            JackerySolarVaultCoordinator._command_body_for_transport(  # ruff: ignore[private-member-access]  # isort: skip
                {},
                cmd=bad_cmd,
            )


def test_send_ble_service_body_accepts_dict_and_json_string() -> None:
    """Service body normalization accepts the two user-facing input shapes."""
    from custom_components.jackery_solarvault import services  # ruff: ignore[import-outside-top-level]  # isort: skip

    assert services._ble_body_from_service({"cmd": 107}, "dev1") == {"cmd": 107}  # ruff: ignore[private-member-access]  # isort: skip
    assert services._ble_body_from_service('{"cmd":107,"swEps":1}', "dev1") == {  # ruff: ignore[private-member-access]  # isort: skip
        "cmd": 107,
        "swEps": 1,
    }
    with pytest.raises(ServiceValidationError):
        services._ble_body_from_service("[1,2,3]", "dev1")  # ruff: ignore[private-member-access]  # isort: skip
    with pytest.raises(ServiceValidationError):
        services._ble_body_from_service("{bad json", "dev1")  # ruff: ignore[private-member-access]  # isort: skip


def test_device_bluetooth_key_falls_back_to_system_meta() -> None:
    """A system response may put the AES key at system level, not per-device.

    The synthetic ``/v1/device/system/list`` fixture has
    ``data[].bluetoothKey == "MDEyMzQ1Njc4OWFiY2RlZg=="`` at
    the system level and ``data[].devices[0].bluetoothKey == null`` for
    the main device. Before this regression test the integration only
    looked at the per-device slot and silently failed to decrypt BLE
    notify frames with ``decode_error="no bluetoothKey for device"`` —
    visible in BLE-transport diagnostics.
    """
    self = cast(
        "Any",
        JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
    )
    self.data = None
    self._device_index = {
        "573702884982521856": {
            PAYLOAD_DEVICE_META: {
                # Key is null at device level — matches the live HTTP shape.
                FIELD_BLUETOOTH_KEY: None,
            },
            PAYLOAD_SYSTEM_META: {
                # System-level key — base64-decoded "0123456789abcdef".
                FIELD_BLUETOOTH_KEY: "MDEyMzQ1Njc4OWFiY2RlZg==",
            },
        }
    }
    key = JackerySolarVaultCoordinator.device_bluetooth_key(self, "573702884982521856")
    assert key == b"0123456789abcdef"


def test_device_bluetooth_key_prefers_device_meta_when_both_set() -> None:
    """A per-device key (newer firmware?) wins over the system-level key.

    Future firmware may migrate the key down to the per-device slot. The
    lookup picks the most specific value so the integration stays
    forwards-compatible.
    """
    self = cast(
        "Any",
        JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
    )
    self.data = None
    # Two distinct valid keys so we can tell which one came back.
    device_key = base64.b64encode(b"D" * 16).decode("ascii")
    system_key = base64.b64encode(b"S" * 16).decode("ascii")
    self._device_index = {
        "dev1": {
            PAYLOAD_DEVICE_META: {FIELD_BLUETOOTH_KEY: device_key},
            PAYLOAD_SYSTEM_META: {FIELD_BLUETOOTH_KEY: system_key},
        }
    }
    assert JackerySolarVaultCoordinator.device_bluetooth_key(self, "dev1") == b"D" * 16


def test_serial_resolver_strips_http_prefix_letter() -> None:
    """BLE-broadcast serial maps to its HTTP counterpart even with a model letter.

    Live capture 2026-05-16: HTTP returns ``HR2C04000280HH3`` while the
    BLE manufacturer-data field carries ``R2C04000280HH3`` (no leading
    H). The coordinator's ``device_id_for_ble_serial`` must accept the
    BLE form as a suffix of the HTTP form.
    """
    # Build a stub instance just enough to exercise the lookup. We bypass
    # __init__ because the coordinator constructor pulls in HA fixtures
    # that the static-test harness can't load on Windows.
    self = cast(
        "Any",
        JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
    )
    self._device_index = {
        "573702884982521856": {
            PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: "HR2C04000280HH3"},
        }
    }

    assert (
        JackerySolarVaultCoordinator.device_id_for_ble_serial(self, "R2C04000280HH3")
        == "573702884982521856"
    )
    # Exact match also works (future firmware may align them).
    assert (
        JackerySolarVaultCoordinator.device_id_for_ble_serial(self, "HR2C04000280HH3")
        == "573702884982521856"
    )
    # Unknown serial returns None so the listener can fall through quietly.
    assert (
        JackerySolarVaultCoordinator.device_id_for_ble_serial(self, "DOESNOTEXIST")
        is None
    )


# ---------------------------------------------------------------------------
# BLE write-path ACK correlation
# ---------------------------------------------------------------------------


class _HassStub:
    """Expose task creation and the running HA lifecycle to the listener."""

    is_stopping = False

    @property
    def loop(self) -> object:
        return asyncio.get_running_loop()

    def async_create_background_task(  # ruff: ignore[unused-self]  # isort: skip
        self,
        target: Coroutine[Any, Any, None],
        *,
        name: str,
        eager_start: bool = True,
    ) -> asyncio.Task[None]:
        """Create the listener-owned task without a full HA instance."""
        del eager_start
        return asyncio.create_task(target, name=name)


def _build_bare_listener(key: bytes | None = None) -> JackeryBleListener:
    """Return a real JackeryBleListener wired with inert callbacks.

    Uses the actual constructor so the test attribute set can never
    drift from the implementation; tests attach fake GATT sessions via
    :func:`_attach_session` instead of patching privates.
    """

    async def _sink(_device_id: str, _observation: object) -> bool:  # ruff: ignore[unused-async]  # isort: skip
        return True

    return JackeryBleListener(
        cast("Any", _HassStub()),
        _sink,
        key_resolver=lambda _device_id: key,
        ble_address_resolver=lambda _device_id: None,
        connect_backoff_remaining=lambda _device_id, _horizon: 0.0,
        connect_backoff_note_failure=lambda _device_id, _horizon: 0.0,
        connect_backoff_note_success=lambda _device_id: None,
    )


def _attach_session(
    listener: JackeryBleListener,
    device_id: str,
    client: object,
) -> _GattSession:
    """Install a fake connected GATT session for ``device_id``."""
    typed_client = cast("BleakClient", client)
    session = listener._install_session(  # ruff: ignore[private-member-access]
        device_id,
        typed_client,
        generation=1,
    )
    session.notify_started = True
    listener._record_negotiated_mtu(  # ruff: ignore[private-member-access]
        device_id,
        typed_client,
        session=session,
    )
    return session


def test_listener_install_session_cannot_replace_retained_owner() -> None:
    """A failed old teardown keeps exclusive ownership until it is retried."""
    listener = _build_bare_listener()
    old_client = object()
    old_session = _attach_session(listener, "dev", old_client)
    new_client = object()

    with pytest.raises(RuntimeError, match="still owns"):
        listener._install_session("dev", cast("BleakClient", new_client), generation=2)  # ruff: ignore[private-member-access]  # isort: skip

    assert listener._sessions["dev"] is old_session  # ruff: ignore[private-member-access]  # isort: skip
    assert listener._clients["dev"] is old_client  # ruff: ignore[private-member-access]  # isort: skip
    assert old_session.active is True


def test_listener_async_start_propagates_previous_stop_failure() -> None:
    """Restart cannot erase a failed stop while its sessions remain owned."""

    async def _run() -> None:
        listener = _build_bare_listener()

        async def _failed_stop() -> None:  # ruff: ignore[unused-async]  # isort: skip
            raise RuntimeError("prior stop failed")  # ruff: ignore[raise-exception-with-message]  # isort: skip

        stop_task = asyncio.create_task(_failed_stop())
        await asyncio.sleep(0)
        listener._stop_task = stop_task  # ruff: ignore[private-member-access]  # isort: skip
        bluetooth_module = type(
            "_BluetoothModule",
            (),
            {
                "BluetoothScanningMode": type(
                    "_ScanningMode",
                    (),
                    {"ACTIVE": object()},
                ),
                "async_register_callback": staticmethod(
                    lambda *_args, **_kwargs: lambda: None
                ),
            },
        )()

        try:
            with (
                patch.dict(
                    "sys.modules",
                    {"homeassistant.components.bluetooth": bluetooth_module},
                ),
                pytest.raises(RuntimeError, match="prior stop failed"),
            ):
                await listener.async_start(["dev"])
        finally:
            with contextlib.suppress(RuntimeError):
                stop_task.result()
            for unregister in listener._unregister_callbacks:  # ruff: ignore[private-member-access]  # isort: skip
                unregister()
            listener._unregister_callbacks.clear()  # ruff: ignore[private-member-access]  # isort: skip

        assert listener._stop_task is stop_task  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_connection_runner_retries_retained_teardown_before_connect() -> None:
    """Advertisements cannot connect a replacement over retained GATT ownership."""

    async def _run() -> None:
        listener = _build_bare_listener()
        retained = _attach_session(listener, "dev", object())
        teardown_calls = 0
        lookup_calls = 0

        async def _retry_teardown(  # ruff: ignore[unused-async]  # isort: skip
            device_id: str,
            session: _GattSession,
        ) -> None:
            nonlocal teardown_calls
            assert device_id == "dev"
            assert session is retained
            teardown_calls += 1
            listener._stop_event.set()  # ruff: ignore[private-member-access]  # isort: skip
            raise RuntimeError("disconnect still failed")  # ruff: ignore[raise-exception-with-message]  # isort: skip

        class _BluetoothModule:
            @staticmethod
            def async_ble_device_from_address(
                _hass: object,
                _address: str,
                *,
                connectable: bool,
            ) -> None:
                nonlocal lookup_calls
                assert connectable is True
                lookup_calls += 1

        cast("Any", listener)._teardown_session = _retry_teardown  # ruff: ignore[private-member-access]
        listener._ha_bluetooth = cast("Any", _BluetoothModule())  # ruff: ignore[private-member-access]  # isort: skip

        await asyncio.wait_for(
            listener._async_run_connection("dev", "AA:BB:CC:DD:EE:FF"),  # ruff: ignore[private-member-access]  # isort: skip
            timeout=0.2,
        )

        assert teardown_calls == 1
        assert lookup_calls == 0
        assert listener._sessions["dev"] is retained  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_notification_queue_preserves_every_burst_frame() -> None:
    """A burst larger than the legacy queue bound must remain lossless and ordered."""

    async def _run() -> None:
        delivered: list[bytes] = []

        async def _sink(_device_id: str, observation: object) -> bool:  # ruff: ignore[unused-async]  # isort: skip
            delivered.append(cast("Any", observation).raw_bytes)
            return True

        listener = _build_bare_listener()
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        session = _attach_session(listener, "dev", object())
        frames = [index.to_bytes(2, "big") for index in range(130)]

        for frame in frames:
            listener._schedule_notification("dev", session, frame)  # ruff: ignore[private-member-access]  # isort: skip

        timestamps = [queued_at for queued_at, _size in session.notify_pending_metadata]
        assert len(timestamps) == len(frames)
        assert timestamps == sorted(timestamps)
        assert all(queued_at > 0 for queued_at in timestamps)

        await asyncio.wait_for(session.notify_queue.join(), timeout=1.0)
        notify_task = session.notify_task
        if notify_task is not None:
            await notify_task

        assert delivered == frames
        assert listener.stats_for("dev").notify_frames_dropped == 0

    asyncio.run(_run())


def test_listener_notification_queue_exposes_pending_bytes_and_oldest_age() -> None:
    """Lossless backlog pressure is observable in bytes, depth, and age."""

    async def _run() -> None:
        sink_started = asyncio.Event()
        release_sink = asyncio.Event()

        async def _sink(_device_id: str, _observation: object) -> bool:
            sink_started.set()
            await release_sink.wait()
            return True

        listener = _build_bare_listener()
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        session = _attach_session(listener, "dev", object())
        listener._schedule_notification("dev", session, b"first")  # ruff: ignore[private-member-access]  # isort: skip
        listener._schedule_notification("dev", session, b"second-longer")  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(sink_started.wait(), timeout=1.0)
        await asyncio.sleep(0.01)

        stats = listener.stats_for("dev")
        try:
            pending_depth = stats.notify_queue_depth
            pending_bytes = stats.notify_queue_bytes
            high_watermark_bytes = stats.notify_queue_high_watermark_bytes
            oldest_age = stats.notify_queue_oldest_age_sec
        finally:
            release_sink.set()
            await asyncio.wait_for(session.notify_queue.join(), timeout=1.0)

        assert pending_depth == 2  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert pending_bytes == len(b"firstsecond-longer")
        assert high_watermark_bytes >= pending_bytes
        assert oldest_age > 0
        stats = listener.stats_for("dev")
        assert stats.notify_queue_depth == 0
        assert stats.notify_queue_bytes == 0
        assert stats.notify_queue_oldest_age_sec == 0

    asyncio.run(_run())


def test_listener_notification_preserves_callback_arrival_timestamp() -> None:
    """A queued BLE value keeps its callback time across a blocked FIFO sink."""

    async def _run() -> None:
        observations: list[Any] = []
        first_started = asyncio.Event()
        release_first = asyncio.Event()

        async def _sink(_device_id: str, observation: object) -> bool:
            observations.append(observation)
            if len(observations) == 1:
                first_started.set()
                await release_first.wait()
            return True

        listener = _build_bare_listener()
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        session = _attach_session(listener, "dev", object())
        listener._schedule_notification("dev", session, b"first")  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(first_started.wait(), timeout=1.0)
        listener._schedule_notification("dev", session, b"queued")  # ruff: ignore[private-member-access]  # isort: skip
        callback_deadline = datetime.now(UTC)
        await asyncio.sleep(0.01)
        release_first.set()
        await asyncio.wait_for(session.notify_queue.join(), timeout=1.0)

        assert [item.raw_bytes for item in observations] == [b"first", b"queued"]
        assert observations[1].received_at <= callback_deadline

    asyncio.run(_run())


def test_listener_forwards_incomplete_decoded_fragment_to_sink() -> None:
    """Every accepted raw callback reaches the sink even before reassembly completes."""

    async def _run() -> None:
        key = b"k" * 16
        observations: list[BleFrameObservation] = []

        async def _sink(  # ruff: ignore[unused-async]  # isort: skip
            _device_id: str,
            observation: BleFrameObservation,
        ) -> bool:
            observations.append(observation)
            return False

        listener = _build_bare_listener(key)
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        session = _attach_session(listener, "dev", object())
        raw = encrypt_binary_notify(
            build_binary_frame(
                cmd=120,
                flags=3022,
                body=b'{"outPw":',
                frame_index=1,
                chunk_count=2,
                security=1,
            ),
            key,
            iv=b"1" * BLE_AES_IV_LEN,
        )

        await listener._handle_notification(  # ruff: ignore[private-member-access]  # isort: skip
            "dev",
            raw,
            session=session,
            notify_sequence=1,
            received_at=datetime.now(UTC),
            accepted=True,
        )

        assert len(observations) == 1
        assert observations[0].raw_bytes == raw
        assert observations[0].parsed is not None
        assert observations[0].parsed.frame_index == 1
        assert observations[0].parsed.chunk_count == 2  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert observations[0].delivery_id is not None
        listener._clear_frame_assemblies("dev", session)  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_accepted_fragments_reassemble_after_disconnect_callback() -> None:
    """Disconnect metadata cannot invalidate fragments already queued by Bleak."""

    async def _run() -> None:
        key = b"k" * 16
        sink_started = asyncio.Event()
        release_sink = asyncio.Event()
        observations: list[BleFrameObservation] = []

        async def _sink(
            _device_id: str,
            observation: BleFrameObservation,
        ) -> bool:
            observations.append(observation)
            if observation.raw_bytes == b"block":
                sink_started.set()
                await release_sink.wait()
            return True

        listener = _build_bare_listener(key)
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        client = object()
        session = _attach_session(listener, "dev", client)
        body = b'{"outPw":596}'
        first = encrypt_binary_notify(
            build_binary_frame(
                cmd=120,
                flags=3022,
                body=body[:9],
                frame_index=1,
                chunk_count=2,
                security=1,
            ),
            key,
            iv=b"1" * BLE_AES_IV_LEN,
        )
        second = encrypt_binary_notify(
            build_binary_frame(
                cmd=120,
                flags=3022,
                body=body[9:],
                frame_index=2,
                chunk_count=2,
                security=2,
            ),
            key,
            iv=b"2" * BLE_AES_IV_LEN,
        )

        listener._schedule_notification("dev", session, b"block")  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(sink_started.wait(), timeout=1.0)
        listener._schedule_notification("dev", session, first)  # ruff: ignore[private-member-access]  # isort: skip
        listener._schedule_notification("dev", session, second)  # ruff: ignore[private-member-access]  # isort: skip
        listener._on_disconnect(  # ruff: ignore[private-member-access]  # isort: skip
            "dev",
            generation=session.generation,
            client=cast("BleakClient", client),
        )
        release_sink.set()
        await asyncio.wait_for(session.notify_queue.join(), timeout=1.0)

        complete = [
            item
            for item in observations
            if item.parsed is not None and item.parsed.body == body
        ]
        assert len(complete) == 1
        assert session.accepting_notifications is False
        await listener._teardown_session("dev", session)  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_teardown_accepts_notifications_until_stop_notify_cutoff() -> None:
    """Frames arriving while stop_notify is pending remain accepted and ordered."""

    class _Client:
        is_connected = True

        def __init__(self) -> None:
            self.stop_notify_started = asyncio.Event()
            self.release_stop_notify = asyncio.Event()

        async def stop_notify(self, _uuid: str) -> None:
            self.stop_notify_started.set()
            await self.release_stop_notify.wait()

        async def disconnect(self) -> None:
            self.is_connected = False

    async def _run() -> None:
        delivered: list[bytes] = []

        async def _sink(_device_id: str, observation: object) -> bool:  # ruff: ignore[unused-async]  # isort: skip
            delivered.append(cast("Any", observation).raw_bytes)
            return True

        listener = _build_bare_listener()
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        client = _Client()
        session = _attach_session(listener, "dev", client)
        session.notify_started = True
        teardown = asyncio.create_task(listener._teardown_session("dev", session))  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(client.stop_notify_started.wait(), timeout=1.0)

        listener._schedule_notification("dev", session, b"during-cutoff")  # ruff: ignore[private-member-access]  # isort: skip
        client.release_stop_notify.set()
        await asyncio.wait_for(teardown, timeout=1.0)

        assert delivered == [b"during-cutoff"]
        assert session.notify_queue.empty()

    asyncio.run(_run())


def test_listener_teardown_retains_ownership_while_accepted_sink_is_blocked() -> None:
    """A drain deadline cannot orphan a session that still owns accepted data."""

    async def _run() -> None:
        release_sink = asyncio.Event()
        sink_started = asyncio.Event()

        async def _sink(_device_id: str, _observation: object) -> bool:
            sink_started.set()
            await release_sink.wait()
            return True

        listener = _build_bare_listener()
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        session = _attach_session(listener, "dev", object())
        listener._schedule_notification("dev", session, b"accepted")  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(sink_started.wait(), timeout=1.0)

        with patch(
            "custom_components.jackery_solarvault.client.ble_transport._STOP_TIMEOUT_SEC",
            0.01,
        ):
            teardown = asyncio.create_task(listener._teardown_session("dev", session))  # ruff: ignore[private-member-access]  # isort: skip
            try:
                await asyncio.sleep(0.03)
                assert not teardown.done()
                assert listener._sessions["dev"] is session  # ruff: ignore[private-member-access]  # isort: skip
            finally:
                release_sink.set()
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    await asyncio.wait_for(teardown, timeout=1.0)

        assert listener._sessions == {}  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_teardown_retains_failed_disconnect_ownership() -> None:
    """A connected client that cannot disconnect is not reported as stopped."""

    class _Client:
        is_connected = True

        async def stop_notify(self, _uuid: str) -> None:  # ruff: ignore[unused-self]  # isort: skip
            return

        async def disconnect(self) -> None:  # ruff: ignore[unused-self]  # isort: skip
            raise RuntimeError("disconnect failed")  # ruff: ignore[raise-exception-with-message]  # isort: skip

    async def _run() -> None:
        listener = _build_bare_listener()
        client = _Client()
        session = _attach_session(listener, "dev", client)
        session.notify_started = True

        with pytest.raises(RuntimeError, match="disconnect failed"):
            await listener._teardown_session("dev", session)  # ruff: ignore[private-member-access]  # isort: skip

        assert listener._sessions["dev"] is session  # ruff: ignore[private-member-access]  # isort: skip
        assert listener._clients["dev"] is client  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_async_stop_drains_every_accepted_notification() -> None:
    """Shutdown fences new BLE ingress but delivers every already accepted frame."""

    async def _run() -> None:
        delivered: list[bytes] = []
        sink_started = asyncio.Event()
        release_sink = asyncio.Event()

        async def _sink(_device_id: str, observation: object) -> bool:
            sink_started.set()
            await release_sink.wait()
            delivered.append(cast("Any", observation).raw_bytes)
            return True

        listener = _build_bare_listener()
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        session = _attach_session(listener, "dev", object())
        listener._schedule_notification("dev", session, b"first")  # ruff: ignore[private-member-access]  # isort: skip
        listener._schedule_notification("dev", session, b"second")  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(sink_started.wait(), timeout=1.0)

        stop_task = asyncio.create_task(listener.async_stop())
        await asyncio.sleep(0)
        release_sink.set()
        await asyncio.wait_for(stop_task, timeout=1.0)

        assert delivered == [b"first", b"second"]
        assert session.notify_queue.empty()

    asyncio.run(_run())


def test_listener_stop_waits_for_all_session_teardowns_before_raising() -> None:
    """One failed device teardown cannot orphan a still-running sibling."""

    async def _run() -> None:
        second_started = asyncio.Event()
        release_second = asyncio.Event()
        second_finished = asyncio.Event()
        listener = _build_bare_listener()
        _attach_session(listener, "dev-a", object())
        _attach_session(listener, "dev-b", object())

        async def _teardown(
            device_id: str,
            _session: _GattSession,
        ) -> None:
            if device_id == "dev-a":
                raise RuntimeError("first teardown failed")  # ruff: ignore[raise-exception-with-message]  # isort: skip
            second_started.set()
            await release_second.wait()
            second_finished.set()

        cast("Any", listener)._teardown_session = _teardown  # ruff: ignore[private-member-access]
        stop_task = asyncio.create_task(listener._async_stop_impl())  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(second_started.wait(), timeout=1.0)
        await asyncio.sleep(0)
        completed_before_sibling = stop_task.done()
        release_second.set()
        with pytest.raises(RuntimeError, match="first teardown failed"):
            await asyncio.wait_for(stop_task, timeout=1.0)
        assert not completed_before_sibling
        assert second_finished.is_set()

    asyncio.run(_run())


def test_listener_stop_task_is_homeassistant_owned() -> None:
    """Cancellation-safe listener stop work is visible to Home Assistant."""

    async def _run() -> None:
        task_names: list[str] = []

        class _OwnedHass(_HassStub):
            def async_create_background_task(  # ruff: ignore[unused-self]  # isort: skip
                self,
                target: Coroutine[Any, Any, None],
                *,
                name: str,
                eager_start: bool = True,
            ) -> asyncio.Task[None]:
                del eager_start
                task_names.append(name)
                return asyncio.create_task(target, name=name)

        async def _sink(  # ruff: ignore[unused-async]  # isort: skip
            _device_id: str,
            _observation: object,
        ) -> bool:
            return True

        listener = JackeryBleListener(
            cast("Any", _OwnedHass()),
            _sink,
            key_resolver=lambda _device_id: None,
            ble_address_resolver=lambda _device_id: None,
            connect_backoff_remaining=lambda _device_id, _horizon: 0.0,
            connect_backoff_note_failure=lambda _device_id, _horizon: 0.0,
            connect_backoff_note_success=lambda _device_id: None,
        )

        await listener.async_stop()

        assert "jackery_ble_listener_stop" in task_names

    asyncio.run(_run())


def test_listener_outer_consumer_cancellation_delivers_accepted_frame_once() -> None:
    """Cancelling the FIFO owner cannot cancel or duplicate its in-flight sink call."""

    async def _run() -> None:
        sink_calls = 0
        delivered: list[bytes] = []
        sink_started = asyncio.Event()
        release_sink = asyncio.Event()

        async def _sink(_device_id: str, observation: object) -> bool:
            nonlocal sink_calls
            sink_calls += 1
            sink_started.set()
            await release_sink.wait()
            delivered.append(cast("Any", observation).raw_bytes)
            return True

        listener = _build_bare_listener()
        listener._sink = _sink  # ruff: ignore[private-member-access]  # isort: skip
        session = _attach_session(listener, "dev", object())
        listener._schedule_notification("dev", session, b"accepted")  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(sink_started.wait(), timeout=1.0)
        notify_task = session.notify_task
        assert notify_task is not None

        notify_task.cancel()
        await asyncio.sleep(0)
        release_sink.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(notify_task, timeout=1.0)

        assert sink_calls == 1
        assert delivered == [b"accepted"]
        assert session.notify_queue.empty()

    asyncio.run(_run())


def test_listener_stop_does_not_cancel_disconnect_already_in_progress() -> None:
    """A cooperative stop lets the connection runner finish GATT teardown once."""

    class _Client:
        is_connected = True

        def __init__(self) -> None:
            self.disconnect_calls = 0
            self.disconnect_started = asyncio.Event()
            self.disconnect_cancelled = asyncio.Event()
            self.release_disconnect = asyncio.Event()

        async def disconnect(self) -> None:
            self.disconnect_calls += 1
            self.disconnect_started.set()
            try:
                await self.release_disconnect.wait()
            except asyncio.CancelledError:
                self.disconnect_cancelled.set()
                raise
            self.is_connected = False

    async def _run() -> None:
        listener = _build_bare_listener()
        client = _Client()
        session = _attach_session(listener, "dev", client)
        runner = asyncio.create_task(
            listener._teardown_session("dev", session),  # ruff: ignore[private-member-access]  # isort: skip
            name="test_ble_teardown_runner",
        )
        listener._connections["dev"] = runner  # ruff: ignore[private-member-access]  # isort: skip
        await asyncio.wait_for(client.disconnect_started.wait(), timeout=1.0)

        stop_task = asyncio.create_task(listener.async_stop())
        await asyncio.sleep(0)
        was_cancelled = client.disconnect_cancelled.is_set()
        client.release_disconnect.set()
        await asyncio.wait_for(stop_task, timeout=1.0)

        assert was_cancelled is False
        assert client.disconnect_calls == 1
        assert runner.done()
        assert not runner.cancelled()
        assert listener._sessions == {}  # ruff: ignore[private-member-access]  # isort: skip
        assert listener._clients == {}  # ruff: ignore[private-member-access]  # isort: skip
        assert listener._connections == {}  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_resolves_pending_ack_on_matching_cmd() -> None:
    """A decoded notify with the same cmd completes the pending ack future."""
    captured: dict[str, object] = {}

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, _uuid: str, blob: bytes, *, response: bool
        ) -> None:
            """Record the GATT write payload and response flag."""
            captured["blob"] = bytes(blob)
            captured["response"] = response

    async def _run() -> None:
        """Send with wait_for_ack and resolve it via a matching echo.

        App 2.4.0 does not expose the outbound msg_id as a response
        transaction ID. A newer frame in the same session with the expected
        BLE message type therefore completes the serialized ACK wait even
        when its observed flags field differs.
        """
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        session = _attach_session(listener, "dev", _FakeClient())

        async def _drive_ack() -> None:
            # Give async_send_command a tick to register its pending ack
            # and to issue the write, then synthesise the echo frame the
            # device would have pushed back on the notify channel.
            await asyncio.sleep(0)
            echo_plain = build_binary_frame(
                cmd=107,
                flags=0x002C,
                body=b'{"cmd":107,"swEps":1}',
            )
            echo_blob = encrypt_binary_notify(echo_plain, key)
            session.notify_sequence += 1
            await listener._handle_notification(  # ruff: ignore[private-member-access]  # isort: skip
                "dev",
                echo_blob,
                session=session,
                notify_sequence=session.notify_sequence,
            )

        sender = listener.async_send_command(
            "dev",
            msg_id=3022,
            ble_msg_type=107,
            body=b'{"swEps":1}',
            wait_for_ack=True,
            ack_timeout_sec=2.0,
        )
        sent, _ = await asyncio.gather(sender, _drive_ack())
        assert sent is True
        stats = listener.stats_for("dev")
        assert stats.acks_received == 1
        assert stats.acks_timed_out == 0
        assert stats.last_ack_at is not None
        assert listener._pending_acks == {}  # ruff: ignore[private-member-access]  # isort: skip
        # The frame round-trips through the real decoder.
        parsed = BleBinaryFrame.__name__  # smoke import
        del parsed

    asyncio.run(_run())


def test_listener_ack_timeout_raises_runtime_error() -> None:
    """Verify that sending a command with `wait_for_ack=True` that receives no notify within `ack_timeout_sec`
    raises a `RuntimeError`, increments the device's `acks_timed_out` stat, and clears pending ack state.

    After the timeout the listener's `acks_received` remains 0, `acks_timed_out` increases by 1, and the
    pending ack registry is empty so late notifications cannot resolve the timed-out future.
    """  # ruff: ignore[incorrect-blank-line-after-docstring-summary, line-too-long]  # isort: skip

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, _uuid: str, _blob: bytes, *, response: bool
        ) -> None:
            return None

    async def _run() -> None:
        """Assert ack-timeout behaviour and pending-ack cleanup."""
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        _attach_session(listener, "dev", _FakeClient())

        with pytest.raises(RuntimeError, match="ack timeout"):
            await listener.async_send_command(
                "dev",
                msg_id=3022,
                ble_msg_type=107,
                body=b'{"swEps":1}',
                wait_for_ack=True,
                ack_timeout_sec=0.05,
            )
        stats = listener.stats_for("dev")
        assert stats.acks_received == 0
        assert stats.acks_timed_out == 1
        # Pending bucket is cleaned up so a later notify doesn't fire
        # into a dropped future.
        assert listener._pending_acks == {}  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_ack_cmd_filter_ignores_mismatched_cmd() -> None:
    """A notify with a non-listed cmd does not satisfy a cmd-filtered ack."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    import base64  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.client.ble import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        build_binary_frame,
        encrypt_binary_notify,
    )

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, _uuid: str, _blob: bytes, *, response: bool
        ) -> None:
            return None

    async def _run() -> None:
        """A mismatched echo must not resolve the pending ACK; the matching one must.

        ACK matching uses the newer notify sequence, session ownership and
        BLE message type; the observed flags field is not a transaction ID.
        """
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        session = _attach_session(listener, "dev", _FakeClient())

        async def _drive_wrong_pair_then_right_pair() -> None:
            await asyncio.sleep(0)
            # First a frame with a foreign (msg_id, type) pair — must NOT
            # complete the pending ack.
            mismatched = encrypt_binary_notify(
                build_binary_frame(cmd=42, flags=9999, body=b"unrelated"), key
            )
            session.notify_sequence += 1
            await listener._handle_notification(  # ruff: ignore[private-member-access]  # isort: skip
                "dev",
                mismatched,
                session=session,
                notify_sequence=session.notify_sequence,
            )
            assert listener._pending_acks.get("dev"), (  # ruff: ignore[private-member-access]  # isort: skip
                "mismatched echo must leave the pending ack registered"
            )
            # Then the expected echo — this fulfils the future.
            matching = encrypt_binary_notify(
                build_binary_frame(cmd=107, flags=0x002C, body=b'{"ok":1}'), key
            )
            session.notify_sequence += 1
            await listener._handle_notification(  # ruff: ignore[private-member-access]  # isort: skip
                "dev",
                matching,
                session=session,
                notify_sequence=session.notify_sequence,
            )

        sender = listener.async_send_command(
            "dev",
            msg_id=3022,
            ble_msg_type=107,
            body=b'{"swEps":1}',
            wait_for_ack=True,
            ack_timeout_sec=2.0,
        )
        sent, _ = await asyncio.gather(sender, _drive_wrong_pair_then_right_pair())
        assert sent is True
        stats = listener.stats_for("dev")
        assert stats.acks_received == 1
        assert stats.acks_timed_out == 0

    asyncio.run(_run())


def test_listener_send_command_validates_msg_id_and_type() -> None:
    """Invalid msg_id/ble_msg_type inputs fail before any pending future exists."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip

    async def _run() -> None:
        listener = _build_bare_listener(b"x" * 16)

        with pytest.raises(ValueError, match="msg_id must be an integer"):
            await listener.async_send_command(
                "dev",
                msg_id=True,
                ble_msg_type=107,
                body=b"",
            )
        with pytest.raises(ValueError, match="ble_msg_type must be an integer"):
            await listener.async_send_command(
                "dev",
                msg_id=3022,
                ble_msg_type=-1,
                body=b"",
            )

        assert listener._pending_acks == {}  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_async_stop_cancels_pending_acks() -> None:
    """Pending ack futures are cancelled on shutdown, never left dangling."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip

    async def _run() -> None:
        """Test that calling `async_stop` cancels any registered pending ACK futures and clears the listener's pending-ack registry.

        Registers two pending ACKs for different device IDs, invokes `async_stop`, and asserts both pending futures are cancelled and the listener's `_pending_acks` mapping is empty.
        """  # ruff: ignore[line-too-long]  # isort: skip
        listener = _build_bare_listener()
        # Register two pending acks manually — we are not driving a real
        # write here, just pinning the cleanup behaviour.
        session_a = _attach_session(listener, "dev1", object())
        session_b = _attach_session(listener, "dev2", object())
        ack_a = listener._register_pending_ack("dev1", session_a, 3022, 107)  # ruff: ignore[private-member-access]  # isort: skip
        ack_b = listener._register_pending_ack("dev2", session_b, 3019, 120)  # ruff: ignore[private-member-access]  # isort: skip

        await listener.async_stop()

        assert ack_a.future.cancelled()
        assert ack_b.future.cancelled()
        assert listener._pending_acks == {}  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_listener_send_command_write_failure_releases_pending_ack() -> None:
    """A failed GATT write must not leave a pending ack behind."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    import base64  # ruff: ignore[import-outside-top-level]  # isort: skip

    class _ExplodingClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, _uuid: str, _blob: bytes, *, response: bool
        ) -> None:
            """Simulate a GATT characteristic write that always fails.

            Parameters:
                _uuid (str): GATT characteristic UUID to write to.
                _blob (bytes): Bytes payload to write.
                response (bool): Whether the write requests a response from the device.

            Raises:
                RuntimeError: Always raised with message "simulated GATT failure".
            """
            raise RuntimeError("simulated GATT failure")  # ruff: ignore[raise-exception-with-message]  # isort: skip

    async def _run() -> None:
        """Clear pending ACKs after a simulated GATT write failure."""
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        _attach_session(listener, "dev", _ExplodingClient())

        with pytest.raises(RuntimeError, match="simulated GATT failure"):
            await listener.async_send_command(
                "dev",
                msg_id=3022,
                ble_msg_type=107,
                body=b'{"swEps":1}',
                wait_for_ack=True,
                ack_timeout_sec=2.0,
            )
        # Pending bucket cleared so a stray late notify cannot fulfil a
        # future the caller already gave up on.
        assert listener._pending_acks == {}  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())


def test_coordinator_send_ble_command_forwards_ack_options() -> None:
    """``async_send_ble_command`` threads the ack knobs through to the listener."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    class _Entry:
        data: dict[str, object] = {}  # ruff: ignore[mutable-class-default]  # isort: skip
        options = {  # ruff: ignore[mutable-class-default]  # isort: skip
            CONF_ENABLE_BLE_TRANSPORT: True,
            "enable_ble_writes": True,
        }

    captured: dict[str, object] = {}

    class _Listener:
        async def async_send_command(  # ruff: ignore[too-many-parameters, unused-self]  # isort: skip
            self,
            device_id: str,
            *,
            msg_id: int,
            ble_msg_type: int,
            body: bytes,
            timeout_sec: float = 10.0,
            wait_for_ack: bool = False,
            ack_timeout_sec: float = 5.0,
            mtu_override: int | None = None,
            expected_profile: str | None = None,
        ) -> bool:
            """Capture the ack knobs threaded through to the listener."""
            captured["device_id"] = device_id
            captured["msg_id"] = msg_id
            captured["ble_msg_type"] = ble_msg_type
            captured["body"] = body
            captured["wait_for_ack"] = wait_for_ack
            captured["ack_timeout_sec"] = ack_timeout_sec
            captured["mtu_override"] = mtu_override
            captured["expected_profile"] = expected_profile
            return True

    async def _run() -> None:
        self = cast(
            "Any",
            JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator),
        )
        self.entry = _Entry()
        self._ble_listener = _Listener()
        sent = await JackerySolarVaultCoordinator.async_send_ble_command(
            self,
            "dev1",
            cmd=106,
            body={"cmd": 106, "swEps": 1},
            flags=3011,
            wait_for_ack=True,
            ack_timeout_sec=3.5,
            mtu_override=120,
        )
        assert sent is True
        assert captured["msg_id"] == 3011  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert captured["ble_msg_type"] == 106  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert captured["wait_for_ack"] is True
        assert captured["expected_profile"] == "home"
        assert captured["ack_timeout_sec"] == 3.5  # ruff: ignore[magic-value-comparison, float-equality-comparison]  # isort: skip
        assert captured["mtu_override"] == 120  # ruff: ignore[magic-value-comparison]  # isort: skip

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# MTU + chunked write path
# ---------------------------------------------------------------------------


def test_split_body_for_mtu_matches_smali_budget() -> None:
    """Body chunks honour the smali ``mtu - 60`` per-frame budget."""
    from custom_components.jackery_solarvault.client.ble import chunk_size_for_mtu  # ruff: ignore[import-outside-top-level]  # isort: skip

    # Default MTU (247) → 187 bytes per chunk, matching the Android app.
    assert chunk_size_for_mtu(DEFAULT_BLE_MTU) == 187  # ruff: ignore[magic-value-comparison]  # isort: skip
    body = b"a" * 400
    chunks = split_body_for_mtu(body, DEFAULT_BLE_MTU)
    assert [len(c) for c in chunks] == [187, 187, 26]
    assert b"".join(chunks) == body

    # Empty body still emits one envelope so the writer can ship a header
    # for cmd=0 queries.
    assert split_body_for_mtu(b"", DEFAULT_BLE_MTU) == [b""]

    # Tiny MTU honours the same formula (70 - 60 = 10 bytes/chunk).
    assert split_body_for_mtu(b"abcdefghij", 70) == [b"abcdefghij"]
    assert split_body_for_mtu(b"abcdefghij" * 3, 70) == [
        b"abcdefghij",
        b"abcdefghij",
        b"abcdefghij",
    ]
    assert split_body_for_mtu(b"x" * 25, 70) == [b"x" * 10, b"x" * 10, b"x" * 5]


def test_split_body_for_mtu_rejects_mtu_below_overhead() -> None:
    """``chunk_size_for_mtu`` refuses values below the 60-byte overhead."""
    with pytest.raises(ValueError, match="below"):
        split_body_for_mtu(b"x", 23)


def test_listener_chunks_oversize_body_into_indexed_frames() -> None:
    """Verify that a body larger than the per-MTU chunk size is split into multiple indexed frames and sent as separate writes.

    Asserts that sending a >187-byte body at the default MTU (247) produces two encrypted write operations; each decrypted frame has the correct `frame_index`, `chunk_count`, and `cmd`, and the concatenation of their `body` fields equals the original payload.
    """  # ruff: ignore[line-too-long]  # isort: skip
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    import base64  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.client.ble import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        BLE_WRITE_CHAR_UUID,
        decrypt_binary_notify,
    )

    writes: list[bytes] = []

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, uuid: str, blob: bytes, *, response: bool
        ) -> None:
            assert uuid == BLE_WRITE_CHAR_UUID
            assert response is False
            writes.append(bytes(blob))

    async def _run() -> None:
        """A >187-byte body splits into two indexed frames that reassemble."""
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        _attach_session(listener, "dev", _FakeClient())

        body = b'{"big":"' + (b"A" * 200) + b'"}'  # > 187 bytes
        sent = await listener.async_send_command(
            "dev",
            msg_id=3022,
            ble_msg_type=107,
            body=body,
        )
        assert sent is True
        # Two writes for 209 bytes at MTU 247 (187 + 22).
        assert len(writes) == 2  # ruff: ignore[magic-value-comparison]  # isort: skip
        first = decrypt_binary_notify(writes[0], key)
        second = decrypt_binary_notify(writes[1], key)
        assert first.frame_index == 1
        assert first.chunk_count == 2  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert first.cmd == 107  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert len(first.body) == 187  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert second.frame_index == 2  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert second.chunk_count == 2  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert second.cmd == 107  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert second.body == body[187:]
        assert first.body + second.body == body

    asyncio.run(_run())


def test_listener_mtu_override_forces_smaller_chunks() -> None:
    """``mtu_override`` overrides the cached/default value for chunk sizing."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    import base64  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.client.ble import decrypt_binary_notify  # ruff: ignore[import-outside-top-level]  # isort: skip

    writes: list[bytes] = []

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, _uuid: str, blob: bytes, *, response: bool
        ) -> None:
            writes.append(bytes(blob))

    async def _run() -> None:
        """``mtu_override`` forces smaller chunking than the cached MTU."""
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        session = _attach_session(listener, "dev", _FakeClient())
        assert session.write_mtu == DEFAULT_BLE_MTU

        body = b"x" * 25
        # MTU 70 → 10 bytes / chunk → three frames.
        sent = await listener.async_send_command(
            "dev",
            msg_id=3022,
            ble_msg_type=42,
            body=body,
            mtu_override=70,
        )
        assert sent is True
        assert len(writes) == 3  # ruff: ignore[magic-value-comparison]  # isort: skip
        parsed = [decrypt_binary_notify(w, key) for w in writes]
        assert [p.frame_index for p in parsed] == [1, 2, 3]
        assert all(p.chunk_count == 3 for p in parsed)  # ruff: ignore[magic-value-comparison]  # isort: skip
        assert b"".join(p.body for p in parsed) == body

    asyncio.run(_run())


def test_listener_mtu_override_rejects_non_integer_value() -> None:
    """``mtu_override`` validation catches non-integer diagnostic input early."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    import base64  # ruff: ignore[import-outside-top-level]  # isort: skip

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, _uuid: str, _blob: bytes, *, response: bool
        ) -> None:
            """Fail fast when an invalid MTU write attempt occurs."""
            raise AssertionError("invalid MTU must not write to GATT")  # ruff: ignore[raise-exception-with-message]  # isort: skip

    async def _run() -> None:
        """Reject a non-integer MTU override before attempting a write."""
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        _attach_session(listener, "dev", _FakeClient())

        with pytest.raises(ValueError, match="mtu_override must be an integer"):
            await listener.async_send_command(
                "dev",
                msg_id=3022,
                ble_msg_type=42,
                body=b"x",
                mtu_override=cast("Any", float("nan")),
            )

    asyncio.run(_run())


def test_listener_mtu_for_device_falls_back_to_default() -> None:
    """An un-learnt device id surfaces the Android-app default MTU."""
    listener = _build_bare_listener()
    assert listener.mtu_for_device("unknown") == DEFAULT_BLE_MTU
    listener._mtu["known"] = 120  # ruff: ignore[private-member-access]  # isort: skip
    assert listener.mtu_for_device("known") == 120  # ruff: ignore[magic-value-comparison]  # isort: skip


def test_listener_record_negotiated_mtu_reads_bleak_mtu_size() -> None:
    """``_record_negotiated_mtu`` accepts the bleak ``mtu_size`` attribute."""
    listener = _build_bare_listener()

    class _Client:
        mtu_size = 185

    listener._record_negotiated_mtu("dev", cast("Any", _Client()))  # ruff: ignore[private-member-access]  # isort: skip
    assert listener.mtu_for_device("dev") == 185  # ruff: ignore[magic-value-comparison]  # isort: skip


def test_listener_record_negotiated_mtu_ignores_garbage() -> None:
    """An absent or undersized MTU never permits a write, even with an override."""

    async def _run() -> None:
        listener = _build_bare_listener(base64.b64decode(_SYNTHETIC_KEY_B64))
        small_mtu = 12
        missing = SimpleNamespace(is_connected=True)
        undersized = SimpleNamespace(is_connected=True, mtu_size=small_mtu)
        for device_id, client, expected in (
            ("dev", missing, 0),
            ("dev2", undersized, small_mtu),
        ):
            session = _attach_session(listener, device_id, client)
            assert session.write_mtu == expected
            assert listener.mtu_for_device(device_id) == expected
            ready = await listener.async_ensure_connected(device_id, timeout_sec=0)
            assert ready is False
            sent = await listener.async_send_command(
                device_id,
                msg_id=3011,
                ble_msg_type=106,
                body=b"{}",
                mtu_override=DEFAULT_BLE_MTU,
            )
            assert sent is False

    asyncio.run(_run())


def test_listener_successful_notify_decode_clears_stale_last_error() -> None:
    """Verifies that a successfully decoded BLE notify clears any previously stored GATT error and increments the decoded frame count.

    Asserts that after handling a valid encrypted notify for a device, the listener's per-device statistics have `frames_decoded` increased and `last_error` set to `None`.
    """  # ruff: ignore[line-too-long]  # isort: skip
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    import base64  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.client.ble import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        build_binary_frame,
        encrypt_binary_notify,
    )

    async def _run() -> None:
        """Decode a synthetic notify and clear the previous frame error."""
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        stats = listener.stats_for("dev")
        # Mirror the real decode-failure path, which stamps BOTH fields
        # (see _handle_notification); recovery only resets last_error
        # when it still points at the stale decode error.
        stats.last_decode_error = "notify: Bluetooth GATT Error error=133"
        stats.last_error = stats.last_decode_error

        blob = encrypt_binary_notify(build_binary_frame(cmd=120, body=b"{}"), key)
        await listener._handle_notification("dev", blob)  # ruff: ignore[private-member-access]  # isort: skip

        assert stats.frames_decoded == 1
        assert stats.last_error is None

    asyncio.run(_run())


def test_listener_chunked_write_uses_single_ack_for_whole_message() -> None:
    """Chunked writes register one pending ack covering all frames combined."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    import base64  # ruff: ignore[import-outside-top-level]  # isort: skip

    from custom_components.jackery_solarvault.client.ble import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        build_binary_frame,
        encrypt_binary_notify,
    )

    writes: list[bytes] = []

    class _FakeClient:
        is_connected = True
        mtu_size = DEFAULT_BLE_MTU

        async def write_gatt_char(  # ruff: ignore[unused-self]  # isort: skip
            self, _uuid: str, blob: bytes, *, response: bool
        ) -> None:
            writes.append(bytes(blob))

    async def _run() -> None:
        """Chunked writes register ONE pending ack for the whole message."""
        key = base64.b64decode(_SYNTHETIC_KEY_B64)
        listener = _build_bare_listener(key)
        session = _attach_session(listener, "dev", _FakeClient())
        assert session.write_mtu == DEFAULT_BLE_MTU

        async def _drive_ack_after_writes() -> None:
            # Wait until both chunked writes have hit the wire, then push
            # one echo frame — that single notify must complete the ack.
            for _ in range(100):
                if len(writes) >= 2:  # ruff: ignore[magic-value-comparison]  # isort: skip
                    break
                await asyncio.sleep(0.005)
            echo = encrypt_binary_notify(
                build_binary_frame(cmd=107, flags=3022, body=b'{"ok":1}'), key
            )
            session.notify_sequence += 1
            await listener._handle_notification(  # ruff: ignore[private-member-access]  # isort: skip
                "dev",
                echo,
                session=session,
                notify_sequence=session.notify_sequence,
            )

        sender = listener.async_send_command(
            "dev",
            msg_id=3022,
            ble_msg_type=107,
            body=b"P" * 250,  # 250 bytes → 2 frames at default MTU
            wait_for_ack=True,
            ack_timeout_sec=2.0,
        )
        sent, _ = await asyncio.gather(sender, _drive_ack_after_writes())
        assert sent is True
        assert len(writes) == 2  # ruff: ignore[magic-value-comparison]  # isort: skip
        stats = listener.stats_for("dev")
        assert stats.acks_received == 1
        assert stats.acks_timed_out == 0
        # No leftover pending ack — one notify cleared the registry.
        assert listener._pending_acks == {}  # ruff: ignore[private-member-access]  # isort: skip

    asyncio.run(_run())
