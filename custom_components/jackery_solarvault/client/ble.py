"""Jackery SolarVault BLE wire-format helpers.

Pure-Python frame builder, parser and crypto for the Jackery app's BLE
protocol, reverse-engineered from the official Android app smali:

- ``com.hbxn.control.device.cmd.home.HomeControlFormat`` — frame builder
- ``com.hbxn.control.device.cmd.home.HomeCmdAction`` — actionId/cmd table
- ``bb.a``, ``bb.c`` — AES-256-CBC-PKCS7 wrapper used on each frame
- ``sb.b`` — CRC-16 checksum helper
- ``sb.d`` — 16-bit big-endian hex encode/decode helpers

No I/O, no Home Assistant or bleak imports. Everything in this module is
fully unit-testable and can be exercised against a captured frame from
nRF Connect / Wireshark before being wired into the live integration.

The matching GATT plumbing (BLE scan, GATT connect, MTU negotiation,
chunked write to char ``0xEE01``, subscribe to notify on char ``0xEE02``)
belongs in a separate module that depends on Home Assistant's
``bluetooth`` integration plus ``bleak-retry-connector``; that module
imports the helpers here.

Wire format (from ``HomeControlFormat.smali`` line 420-587):

    plaintext_hex_frame =
        "DFED"           # 2-byte magic
        "0001"           # 2-byte protocol version
        <FRAME_IDX>      # 16-bit big-endian, hex-encoded (4 chars)
        <CHUNK_CNT>      # 16-bit big-endian, hex-encoded (4 chars)
        <ACTION_ID>      # 16-bit big-endian, hex-encoded (4 chars)
        <BLE_CMD>        # 16-bit big-endian, hex-encoded (4 chars)
        "0001"           # 2-byte payload-type marker (JSON chunk)
        <CHUNK_LEN>      # 16-bit big-endian, hex-encoded (4 chars) — byte count of
        <CHUNK_HEX>/2
        <CHUNK_HEX>      # hex-encoded payload bytes

    crc_suffix = sb_b_crc16(plaintext_hex_frame)     # 4-char hex (16-bit)
    random_suffix = sb_d_d(random_int)               # 4-char hex (16-bit)
    plaintext_string = plaintext_hex_frame + random_suffix + crc_suffix
    ciphertext = AES_256_CBC_PKCS7(utf8(plaintext_string), key, random_iv)
    wire_payload = base64(random_iv + ciphertext)    # actually written to GATT

The plaintext payload (chunk) is itself an arbitrary byte stream — for
``DevicePropertyChange``/``ControlCombine`` setters it is the JSON body
serialized as bytes, then hex-encoded. For chunked transmission a single
logical message is split into ``CHUNK_CNT`` frames, each carrying
``CHUNK_LEN`` bytes of the payload; the receiver reassembles by
``FRAME_IDX``.

PROTOCOL.md §14 documents the AES key source: per-device ``bluetoothKey``
from the HTTP ``/v1/device/system/list`` response. The base64-decoded
length picks the cipher mode — observed in the wild: a SolarVault 3 Pro
Max returned a 16-byte key (AES-128). The crypto helpers below accept
both 16-byte (AES-128) and 32-byte (AES-256) keys to stay compatible
with whatever the device hands out. See ``coordinator.device_bluetooth_key()``.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime  # ruff: ignore[typing-only-standard-library-import] - runtime observation annotations
import logging
import os
import secrets
from typing import Literal

from cryptography.hazmat.decrepit.ciphers.algorithms import ARC4
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Wire-format constants
# ---------------------------------------------------------------------------

#: Magic prefix that every plaintext frame starts with.
BLE_FRAME_MAGIC: str = "DFED"

#: Protocol version following the magic. Constant in the app's
#: ``BLE_SEND_DATA_FORMAT_HEX = "DFED0001%s%s%s%s0001%s%s"``.
BLE_FRAME_VERSION: str = "0001"

#: Payload-type marker between the header block and the chunk length.
BLE_FRAME_PAYLOAD_MARKER: str = "0001"

#: Length in hex characters of every fixed-width 16-bit field.
_HEX16_WIDTH: int = 4

#: Largest unsigned value carried by the protocol's fixed-width fields.
_UINT16_MAX: int = 0xFFFF
_UINT8_MAX: int = 0xFF
_PORTABLE_MIN_NOTIFY_BYTES: int = 9
_PORTABLE_PAGED_HEADER_BYTES: int = 10

#: Key lengths (in bytes) accepted by the BLE crypto helpers.
#:
#: PROTOCOL.md §14 originally documented a fixed 32-byte AES-256 key, but a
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

# Backwards-compatible alias kept until call sites migrate; new code should
# branch on the actual key length the device returns.
BLE_AES_KEY_LEN: int = BLE_AES_KEY_LEN_AES128

#: AES-CBC IV length in bytes.
BLE_AES_IV_LEN: int = 16

PortableBleProfile = Literal["rc4", "aes_fixed", "aes_random"]
_PORTABLE_RC4_MODELS = frozenset({
    1,
    2,
    4,
    5,
    6,
    7,
    8,
    9,
    10,
    12,
    13,
    14,
    15,
    16,
    17,
    18,
    19,
    22,
    25,
    35,
})
_PORTABLE_FIXED_IV_MODELS = frozenset({20, 21, 23, 24, 38})
_PORTABLE_RANDOM_IV_MODELS = frozenset({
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


def portable_ble_profile(model_code: object) -> PortableBleProfile | None:
    """Select the App 2.4.2 Portable codec for a documented model code."""
    if isinstance(model_code, bool) or not isinstance(model_code, (int, str)):
        return None
    try:
        code = int(model_code)
    except ValueError:
        return None
    if code in _PORTABLE_RC4_MODELS:
        return "rc4"
    if code in _PORTABLE_FIXED_IV_MODELS:
        return "aes_fixed"
    if code in _PORTABLE_RANDOM_IV_MODELS:
        return "aes_random"
    return None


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
# Low-level hex helpers (mirror ``sb.d.d`` in the app)
# ---------------------------------------------------------------------------


def hex16(value: int) -> str:
    """Encode a 16-bit unsigned int as a 4-character upper-case hex string.

    Mirrors ``sb/d.d(I) -> String`` in the app smali. Raises ``ValueError``
    if the value does not fit into 16 bits — the caller is responsible for
    range-checking inputs (e.g. ``CHUNK_LEN <= (MTU - 60)``).
    """
    if not 0 <= value <= _UINT16_MAX:
        msg = f"hex16: {value} does not fit into 16 bits"
        raise ValueError(msg)
    return f"{value:04X}"


def parse_hex16(text: str) -> int:
    """Convert a 4-character hexadecimal string to its integer value.

    Parameters:
        text (str): Hex string exactly 4 characters long (case-insensitive).

    Returns:
        int: Integer value represented by `text`.

    Raises:
        ValueError: If `text` is not exactly 4 characters long or contains invalid
        hexadecimal digits.
    """
    if len(text) != _HEX16_WIDTH:
        msg = f"parse_hex16: expected {_HEX16_WIDTH} hex chars, got {len(text)}"
        raise ValueError(msg)
    try:
        return int(text, 16)
    except ValueError as err:
        msg = "parse_hex16: expected hex chars"
        raise ValueError(msg) from err


def hex_encode(data: bytes) -> str:
    """Produce an uppercase hexadecimal string.

    The representation has no separators or ``0x`` prefix.

    Returns:
        str: Uppercase hexadecimal representation of `data`.
    """
    return data.hex().upper()


def hex_decode(text: str) -> bytes:
    """Decode an upper- or lower-case hex string back to bytes."""
    return bytes.fromhex(text)


# ---------------------------------------------------------------------------
# CRC-16 (mirrors ``sb.b.b`` in the app)
# ---------------------------------------------------------------------------

# The smali implementation in ``sb/b.b([B) String`` is a textbook Modbus
# CRC-16 (polynomial 0xA001, reflected): for each input byte XOR into the
# low byte of the accumulator, then shift right 8 times, XORing with
# 0xA001 whenever a 1 is shifted out. Result is a 16-bit value returned
# as a 4-character hex string (smali uses ``Integer.toHexString`` and
# left-pads with zeros — line 219, 245).


def crc16_modbus(data: bytes) -> int:
    """Modbus CRC-16 (poly 0xA001, init 0xFFFF, reflected) of *data*."""
    crc = _UINT16_MAX
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & _UINT16_MAX


def crc16_hex(data: bytes) -> str:
    """Return the Modbus CRC-16 of *data* as a 4-character upper-case hex string."""
    return hex16(crc16_modbus(data))


# ---------------------------------------------------------------------------
# AES-256-CBC-PKCS7 helpers (mirror ``bb.a`` for SolarVault)
# ---------------------------------------------------------------------------


def _validate_key_len(key: bytes, *, fn: str) -> None:
    """Reject keys whose length does not match AES-128 or AES-256."""
    if len(key) not in BLE_AES_KEY_LENGTHS:
        msg = (
            f"{fn}: key must be one of {BLE_AES_KEY_LENGTHS} bytes "
            f"(got {len(key)} bytes)"
        )
        raise ValueError(msg)


def aes_encrypt(plaintext: bytes, key: bytes, iv: bytes) -> bytes:
    """AES-CBC-PKCS7 encrypt *plaintext* using *key* and *iv*.

    The key length picks the cipher: 16 bytes → AES-128, 32 bytes →
    AES-256. The Jackery app's smali ``bb/a`` uses the same dynamic
    selection via ``Cipher.getInstance("AES/CBC/PKCS7Padding")``.

    Caller controls the IV so unit tests can pin a known value. In live
    use the IV is generated per-frame via :func:`random_iv`.
    """
    _validate_key_len(key, fn="aes_encrypt")
    if len(iv) != BLE_AES_IV_LEN:
        msg = f"aes_encrypt: iv must be {BLE_AES_IV_LEN} bytes"
        raise ValueError(msg)
    padder = PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    encryptor = cipher.encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def aes_decrypt(ciphertext: bytes, key: bytes, iv: bytes) -> bytes:
    """AES-CBC-PKCS7 decrypt *ciphertext* using *key* and *iv*.

    Accepts both 16-byte (AES-128) and 32-byte (AES-256) keys; see
    :func:`aes_encrypt` for the rationale.
    """
    _validate_key_len(key, fn="aes_decrypt")
    if len(iv) != BLE_AES_IV_LEN:
        msg = f"aes_decrypt: iv must be {BLE_AES_IV_LEN} bytes"
        raise ValueError(msg)
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    unpadder = PKCS7(algorithms.AES.block_size).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def random_iv() -> bytes:
    """Generate a fresh 16-byte CBC IV using a cryptographic RNG."""
    return secrets.token_bytes(BLE_AES_IV_LEN)


# ---------------------------------------------------------------------------
# Observed binary frame layout (device → app notify on char 0xEE02)
# ---------------------------------------------------------------------------

# Live capture 2026-05-16 against a SolarVault 3 Pro Max (via an ESPHome BLE
# proxy) gave the *real* wire format. The smali-reconstructed layout in
# ``build_plaintext_frame`` / ``parse_plaintext_frame`` above stores all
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
# App 2.4.0 ``HomeControlFormat`` emits 0x0001 on writes. Live device
# notifications use 0x0064, so the directions must not share one constant.
_BINARY_FRAME_OUTBOUND_VERSION_BE: bytes = b"\x00\x01"
_BINARY_FRAME_INBOUND_VERSION_BE: bytes = b"\x00\x64"
_BINARY_FRAME_PAYLOAD_MARKER_BE: bytes = b"\x00\x01"


@dataclass(frozen=True, slots=True)
class BleBinaryFrame:
    """Decoded view of a notify frame in the live BLE wire format.

    Only ``frame_index``, ``chunk_count``, ``cmd`` and ``body`` are reliably
    populated. ``flags`` is captured raw for future analysis; ``trailer``
    is the 4 bytes after the body — purpose currently unknown.

    The trailer is opaque: it did not match any of the standard CRC-16/32
    variants (Modbus, zlib, MPEG-2, JAMCRC, BZIP2, ISCSI, Kermit, X.25,
    ARC, Autosar, Posix, IEC, etc.) over any tested input range (body,
    header+body, IV+body, IV+header+body), nor MD5/SHA-1/SHA-256/AES-CMAC
    truncations with the ``bluetoothKey`` as the MAC key. The decoder checks
    padding and frame structure; AES-CBC does not authenticate the payload.
    The inbound trailer remains unverified. The write path (Phase 3b) will need
    either a Frida-derived algorithm or a black-box probe of what the
    device firmware actually validates.
    """

    frame_index: int
    chunk_count: int
    flags: int
    cmd: int
    body: bytes
    trailer: bytes
    checksum_valid: bool | None = field(default=None, compare=False)


@dataclass(slots=True)
class BleFrameObservation:
    """One frame observed on the notify characteristic.

    Carries both the parsed view and the original raw bytes so the
    diagnostics surface can show what we received even if decoding failed.
    ``parsed`` is set when AES decrypt + header parse succeeded; otherwise
    ``decode_error`` carries the reason and ``parsed`` is None.
    """

    received_at: datetime
    raw_bytes: bytes
    base64_encoded: str
    parsed: BleBinaryFrame | None
    decode_error: str | None = None
    session_generation: int | None = None
    notify_sequence: int | None = None
    delivery_id: str | None = None
    is_fragment: bool = False
    rejected_frame: BleBinaryFrame | None = None
    protocol_status: int | None = None
    key_fingerprint: bytes | None = field(default=None, repr=False, compare=False)
    first_notify_sequence: int | None = None
    device_identity: tuple[int, str] | None = field(default=None, repr=False)
    session_key_fingerprint: bytes | None = field(default=None, repr=False)
    received_at_monotonic: float | None = None
    safety_received_at: datetime | None = None


# ---------------------------------------------------------------------------
# Outbound frame builder (Phase 3b, write to char 0xEE01)
# ---------------------------------------------------------------------------

# Mirror image of :func:`decrypt_binary_notify`: serialise the same binary
# layout, PKCS7-pad and AES-CBC-encrypt, then prefix the IV so the device
# can recover the original plaintext with its own key.

# Open questions captured in :class:`BleBinaryFrame` apply: the trailer
# algorithm is unknown, so this builder accepts an explicit ``trailer``
# parameter that defaults to four NUL bytes. The right path forward is
# to push a no-op command (e.g. ``QueryDeviceProperty``) at the device and
# watch the notify stream: if the device responds without the listener
# logging a malformed frame, the trailer is not strictly validated and
# zero is acceptable. Otherwise the trailer will need to be reversed
# from the captured request frames.


# The independent wire fields remain public keyword arguments for compatibility.
def build_binary_frame(  # ruff: ignore[too-many-parameters]
    *,
    cmd: int,
    body: bytes,
    flags: int = 0,
    frame_index: int = 1,
    chunk_count: int = 1,
    trailer: bytes | None = None,
    security: int | None = None,
) -> bytes:
    """Serialise one App-compatible outbound Home BLE frame (without AES).

    App 2.4.0 appends a random 16-bit security value followed by the
    Modbus CRC-16 of ``header + body + security`` in little-endian byte
    order. ``security`` exists for deterministic tests; live calls use a
    cryptographically secure value in the app's range 1..65535.

    ``trailer`` remains an explicit compatibility hook for captured or
    intentionally malformed inbound-frame fixtures. Production callers
    must leave it unset so the valid App trailer is generated.
    """
    if not 0 <= cmd <= _UINT16_MAX:
        msg = f"cmd {cmd} does not fit into 16 bits"
        raise ValueError(msg)
    if not 0 <= flags <= _UINT16_MAX:
        msg = f"flags {flags} does not fit into 16 bits"
        raise ValueError(msg)
    if not 1 <= frame_index <= _UINT16_MAX:
        msg = f"frame_index {frame_index} out of range"
        raise ValueError(msg)
    if not 1 <= chunk_count <= _UINT16_MAX:
        msg = f"chunk_count {chunk_count} out of range"
        raise ValueError(msg)
    if len(body) > _UINT16_MAX:
        msg = f"body too long: {len(body)} bytes"
        raise ValueError(msg)
    if trailer is not None and len(trailer) != _BINARY_FRAME_TRAILER_LEN:
        msg = f"trailer must be {_BINARY_FRAME_TRAILER_LEN} bytes, got {len(trailer)}"
        raise ValueError(msg)
    if security is not None and not 1 <= security <= _UINT16_MAX:
        msg = f"security {security} out of range"
        raise ValueError(msg)
    if trailer is not None and security is not None:
        msg = "trailer and security are mutually exclusive"
        raise ValueError(msg)
    header = (
        _BINARY_FRAME_MAGIC_BE
        + _BINARY_FRAME_OUTBOUND_VERSION_BE
        + frame_index.to_bytes(2, "big")
        + chunk_count.to_bytes(2, "big")
        + flags.to_bytes(2, "big")
        + cmd.to_bytes(2, "big")
        + _BINARY_FRAME_PAYLOAD_MARKER_BE
        + len(body).to_bytes(2, "big")
    )
    if len(header) != _BINARY_FRAME_HEADER_LEN:
        msg = f"Invalid BLE binary header length: {len(header)}"
        raise ValueError(msg)
    if trailer is not None:
        return header + body + trailer
    actual_security = (
        secrets.randbelow(_UINT16_MAX) + 1 if security is None else security
    )
    protected = header + body + actual_security.to_bytes(2, "big")
    crc = crc16_modbus(protected).to_bytes(2, "little")
    return protected + crc


def build_portable_legacy_frame(
    *,
    action_id: int,
    ble_cmd: int,
    body: bytes,
    frame_index: int,
    chunk_count: int,
) -> bytes:
    """Build an App V1 Portable request frame before encryption."""
    if not 0 <= action_id <= _UINT8_MAX or not 0 <= ble_cmd <= _UINT8_MAX:
        msg = "portable action and command must fit in one byte"
        raise ValueError(msg)
    if not 1 <= frame_index <= chunk_count <= _UINT16_MAX:
        msg = "invalid portable page index or count"
        raise ValueError(msg)
    if len(body) > (_UINT8_MAX if chunk_count == 1 else _UINT16_MAX):
        msg = "portable page body exceeds the protocol limit"
        raise ValueError(msg)
    if chunk_count == 1:
        return bytes.fromhex("dfec00") + bytes((action_id, ble_cmd, len(body))) + body
    return (
        bytes.fromhex("dfec80")
        + bytes((action_id, ble_cmd))
        + len(body).to_bytes(2, "big")
        + frame_index.to_bytes(2, "big")
        + chunk_count.to_bytes(2, "big")
        + body
    )


def encrypt_portable_legacy_frame(
    frame: bytes,
    key: bytes,
    *,
    cipher: str,
    security: int | None = None,
) -> bytes:
    """Protect one Portable V1 request using its model's App codec."""
    _validate_key_len(key, fn="encrypt_portable_legacy_frame")
    if not frame.startswith(bytes.fromhex("dfec")):
        msg = "invalid portable frame magic"
        raise ValueError(msg)
    if security is None:
        security = secrets.randbelow(_UINT8_MAX) + 1
    if not 1 <= security <= _UINT8_MAX:
        msg = "portable security value must be in 1..255"
        raise ValueError(msg)
    if cipher == "rc4":
        protected = bytes(value ^ security for value in frame) + bytes((security,))
    elif cipher == "aes_fixed":
        protected = frame + bytes((security,))
    else:
        msg = "unknown portable legacy cipher"
        raise ValueError(msg)
    plaintext = protected + crc16_modbus(protected).to_bytes(2, "little")
    if cipher == "aes_fixed":
        return aes_encrypt(plaintext, key, key)
    encryptor = Cipher(ARC4(key), mode=None).encryptor()
    return encryptor.update(plaintext) + encryptor.finalize()


