"""Regression tests for less common local MQTT adapter branches."""

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault.client.local_mqtt import (
    JackeryLocalMqttClient,
    LocalMqttConnectionSettings,
    _local_mqtt_client,  # ruff: ignore[import-private-name]
)
from custom_components.jackery_solarvault.const import (
    DOMAIN,
    LOCAL_MQTT_MAX_PAYLOAD_BYTES,
    REDACTED_VALUE,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def test_constructor_and_diagnostics_use_direct_broker_transport(
    hass: HomeAssistant,
) -> None:
    """The direct client matches and redacts its complete broker configuration."""
    client = JackeryLocalMqttClient(
        hass,
        host="192.0.2.10",
        port=1884,
        username="user",
        password="secret",
        topic_filter="jackery/device/#",
        qos=2,
    )

    assert client.is_connected is False
    assert client.is_started is False
    configuration = LocalMqttConnectionSettings(
        host="192.0.2.10",
        port=1884,
        username="user",
        password="secret",
        topic_filter="jackery/device/#",
        qos=2,
    )
    assert client.matches_configuration(configuration)
    assert not client.matches_configuration(replace(configuration, host="other"))
    redacted = client.diagnostics_snapshot(redact=True)
    plain = client.diagnostics_snapshot(redact=False)
    assert redacted["transport"] == "direct_mqtt"
    assert redacted["configured_target"]["host"] == REDACTED_VALUE
    assert plain["configured_target"] == {"host": "192.0.2.10", "port": 1884}
    assert redacted["topic_filter"] == REDACTED_VALUE
    assert plain["topic_filter"] == "jackery/device/#"
    assert plain["qos"] == 2  # ruff: ignore[magic-value-comparison]
    assert plain["broker_connected"] is plain["connected"]


def test_coordinator_reports_consistent_local_mqtt_connection(
    hass: HomeAssistant,
) -> None:
    """Coordinator diagnostics preserve connection and filtered-message counters."""
    client = JackeryLocalMqttClient(hass)
    client._connected = True  # ruff: ignore[private-member-access]
    client._messages_filtered = 7  # ruff: ignore[private-member-access]
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    coordinator._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    coordinator._local_mqtt_client = client  # ruff: ignore[private-member-access]
    coordinator._local_mqtt_device_traffic_observed = False  # ruff: ignore[private-member-access]

    observations = coordinator.local_mqtt_observations()

    assert observations["connected"] is True
    assert observations["broker_connected"] is True
    assert observations["messages_filtered"] == 7  # ruff: ignore[magic-value-comparison]


@pytest.mark.parametrize("qos", [-1, 3])
def test_constructor_rejects_invalid_qos(
    hass: HomeAssistant,
    qos: int,
) -> None:
    """Only MQTT QoS levels supported by HA are accepted."""
    with pytest.raises(ValueError, match="QoS"):
        JackeryLocalMqttClient(hass, qos=cast("Any", qos))


async def test_message_without_sink_is_counted_as_dropped(
    hass: HomeAssistant,
) -> None:
    """Missing shared ingest cannot be reported as a forwarded frame."""
    client = JackeryLocalMqttClient(hass, topic_filter="jackery/#")

    await client._handle_message("jackery/device", b"{}")  # ruff: ignore[private-member-access]

    diagnostics = client.diagnostics_snapshot(redact=False)
    assert diagnostics["messages_received"] == 1
    assert diagnostics["messages_dropped"] == 1
    assert diagnostics["messages_forwarded"] == 0


async def test_sink_rejection_and_failure_are_distinguished(
    hass: HomeAssistant,
) -> None:
    """Semantic rejection and sink exceptions keep separate diagnostics."""
    rejecting_sink = AsyncMock(return_value=False)
    rejected = JackeryLocalMqttClient(hass, sink=rejecting_sink, topic_filter="#")
    await rejected._handle_message("foreign/topic", b'{"id": 1}')  # ruff: ignore[private-member-access]
    rejected_diagnostics = rejected.diagnostics_snapshot(redact=False)
    assert rejected_diagnostics["messages_rejected_by_sink"] == 1
    assert rejected_diagnostics["messages_dropped"] == 0
    assert rejected_diagnostics["messages_forwarded"] == 0

    failing_sink = AsyncMock(side_effect=RuntimeError("bad frame"))
    failed = JackeryLocalMqttClient(hass, sink=failing_sink, topic_filter="#")
    await failed._handle_message("jackery/topic", b"opaque")  # ruff: ignore[private-member-access]
    failed_diagnostics = failed.diagnostics_snapshot(redact=False)
    assert failed_diagnostics["sink_errors"] == 1
    assert failed_diagnostics["last_sink_error"] == "RuntimeError: bad frame"
    assert failed_diagnostics["messages_dropped"] == 1


async def test_oversized_payload_dropped_and_retained_payload_reaches_sink(
    hass: HomeAssistant,
) -> None:
    """Reject oversized data while preserving ordinary retained telemetry."""
    sink = AsyncMock(return_value=True)
    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="#")

    await client._handle_message(  # ruff: ignore[private-member-access]
        "jackery/oversized",
        b"x" * (LOCAL_MQTT_MAX_PAYLOAD_BYTES + 1),
    )
    retained = MagicMock(retain=True, topic="jackery/retained", payload=b"{}")

    async def messages():  # ruff: ignore[missing-return-annotation-for-private-function]
        await asyncio.sleep(0)
        yield retained

    broker = MagicMock(messages=messages())
    broker.subscribe = AsyncMock()
    await client._async_consume_session(broker, ["#"])  # ruff: ignore[private-member-access]
    await client.async_wait_message_queue_idle()

    sink.assert_awaited_once_with("jackery/retained", {}, b"{}")
    diagnostics = client.diagnostics_snapshot(redact=False)
    assert diagnostics["payload_too_large_count"] == 1
    assert diagnostics["retained_messages_dropped"] == 0
    assert diagnostics["messages_dropped"] == 1
    assert diagnostics["messages_forwarded"] == 1


