"""Behavioral edge coverage for the direct Local-MQTT adapter."""

import asyncio
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault.client import local_mqtt
from custom_components.jackery_solarvault.client.local_mqtt import (
    JackeryLocalMqttClient,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@pytest.mark.asyncio()
async def test_handler_accepts_text_and_bytearray_payloads(
    hass: HomeAssistant,
) -> None:
    """Direct calls normalize supported payload variants before the sink."""
    received: list[tuple[dict[str, Any] | None, bytes]] = []

    async def _sink(
        _topic: str,
        data: dict[str, Any] | None,
        raw: bytes,
    ) -> bool:
        await asyncio.sleep(0)
        received.append((data, raw))
        return True

    client = JackeryLocalMqttClient(hass, sink=_sink, topic_filter="jackery/#")
    await client._handle_message("jackery/device", '{"soc":80}')  # ruff: ignore[private-member-access]
    await client._handle_message("jackery/device", bytearray(b"not-json"))  # ruff: ignore[private-member-access]

    assert received == [({"soc": 80}, b'{"soc":80}'), (None, b"not-json")]


@pytest.mark.asyncio()
async def test_stopping_handler_is_a_noop(
    hass: HomeAssistant,
) -> None:
    """The unload barrier prevents direct ingress from mutating diagnostics."""
    sink = AsyncMock(return_value=True)
    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="jackery/#")
    client._stopping = True  # ruff: ignore[private-member-access]

    await client._handle_message("jackery/device", b"{}")  # ruff: ignore[private-member-access]

    sink.assert_not_awaited()
    assert client.diagnostics_snapshot()["messages_received"] == 0


@pytest.mark.asyncio()
async def test_payload_without_sink_is_counted_as_dropped(
    hass: HomeAssistant,
) -> None:
    """Observation-only construction exposes an explicit dropped-frame count."""
    client = JackeryLocalMqttClient(hass, topic_filter="jackery/#")

    await client._handle_message("jackery/device", "[]")  # ruff: ignore[private-member-access]

    snapshot = client.diagnostics_snapshot(redact=False)
    assert snapshot["messages_received"] == 1
    assert snapshot["messages_dropped"] == 1
    assert snapshot["last_topic"] == "jackery/device"


@pytest.mark.asyncio()
@pytest.mark.parametrize("sink_result", [False, RuntimeError("decoder failed")])
async def test_rejected_or_failed_sink_is_diagnosed(
    hass: HomeAssistant,
    sink_result: bool | RuntimeError,
) -> None:
    """Coordinator rejection and sink failure remain distinguishable."""
    if isinstance(sink_result, RuntimeError):
        sink = AsyncMock(side_effect=sink_result)
    else:
        sink = AsyncMock(return_value=sink_result)
    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="jackery/#")

    await client._handle_message("jackery/device", b"{}")  # ruff: ignore[private-member-access]

    snapshot = client.diagnostics_snapshot()
    if isinstance(sink_result, RuntimeError):
        assert snapshot["messages_dropped"] == 1
        assert snapshot["sink_errors"] == 1
        assert "RuntimeError" in cast_str(snapshot["last_sink_error"])
    else:
        assert snapshot["messages_dropped"] == 0
        assert snapshot["messages_rejected_by_sink"] == 1


@pytest.mark.asyncio()
async def test_sink_cancellation_propagates(hass: HomeAssistant) -> None:
    """HA cancellation is never converted into a dropped payload."""
    sink = AsyncMock(side_effect=asyncio.CancelledError)
    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="jackery/#")

    with pytest.raises(asyncio.CancelledError):
        await client._handle_message("jackery/device", b"{}")  # ruff: ignore[private-member-access]

    assert client.diagnostics_snapshot()["messages_dropped"] == 0


@pytest.mark.asyncio()
async def test_topic_tracking_truncation_does_not_drop_payload(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A diagnostic topic-name cap never acts as a receive filter."""
    sink = AsyncMock(return_value=True)
    monkeypatch.setattr(local_mqtt, "LOCAL_MQTT_MAX_TOPIC_NAMES", 0)
    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="#")

    await client._handle_message("future/device", b"{}")  # ruff: ignore[private-member-access]

    snapshot = client.diagnostics_snapshot(redact=False)
    assert snapshot["topics_seen_truncated"] is True
    assert snapshot["messages_forwarded"] == 1


@pytest.mark.asyncio()
async def test_oversized_payload_is_dropped_before_decoding(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The transport rejects frames exceeding its configured size budget."""
    sink = AsyncMock(return_value=True)
    monkeypatch.setattr(local_mqtt, "LOCAL_MQTT_MAX_PAYLOAD_BYTES", 2)
    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="#")

    await client._handle_message("jackery/device", b"{} ")  # ruff: ignore[private-member-access]

    sink.assert_not_awaited()
    snapshot = client.diagnostics_snapshot(redact=False)
    assert snapshot["messages_received"] == 1
    assert snapshot["messages_dropped"] == 1
    assert snapshot["messages_oversized"] == 1
    assert snapshot["messages_forwarded"] == 0


def cast_str(value: object) -> str:
    """Return a diagnostic value as text for an explicit substring assertion."""
    return str(value)


async def test_unexpected_broker_setup_failure_releases_connection(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-MQTT setup failures leave the client disconnected and diagnosable."""
    client = JackeryLocalMqttClient(hass, host="localhost")
    monkeypatch.setattr(
        local_mqtt,
        "MqttClient",
        MagicMock(side_effect=RuntimeError("broker setup failed")),
    )

    assert not await client._async_run_session()  # ruff: ignore[private-member-access]
    assert not client.is_connected
    assert "broker setup failed" in client.diagnostics_snapshot()["last_error"]


async def test_snapshot_failure_is_visible_without_losing_connection(
    hass: HomeAssistant,
) -> None:
    """Snapshot failure must not disconnect an otherwise healthy broker."""
    requester = AsyncMock(side_effect=RuntimeError("snapshot failed"))
    client = JackeryLocalMqttClient(hass, host="localhost")
    client.set_snapshot_requester(requester, interval_sec=60)
    client._connected = True  # ruff: ignore[private-member-access]

    await client._async_request_snapshot()  # ruff: ignore[private-member-access]

    requester.assert_awaited_once_with()
    assert client.is_connected
    assert "snapshot failed" in client.diagnostics_snapshot()["last_error"]