def decode_portable_legacy_notify(
    raw: bytes,
    key: bytes,
    *,
    cipher: str,
) -> tuple[int, BleBinaryFrame]:
    """Decode and validate one App V1 Portable notification page."""
    _validate_key_len(key, fn="decode_portable_legacy_notify")
    if cipher == "rc4":
        decryptor = Cipher(ARC4(key), mode=None).decryptor()
        plaintext = decryptor.update(raw) + decryptor.finalize()
    elif cipher == "aes_fixed":
        plaintext = aes_decrypt(raw, key, key)
    else:
        msg = "unknown portable legacy cipher"
        raise ValueError(msg)
    if len(plaintext) < _PORTABLE_MIN_NOTIFY_BYTES:
        msg = "portable notification is too short"
        raise ValueError(msg)
    protected, checksum = plaintext[:-2], plaintext[-2:]
    if crc16_modbus(protected).to_bytes(2, "little") != checksum:
        msg = "portable notification CRC mismatch"
        raise ValueError(msg)
    security = protected[-1]
    frame = protected[:-1]
    if cipher == "rc4":
        frame = bytes(value ^ security for value in frame)
    if not frame.startswith(bytes.fromhex("dfec")):
        msg = "invalid portable notification magic"
        raise ValueError(msg)
    status = frame[2] & 0x7F
    action_id, cmd, body_length = frame[3:6]
    if frame[2] & 0x80:
        if len(frame) < _PORTABLE_PAGED_HEADER_BYTES:
            msg = "portable page header is truncated"
            raise ValueError(msg)
        index = int.from_bytes(frame[6:8], "big")
        count = int.from_bytes(frame[8:10], "big")
        body = frame[10:]
    else:
        index = count = 1
        body = frame[6:]
    if not 1 <= index <= count or len(body) != body_length:
        msg = "invalid portable notification page"
        raise ValueError(msg)
    if count == 1 and not body:
        body = b"{}"
    return status, BleBinaryFrame(
        index,
        count,
        action_id,
        cmd,
        body,
        protected[-1:] + checksum,
        checksum_valid=True,
    )