async def test_stop_cancels_direct_broker_reconnect_supervisor(
    hass: HomeAssistant,
) -> None:
    """Entry unload cancels the sole direct-broker reconnect supervisor."""
    client = JackeryLocalMqttClient(hass)
    runner_started = asyncio.Event()

    async def runner() -> None:
        runner_started.set()
        await asyncio.Event().wait()

    runner_task = asyncio.create_task(runner())
    client._runner_task = runner_task  # ruff: ignore[private-member-access]
    await runner_started.wait()

    await client.async_stop()

    assert runner_task.cancelled()
    assert client._runner_task is None  # ruff: ignore[private-member-access]
    assert client.is_connected is False


def test_local_mqtt_client_prefers_runtime_then_entry_bucket(
    hass: HomeAssistant,
) -> None:
    """Lookup follows the coordinator-owned runtime before the HA data fallback."""
    runtime_client = JackeryLocalMqttClient(hass, topic_filter="runtime/#")
    bucket_client = JackeryLocalMqttClient(hass, topic_filter="bucket/#")
    entry = MagicMock(entry_id="test-entry")
    entry.runtime_data = MagicMock(local_mqtt_client=runtime_client)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "local_mqtt_client": bucket_client,
    }

    assert _local_mqtt_client(hass, entry) is runtime_client

    entry.runtime_data.local_mqtt_client = None
    assert _local_mqtt_client(hass, entry) is bucket_client

    hass.data[DOMAIN][entry.entry_id]["local_mqtt_client"] = "not-a-client"
    assert _local_mqtt_client(hass, entry) is None


def test_utc_timestamp_is_timezone_aware(hass: HomeAssistant) -> None:
    """Diagnostics timestamps are ISO-8601 UTC values."""
    client = JackeryLocalMqttClient(hass)

    value = client._utc_now_iso()  # ruff: ignore[private-member-access]

    assert "T" in value
    assert value.endswith("+00:00")


async def test_queue_rejects_oversized_frames_before_buffering(
    hass: HomeAssistant,
) -> None:
    """Oversized broker frames never occupy the ingress queue or reach the sink."""
    sink = AsyncMock()
    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="#")
    client._enqueue_message("jackery/large", b"x" * (LOCAL_MQTT_MAX_PAYLOAD_BYTES + 1))  # ruff: ignore[private-member-access]
    await client.async_wait_message_queue_idle()
    sink.assert_not_awaited()
    diagnostics = client.diagnostics_snapshot(redact=False)
    assert diagnostics["message_queue_depth"] == 0
    assert diagnostics["payload_too_large_count"] == 1
    assert diagnostics["messages_dropped"] == 1


async def test_slow_sink_has_bounded_fifo_and_reports_overflow(
    hass: HomeAssistant,
) -> None:
    """Overload is counted while accepted frames retain their order."""
    gate = asyncio.Event()
    started = asyncio.Event()
    received: list[str] = []

    async def sink(topic: str, data: dict[str, Any] | None, raw: bytes) -> bool:
        started.set()
        await gate.wait()
        received.append(topic)
        return True

    client = JackeryLocalMqttClient(hass, sink=sink, topic_filter="#")
    try:
        client._enqueue_message("first", b"{}")  # ruff: ignore[private-member-access]
        await started.wait()
        limit = client.diagnostics_snapshot(redact=False)["message_queue_limit"]
        for index in range(limit + 1):
            client._enqueue_message(str(index), b"{}")  # ruff: ignore[private-member-access]
        diagnostics = client.diagnostics_snapshot(redact=False)
        assert diagnostics["message_queue_depth"] == limit
        assert diagnostics["message_queue_full_count"] == 1
        assert diagnostics["messages_dropped"] == 1
    finally:
        gate.set()
        await client.async_wait_message_queue_idle()
    assert received == ["first", *(str(index) for index in range(limit))]