def encrypt_binary_notify(
    plaintext_frame: bytes,
    key: bytes,
    *,
    iv: bytes | None = None,
) -> bytes:
    """AES-CBC-PKCS7 encrypt *plaintext_frame* and return ``iv || ciphertext``.

    The output is exactly the byte string that :func:`decrypt_binary_notify`
    accepts on the read path. When *iv* is omitted, a cryptographically
    random one is generated; pass an explicit value for tests or to mimic
    the device's observed ASCII-counter IVs.
    """
    actual_iv = random_iv() if iv is None else iv
    if len(actual_iv) != BLE_AES_IV_LEN:
        msg = f"iv must be {BLE_AES_IV_LEN} bytes"
        raise ValueError(msg)
    ciphertext = aes_encrypt(plaintext_frame, key, actual_iv)
    return actual_iv + ciphertext


def decode_binary_notify(raw: bytes, key: bytes) -> tuple[int, BleBinaryFrame]:
    r"""Decrypt a random-IV notify payload and return its status and frame.

    The notify characteristic delivers ``iv (16) || ciphertext`` per frame
    (verified against the 2026-05-16 live capture). The IV in those frames
    is an ASCII numeric counter padded with one ``\x00`` to align to 16
    bytes — the integration treats the IV as opaque bytes and feeds it
    straight to AES-CBC, so future firmware that changes the counter
    encoding still works.

    Raises ``ValueError`` for any structural mismatch (magic, length,
    truncated trailer) so the listener's defensive logging can record the
    full raw bytes for offline analysis.
    """
    if len(raw) < BLE_AES_IV_LEN + _BINARY_FRAME_HEADER_LEN + _BINARY_FRAME_TRAILER_LEN:
        msg = f"notify too short: {len(raw)} bytes"
        raise ValueError(msg)
    iv = raw[:BLE_AES_IV_LEN]
    ciphertext = raw[BLE_AES_IV_LEN:]
    if len(ciphertext) % 16 != 0:
        msg = f"ciphertext is not aligned to AES block size: {len(ciphertext)} bytes"
        raise ValueError(msg)
    plaintext = aes_decrypt(ciphertext, key, iv)
    if len(plaintext) < _BINARY_FRAME_HEADER_LEN + _BINARY_FRAME_TRAILER_LEN:
        msg = "notification plaintext is too short"
        raise ValueError(msg)
    status = plaintext[12]
    body_length = int.from_bytes(plaintext[14:16], "big")
    checksum_valid = (
        len(plaintext)
        == _BINARY_FRAME_HEADER_LEN + body_length + _BINARY_FRAME_TRAILER_LEN
        and crc16_modbus(plaintext[:-2]).to_bytes(2, "little") == plaintext[-2:]
    )
    if status:
        body_length = int.from_bytes(plaintext[14:16], "big")
        if len(plaintext) != (
            _BINARY_FRAME_HEADER_LEN + body_length + _BINARY_FRAME_TRAILER_LEN
        ):
            msg = "notification body length mismatch"
            raise ValueError(msg)
        if crc16_modbus(plaintext[:-2]).to_bytes(2, "little") != plaintext[-2:]:
            msg = "notification CRC mismatch"
            raise ValueError(msg)
    frame = _parse_binary_plaintext(plaintext[:12] + b"\x00" + plaintext[13:])
    return status, replace(frame, checksum_valid=checksum_valid)


def decrypt_binary_notify(raw: bytes, key: bytes) -> BleBinaryFrame:
    """Decrypt a successful random-IV notification."""
    status, frame = decode_binary_notify(raw, key)
    if status:
        msg = f"notification status {status}"
        raise ValueError(msg)
    return frame


def encrypt_box_frame(plaintext_frame: bytes, key: bytes) -> bytes:
    """Encrypt an App Box frame with its key as the fixed CBC IV."""
    return aes_encrypt(plaintext_frame, key, key)


_BOX_OTA_OVERHEAD: int = 50
_HOME_OTA_OVERHEAD: int = 60


def split_box_ota_pages(firmware: bytes, *, mtu: int) -> tuple[bytes, ...]:
    """Prepare Box OTA pages using the app's MTU-minus-50 payload budget."""
    return _split_ota_pages(firmware, mtu=mtu, overhead=_BOX_OTA_OVERHEAD, family="Box")


def split_home_ota_pages(firmware: bytes, *, mtu: int) -> tuple[bytes, ...]:
    """Prepare Home OTA pages using the app's MTU-minus-60 payload budget."""
    return _split_ota_pages(
        firmware, mtu=mtu, overhead=_HOME_OTA_OVERHEAD, family="Home"
    )


def _split_ota_pages(
    firmware: bytes, *, mtu: int, overhead: int, family: str
) -> tuple[bytes, ...]:
    if not isinstance(firmware, bytes) or not firmware:
        msg = f"{family} OTA firmware must be nonempty bytes"
        raise ValueError(msg)
    if (
        isinstance(mtu, bool)
        or not isinstance(mtu, int)
        or not overhead < mtu <= _UINT16_MAX + overhead
    ):
        msg = f"{family} OTA MTU must yield a valid page size"
        raise ValueError(msg)
    page_size = mtu - overhead
    if (len(firmware) + page_size - 1) // page_size > _UINT16_MAX:
        msg = f"{family} OTA page count exceeds the protocol limit"
        raise ValueError(msg)
    return tuple(
        firmware[offset : offset + page_size]
        for offset in range(0, len(firmware), page_size)
    )


def encrypt_home_ota_page(
    pages: tuple[bytes, ...],
    *,
    page_index: int,
    key: bytes,
    security: int | None = None,
    iv: bytes | None = None,
) -> bytes:
    """Frame and encrypt one device-requested Home OTA page."""
    if (
        isinstance(page_index, bool)
        or not isinstance(page_index, int)
        or not 1 <= page_index <= len(pages) <= _UINT16_MAX
        or not all(isinstance(page, bytes) and page for page in pages)
    ):
        msg = "invalid Home OTA page selection"
        raise ValueError(msg)
    frame = build_binary_frame(
        flags=3009,
        cmd=103,
        frame_index=page_index,
        chunk_count=len(pages),
        body=pages[page_index - 1],
        security=security,
    )
    return encrypt_binary_notify(frame, key, iv=iv)


def encrypt_portable_ota_page(  # ruff: ignore[too-many-parameters]
    pages: tuple[bytes, ...],
    *,
    page_index: int,
    key: bytes,
    profile: str,
    security: int | None = None,
    iv: bytes | None = None,
) -> bytes:
    """Frame and encrypt one Portable OTA page with its model's codec."""
    if (
        isinstance(page_index, bool)
        or not isinstance(page_index, int)
        or not 1 <= page_index <= len(pages) <= _UINT16_MAX
        or not all(isinstance(page, bytes) and page for page in pages)
    ):
        msg = "invalid Portable OTA page selection"
        raise ValueError(msg)
    if profile in {"rc4", "aes_fixed"}:
        frame = build_portable_legacy_frame(
            action_id=1,
            ble_cmd=103,
            frame_index=page_index,
            chunk_count=len(pages),
            body=pages[page_index - 1],
        )
        return encrypt_portable_legacy_frame(
            frame, key, cipher=profile, security=security
        )
    if profile == "aes_random":
        frame = build_binary_frame(
            flags=1,
            cmd=103,
            frame_index=page_index,
            chunk_count=len(pages),
            body=pages[page_index - 1],
            security=security,
        )
        return encrypt_binary_notify(frame, key, iv=iv)
    msg = "unknown Portable OTA profile"
    raise ValueError(msg)


def encrypt_box_ota_page(
    pages: tuple[bytes, ...],
    *,
    page_index: int,
    key: bytes,
    security: int | None = None,
) -> bytes:
    """Frame and encrypt one device-requested Box OTA page."""
    if (
        isinstance(page_index, bool)
        or not isinstance(page_index, int)
        or not 1 <= page_index <= len(pages) <= _UINT16_MAX
        or not all(isinstance(page, bytes) and page for page in pages)
    ):
        msg = "invalid Box OTA page selection"
        raise ValueError(msg)
    frame = build_binary_frame(
        flags=245,
        cmd=103,
        frame_index=page_index,
        chunk_count=len(pages),
        body=pages[page_index - 1],
        security=security,
    )
    return encrypt_box_frame(frame, key)


def decode_box_notify(raw: bytes, key: bytes) -> tuple[int, BleBinaryFrame]:
    """Decode a fixed-IV App Box notification and its response status."""
    plaintext = aes_decrypt(raw, key, key)
    if len(plaintext) < _BINARY_FRAME_HEADER_LEN + _BINARY_FRAME_TRAILER_LEN:
        msg = "box notification is too short"
        raise ValueError(msg)
    if crc16_modbus(plaintext[:-2]).to_bytes(2, "little") != plaintext[-2:]:
        msg = "box notification CRC mismatch"
        raise ValueError(msg)
    body_length = int.from_bytes(plaintext[14:16], "big")
    if (
        len(plaintext)
        != _BINARY_FRAME_HEADER_LEN + body_length + _BINARY_FRAME_TRAILER_LEN
    ):
        msg = "box notification body length mismatch"
        raise ValueError(msg)
    status = plaintext[12]
    frame = _parse_binary_plaintext(plaintext[:12] + b"\x00" + plaintext[13:])
    return status, replace(frame, checksum_valid=True)


def decrypt_box_notify(raw: bytes, key: bytes) -> BleBinaryFrame:
    """Decrypt a successful fixed-IV App Box notification."""
    status, frame = decode_box_notify(raw, key)
    if status:
        msg = f"box notification status {status}"
        raise ValueError(msg)
    return frame


def _parse_binary_plaintext(plaintext: bytes) -> BleBinaryFrame:
    """Parse the shared DFED header after the selected codec decrypts it."""
    if not plaintext.startswith(_BINARY_FRAME_MAGIC_BE):
        msg = f"plaintext does not start with DFED magic — got {plaintext[:4].hex()}"
        raise ValueError(msg)
    if plaintext[2:4] not in {
        _BINARY_FRAME_INBOUND_VERSION_BE,
        _BINARY_FRAME_OUTBOUND_VERSION_BE,
    }:
        # Live notifications carry 0x0064 while App writes carry 0x0001.
        # An unknown version means the firmware framing changed and the
        # offsets below can no longer be trusted, so refuse explicitly and
        # let the caller's defensive logging capture the raw bytes for
        # offline analysis instead of parsing positions blindly.
        msg = f"unexpected protocol version {plaintext[2:4].hex()!r}"
        raise ValueError(msg)
    if plaintext[12:14] != _BINARY_FRAME_PAYLOAD_MARKER_BE:
        msg = f"unexpected payload marker {plaintext[12:14].hex()!r}"
        raise ValueError(msg)
    frame_index = int.from_bytes(plaintext[4:6], "big")
    chunk_count = int.from_bytes(plaintext[6:8], "big")
    flags = int.from_bytes(plaintext[8:10], "big")
    cmd = int.from_bytes(plaintext[10:12], "big")
    body_length = int.from_bytes(plaintext[14:16], "big")
    if (
        len(plaintext)
        < _BINARY_FRAME_HEADER_LEN + body_length + _BINARY_FRAME_TRAILER_LEN
    ):
        msg = (
            f"frame truncated: body_length={body_length} but plaintext is "
            f"{len(plaintext)} bytes"
        )
        raise ValueError(msg)
    body = plaintext[_BINARY_FRAME_HEADER_LEN : _BINARY_FRAME_HEADER_LEN + body_length]
    trailer = plaintext[
        _BINARY_FRAME_HEADER_LEN + body_length : _BINARY_FRAME_HEADER_LEN
        + body_length
        + _BINARY_FRAME_TRAILER_LEN
    ]
    return BleBinaryFrame(
        frame_index=frame_index,
        chunk_count=chunk_count,
        flags=flags,
        cmd=cmd,
        body=body,
        trailer=trailer,
    )


# ---------------------------------------------------------------------------
# Frame dataclass + builder/parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BleFrame:
    """Parsed view of a single Jackery BLE frame.

    A logical message is split into ``chunk_count`` frames, each carrying
    a fragment of the payload. Receivers reassemble by ordering ``frame_index``
    from 1..chunk_count and concatenating ``chunk_payload`` in order.
    """

    frame_index: int
    chunk_count: int
    action_id: int
    ble_cmd: int
    chunk_payload: bytes


def build_plaintext_frame(frame: BleFrame) -> str:
    """Serialise *frame* to the plaintext hex-string layout (no AES, no CRC).

    Used as the input to :func:`encrypt_frame` and as the expected output
    of :func:`parse_plaintext_frame` after AES decrypt + CRC strip.
    """
    chunk_hex = hex_encode(frame.chunk_payload)
    if len(chunk_hex) % 2 != 0:
        msg = "chunk_payload must serialise to an even hex length"
        raise ValueError(msg)
    return (
        BLE_FRAME_MAGIC
        + BLE_FRAME_VERSION
        + hex16(frame.frame_index)
        + hex16(frame.chunk_count)
        + hex16(frame.action_id)
        + hex16(frame.ble_cmd)
        + BLE_FRAME_PAYLOAD_MARKER
        + hex16(len(frame.chunk_payload))
        + chunk_hex
    )


# Length of the fixed header before the variable-width ``CHUNK_HEX`` field:
# magic(4) + version(4) + frame_idx(4) + chunk_cnt(4) + action_id(4)
# + ble_cmd(4) + payload_marker(4) + chunk_len(4) = 32 hex chars.
_HEADER_HEX_LEN: int = 4 + 4 + 4 + 4 + 4 + 4 + 4 + 4


def parse_plaintext_frame(text: str) -> BleFrame:
    """Parse a plaintext hex frame string back into a :class:`BleFrame`.

    Raises ``ValueError`` when the magic, version or payload-marker do
    not match the expected literals.
    """
    if len(text) < _HEADER_HEX_LEN:
        msg = "frame too short"
        raise ValueError(msg)
    if not text.startswith(BLE_FRAME_MAGIC):
        msg = f"frame does not start with {BLE_FRAME_MAGIC!r}"
        raise ValueError(msg)
    cursor = len(BLE_FRAME_MAGIC)
    version = text[cursor : cursor + _HEX16_WIDTH]
    if version != BLE_FRAME_VERSION:
        msg = f"unexpected protocol version {version!r}"
        raise ValueError(msg)
    cursor += _HEX16_WIDTH
    frame_index = parse_hex16(text[cursor : cursor + _HEX16_WIDTH])
    cursor += _HEX16_WIDTH
    chunk_count = parse_hex16(text[cursor : cursor + _HEX16_WIDTH])
    cursor += _HEX16_WIDTH
    action_id = parse_hex16(text[cursor : cursor + _HEX16_WIDTH])
    cursor += _HEX16_WIDTH
    ble_cmd = parse_hex16(text[cursor : cursor + _HEX16_WIDTH])
    cursor += _HEX16_WIDTH
    marker = text[cursor : cursor + _HEX16_WIDTH]
    if marker != BLE_FRAME_PAYLOAD_MARKER:
        msg = f"unexpected payload marker {marker!r}"
        raise ValueError(msg)
    cursor += _HEX16_WIDTH
    chunk_len = parse_hex16(text[cursor : cursor + _HEX16_WIDTH])
    cursor += _HEX16_WIDTH
    expected_hex_len = chunk_len * 2
    chunk_hex = text[cursor : cursor + expected_hex_len]
    if len(chunk_hex) != expected_hex_len:
        msg = (
            f"chunk payload truncated: expected {expected_hex_len} hex chars, "
            f"have {len(chunk_hex)}"
        )
        raise ValueError(msg)
    return BleFrame(
        frame_index=frame_index,
        chunk_count=chunk_count,
        action_id=action_id,
        ble_cmd=ble_cmd,
        chunk_payload=hex_decode(chunk_hex),
    )


# ---------------------------------------------------------------------------
# Full encrypt/decrypt pipeline
# ---------------------------------------------------------------------------


def _append_random_and_crc(plaintext_frame: str, random16: int | None) -> str:
    """Append a random tag and Modbus-CRC-16 suffix matching ``bb.a.c``.

    The app inserts a 16-bit random tag right before the CRC suffix (line
    518 in ``bb/a.smali``). The receiver in ``bb.a.a`` validates the CRC
    over everything except the trailing 4 hex chars (line 280-313). When
    *random16* is None this helper picks a fresh value via ``secrets``.
    """
    if random16 is None:
        random16 = secrets.randbelow(0x10000)
    tag = hex16(random16)
    with_tag = plaintext_frame + tag
    crc = crc16_hex(with_tag.encode("utf-8"))
    return with_tag + crc


def encrypt_frame(
    frame: BleFrame,
    key: bytes,
    *,
    iv: bytes | None = None,
    random16: int | None = None,
) -> bytes:
    """Build and encrypt a single BLE frame ready to be GATT-written.

    Returns ``iv || ciphertext`` (16 bytes IV concatenated with the AES
    ciphertext). The wire format used by the app then base64-encodes this
    blob before writing to GATT (``bb/a.c`` line 530-577).
    """
    plaintext_frame = build_plaintext_frame(frame)
    payload = _append_random_and_crc(plaintext_frame, random16)
    actual_iv = random_iv() if iv is None else iv
    ciphertext = aes_encrypt(payload.encode("utf-8"), key, actual_iv)
    return actual_iv + ciphertext


def decrypt_frame(blob: bytes, key: bytes) -> BleFrame:
    """Reverse of :func:`encrypt_frame`.

    Accepts ``iv || ciphertext`` (the same shape the app's ``bb.a.a``
    routine expects after base64 decoding the GATT payload), validates
    the CRC suffix, strips magic and returns the parsed :class:`BleFrame`.
    """
    if len(blob) < BLE_AES_IV_LEN + algorithms.AES.block_size // 8:
        msg = "ciphertext blob too short"
        raise ValueError(msg)
    iv = blob[:BLE_AES_IV_LEN]
    ciphertext = blob[BLE_AES_IV_LEN:]
    plaintext = aes_decrypt(ciphertext, key, iv).decode("utf-8")
    if len(plaintext) < _HEX16_WIDTH * 2:
        msg = "plaintext too short to carry random tag + CRC"
        raise ValueError(msg)
    crc_received = plaintext[-_HEX16_WIDTH:]
    body = plaintext[:-_HEX16_WIDTH]
    crc_expected = crc16_hex(body.encode("utf-8"))
    if crc_received.upper() != crc_expected.upper():
        msg = f"CRC mismatch: payload says {crc_received!r}, computed {crc_expected!r}"
        raise ValueError(msg)
    # Strip the trailing 16-bit random tag the app appends before the CRC.
    frame_text = body[:-_HEX16_WIDTH]
    return parse_plaintext_frame(frame_text)


# ---------------------------------------------------------------------------
# Chunking helper (encode side, for Phase 3b setters)
# ---------------------------------------------------------------------------

# The app sizes each chunk at ``(MTU - 60) * 2`` *hex characters*, i.e. the
# raw payload-byte budget per frame is ``MTU - 60``. The default BLE 5.0
# MTU is 23 (= 3 bytes/chunk after the 60-byte overhead), but the app
# typically negotiates 247-byte MTU on Android → ~187 bytes/chunk. The
# device may negotiate something else; this helper takes the negotiated
# value as a parameter and refuses to chunk below the minimum.


_BLE_FRAME_OVERHEAD: int = 60

#: MTU the official Jackery Android app negotiates with the SolarVault.
#: Used as a fallback when the bleak transport doesn't expose
#: ``client.mtu_size`` (some backends only learn the value after the
#: first long write). Matches the value pinned by
#: :func:`chunk_size_for_mtu` to ``247 - 60 = 187`` payload bytes/frame.
DEFAULT_BLE_MTU: int = 247


def chunk_size_for_mtu(mtu: int) -> int:
    """Return the maximum payload-byte count per frame for a given MTU.

    Matches the app's calculation at ``HomeControlFormat.smali`` line 464:
    ``payload_bytes_per_frame = mtu - 60``. Refuses values that would
    produce a non-positive chunk size — the GATT MTU must be negotiated
    to at least 61 before frames can be sent at all.
    """
    if mtu <= _BLE_FRAME_OVERHEAD:
        msg = f"BLE MTU {mtu} is below the {_BLE_FRAME_OVERHEAD}-byte frame overhead"
        raise ValueError(msg)
    return mtu - _BLE_FRAME_OVERHEAD


def split_body_for_mtu(body: bytes, mtu: int) -> list[bytes]:
    """Split a JSON body across the binary-frame stream the device expects.

    Each returned chunk fits into one :func:`build_binary_frame` payload
    on a link that negotiated the given MTU. The caller wraps each chunk
    in a binary frame with matching ``frame_index`` (1-based) and
    ``chunk_count`` (= ``len(result)``), encrypts it independently and
    issues one GATT write per chunk.

    Returns ``[b""]`` for an empty body so the writer still emits one
    envelope (parity with :func:`split_payload_into_frames`).
    """
    size = chunk_size_for_mtu(mtu)
    if not body:
        return [b""]
    return [body[offset : offset + size] for offset in range(0, len(body), size)]


def split_payload_into_frames(
    payload: bytes,
    *,
    action_id: int,
    ble_cmd: int,
    mtu: int,
) -> list[BleFrame]:
    """Split a logical payload into the BLE-Frame stream the device expects."""
    chunk_size = chunk_size_for_mtu(mtu)
    if not payload:
        # Send a single empty-body frame so queries (cmd=0 weather alerts
        # etc.) still get a chunk_count=1 envelope on the wire.
        return [
            BleFrame(
                frame_index=1,
                chunk_count=1,
                action_id=action_id,
                ble_cmd=ble_cmd,
                chunk_payload=b"",
            )
        ]
    chunks = [
        payload[offset : offset + chunk_size]
        for offset in range(0, len(payload), chunk_size)
    ]
    count = len(chunks)
    return [
        BleFrame(
            frame_index=idx + 1,
            chunk_count=count,
            action_id=action_id,
            ble_cmd=ble_cmd,
            chunk_payload=chunk,
        )
        for idx, chunk in enumerate(chunks)
    ]


__all__ = [
    "BLE_AES_IV_LEN",
    "BLE_AES_KEY_LEN",
    "BLE_AES_KEY_LENGTHS",
    "BLE_AES_KEY_LEN_AES128",
    "BLE_AES_KEY_LEN_AES256",
    "BLE_FRAME_MAGIC",
    "BLE_FRAME_PAYLOAD_MARKER",
    "BLE_FRAME_VERSION",
    "BLE_MANUFACTURER_ID",
    "BLE_NOTIFY_CHAR_UUID",
    "BLE_SERVICE_UUID",
    "BLE_WRITE_CHAR_UUID",
    "DEFAULT_BLE_MTU",
    "BleBinaryFrame",
    "BleFrame",
    "BleFrameObservation",
    "PortableBleProfile",
    "aes_decrypt",
    "aes_encrypt",
    "build_binary_frame",
    "build_plaintext_frame",
    "build_portable_legacy_frame",
    "chunk_size_for_mtu",
    "crc16_hex",
    "crc16_modbus",
    "decode_binary_notify",
    "decode_box_notify",
    "decode_portable_legacy_notify",
    "decrypt_binary_notify",
    "decrypt_box_notify",
    "decrypt_frame",
    "encrypt_binary_notify",
    "encrypt_box_frame",
    "encrypt_box_ota_page",
    "encrypt_frame",
    "encrypt_portable_legacy_frame",
    "hex16",
    "hex_decode",
    "hex_encode",
    "parse_hex16",
    "parse_plaintext_frame",
    "portable_ble_profile",
    "random_iv",
    "split_body_for_mtu",
    "split_box_ota_pages",
    "split_payload_into_frames",
]

# Re-exported for callers that need to seed deterministic tests; not part of
# the public API. ``os.urandom`` is the underlying entropy source used by
# ``secrets.token_bytes``.
del os  # pragma: no cover — keep the import out of __all__ to avoid leakage.
