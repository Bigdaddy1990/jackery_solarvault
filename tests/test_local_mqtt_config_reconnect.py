"""Behavioral regressions for local-MQTT device configuration retries."""

import asyncio
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault.client import command_dispatcher
from custom_components.jackery_solarvault.client.local_mqtt import (
    JackeryLocalMqttClient,
)
from custom_components.jackery_solarvault.const import (
    ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
    CONF_THIRD_PARTY_MQTT_ENABLE,
    CONF_THIRD_PARTY_MQTT_IP,
    CONF_THIRD_PARTY_MQTT_PASSWORD,
    CONF_THIRD_PARTY_MQTT_PORT,
    CONF_THIRD_PARTY_MQTT_TOKEN,
    CONF_THIRD_PARTY_MQTT_USERNAME,
    FIELD_DEVICE_SN,
    FIELD_MODEL_CODE,
    FIELD_THIRD_PARTY_MQTT_ENABLE,
    FIELD_THIRD_PARTY_MQTT_IP,
    FIELD_THIRD_PARTY_MQTT_PASSWORD,
    FIELD_THIRD_PARTY_MQTT_PORT,
    FIELD_THIRD_PARTY_MQTT_TOKEN,
    FIELD_THIRD_PARTY_MQTT_USERNAME,
    PAYLOAD_DEVICE,
    PAYLOAD_DEVICE_META,
    PAYLOAD_THIRD_PARTY_MQTT_CONFIG,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

_EXPECTED_CONFIG_PUSH_COUNT = 2
_BOUNDED_CONFIG_APPLY_COUNT = 4
_LOCAL_MQTT_PORT = 1883


class _TaskHass:
    """Minimal HA task factory used by the coordinator background scheduler."""

    def async_create_background_task(  # ruff: ignore[unused-self]
        self,
        coro: Coroutine[object, None, object],
        *,
        name: str,
        eager_start: bool,
    ) -> asyncio.Task[object]:
        """Create a named event-loop task without requiring a full HA fixture."""
        del eager_start
        return asyncio.create_task(coro, name=name)


def _reconnect_coordinator() -> JackerySolarVaultCoordinator:
    """Create an opted-in MQTT session with a real task queue and no devices."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj._shutdown_started = False  # ruff: ignore[private-member-access]
    obj._background_tasks = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_retry_pending = False  # ruff: ignore[private-member-access]
    obj.hass = _TaskHass()
    obj.entry = SimpleNamespace(data={}, options={CONF_THIRD_PARTY_MQTT_ENABLE: True})
    obj._mqtt = SimpleNamespace(session_generation=1)  # ruff: ignore[private-member-access]
    obj._mqtt_session_generation = 1  # ruff: ignore[private-member-access]
    obj._mqtt_session_actions_seen = set()  # ruff: ignore[private-member-access]
    obj._mqtt_birth_snapshot_pending = False  # ruff: ignore[private-member-access]
    obj._cloud_mqtt_command_failures = {}  # ruff: ignore[private-member-access]
    obj._cloud_mqtt_command_attempts = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj.data = {}
    obj._mqtt_mgr = MagicMock()  # ruff: ignore[private-member-access]
    obj.api = SimpleNamespace(mqtt_fingerprint=("client", "host", "session"))
    obj._async_query_system_info_for_missing = AsyncMock(  # ruff: ignore[private-member-access]
        return_value=None,
    )
    obj._async_query_weather_plan_for_missing = AsyncMock(  # ruff: ignore[private-member-access]
        return_value=None,
    )
    obj._async_query_subdevices_for_missing = AsyncMock(  # ruff: ignore[private-member-access]
        return_value=None,
    )
    return coordinator


@pytest.mark.asyncio()
async def test_reconnect_during_config_push_replays_without_overlap() -> None:
    """A second cloud connect coalesces one post-flight 3046/BLE-113 retry."""
    coordinator = _reconnect_coordinator()
    obj = cast("Any", coordinator)
    mqtt_mgr = obj._mqtt_mgr  # ruff: ignore[private-member-access]
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    call_count = 0
    active = 0
    max_active = 0

    async def _apply() -> bool:
        nonlocal active, call_count, max_active
        call_count += 1
        active += 1
        max_active = max(max_active, active)
        try:
            if call_count == 1:
                first_started.set()
                await release_first.wait()
            return True
        finally:
            active -= 1

    obj.async_apply_local_mqtt_config_to_devices = _apply

    await coordinator._async_mqtt_connected()  # ruff: ignore[private-member-access]
    first_task = obj._background_tasks.get("local_mqtt_device_config")  # ruff: ignore[private-member-access]
    assert first_task is not None
    try:
        async with asyncio.timeout(5):
            await first_started.wait()
            await coordinator._async_mqtt_connected()  # ruff: ignore[private-member-access]
            assert call_count == 1
            assert obj._background_tasks["local_mqtt_device_config"] is first_task  # ruff: ignore[private-member-access]
    finally:
        release_first.set()
        async with asyncio.timeout(5):
            await first_task

    assert call_count == _EXPECTED_CONFIG_PUSH_COUNT
    assert max_active == 1
    mqtt_mgr.record_connect_success.assert_called()


@pytest.mark.asyncio()
async def test_reconnect_respects_explicit_local_mqtt_opt_out() -> None:
    """A cloud connect must not enable an opted-out local bridge."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        data={CONF_THIRD_PARTY_MQTT_ENABLE: True},
        options={CONF_THIRD_PARTY_MQTT_ENABLE: False},
    )
    obj._shutdown_started = False  # ruff: ignore[private-member-access]
    obj._background_tasks = {}  # ruff: ignore[private-member-access]
    obj._mqtt = SimpleNamespace(session_generation=1)  # ruff: ignore[private-member-access]
    obj._mqtt_mgr = MagicMock()  # ruff: ignore[private-member-access]
    obj.api = SimpleNamespace(mqtt_fingerprint=("client", "host", "session"))
    obj.data = {}
    obj.async_apply_local_mqtt_config_to_devices = AsyncMock()
    obj.async_query_third_party_mqtt_config = AsyncMock()

    await coordinator._async_mqtt_connected()  # ruff: ignore[private-member-access]
    await coordinator._async_query_third_party_mqtt_configs({"device-1": {}})  # ruff: ignore[private-member-access]

    assert not obj._background_tasks  # ruff: ignore[private-member-access]
    obj.async_apply_local_mqtt_config_to_devices.assert_not_called()
    obj.async_query_third_party_mqtt_config.assert_not_called()


@pytest.mark.asyncio()
async def test_deferred_bridge_read_uses_cloud_once_without_parallel_worker() -> None:
    """Only supported, identified devices may receive a cloud-only 3047."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(data={}, options={CONF_THIRD_PARTY_MQTT_ENABLE: True})
    obj._shutdown_started = False  # ruff: ignore[private-member-access]
    active: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    obj._background_tasks = {"local_mqtt_device_config": active}  # ruff: ignore[private-member-access]
    obj.data = {
        "device-1": {PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "SV3PM123456"}},
        "device-2": {PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "SV3PM789012"}},
        "unidentified": {},
    }
    obj._device_index = {}  # ruff: ignore[private-member-access]
    obj.device_supports_third_party_mqtt = lambda key: key != "device-2"
    query = AsyncMock()
    obj.async_query_third_party_mqtt_config = query

    await coordinator._async_query_third_party_mqtt_configs(obj.data)  # ruff: ignore[private-member-access]
    query.assert_not_called()
    active.set_result(None)
    await coordinator._async_query_third_party_mqtt_configs(obj.data)  # ruff: ignore[private-member-access]
    query.assert_awaited_once_with("device-1", allow_ble=False, allow_local_mqtt=False)


@pytest.mark.asyncio()
async def test_failed_config_push_retries_without_cloud_reconnect() -> None:
    """A transient 3046/BLE-113 failure retries without requiring reconnect."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj._shutdown_started = False  # ruff: ignore[private-member-access]
    obj._background_tasks = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_retry_pending = False  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj.hass = _TaskHass()
    obj.entry = SimpleNamespace(data={}, options={CONF_THIRD_PARTY_MQTT_ENABLE: True})
    retry_sleep = AsyncMock()
    obj._async_local_mqtt_config_retry_sleep = retry_sleep  # ruff: ignore[private-member-access]
    outcomes = iter((False, True))
    apply = AsyncMock(side_effect=lambda: next(outcomes))
    obj.async_apply_local_mqtt_config_to_devices = apply

    task = coordinator.async_schedule_local_mqtt_device_config()
    assert task is not None
    await task

    assert apply.await_count == _EXPECTED_CONFIG_PUSH_COUNT
    retry_sleep.assert_awaited_once()


@pytest.mark.asyncio()
async def test_confirmed_config_retries_until_device_traffic_is_observed() -> None:
    """A successful 3046 without a device PUBLISH is not terminal health."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj._shutdown_started = False  # ruff: ignore[private-member-access]
    obj._background_tasks = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_retry_pending = False  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj.hass = _TaskHass()
    obj.entry = SimpleNamespace(data={}, options={CONF_THIRD_PARTY_MQTT_ENABLE: True})
    retry_sleep = AsyncMock()
    obj._async_local_mqtt_config_retry_sleep = retry_sleep  # ruff: ignore[private-member-access]

    async def _apply() -> bool:
        await asyncio.sleep(0)
        attempts = retry_sleep.await_count
        obj._local_mqtt_config_diagnostics["last_status"] = (  # ruff: ignore[private-member-access]
            "config_confirmed_awaiting_device_traffic" if attempts == 0 else "success"
        )
        return True

    obj.async_apply_local_mqtt_config_to_devices = _apply

    task = coordinator.async_schedule_local_mqtt_device_config()
    assert task is not None
    await task

    retry_sleep.assert_awaited_once()


@pytest.mark.asyncio()
async def test_confirmed_config_without_traffic_stops_after_bounded_retries() -> None:
    """A silent device cannot trigger an infinite 3046 command loop."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    obj = cast("Any", coordinator)
    obj._shutdown_started = False  # ruff: ignore[private-member-access]
    obj._background_tasks = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_retry_pending = False  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj.hass = _TaskHass()
    obj.entry = SimpleNamespace(data={}, options={CONF_THIRD_PARTY_MQTT_ENABLE: True})
    retry_sleep = AsyncMock()
    obj._async_local_mqtt_config_retry_sleep = retry_sleep  # ruff: ignore[private-member-access]

    def _apply() -> bool:
        obj._local_mqtt_config_diagnostics["last_status"] = (  # ruff: ignore[private-member-access]
            "config_confirmed_awaiting_device_traffic"
        )
        return True

    apply = AsyncMock(side_effect=_apply)
    obj.async_apply_local_mqtt_config_to_devices = apply

    task = coordinator.async_schedule_local_mqtt_device_config()
    assert task is not None
    await task

    assert apply.await_count == _BOUNDED_CONFIG_APPLY_COUNT
    assert retry_sleep.await_count == _BOUNDED_CONFIG_APPLY_COUNT - 1
    assert "last_retry_exhausted_at" in obj._local_mqtt_config_diagnostics  # ruff: ignore[private-member-access]


@pytest.mark.asyncio()
async def test_automatic_bridge_preserves_stable_app_token() -> None:
    """The automatic bridge reuses its hidden persisted App-style token."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        data={},
        options={
            CONF_THIRD_PARTY_MQTT_ENABLE: True,
            CONF_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            CONF_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            CONF_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            CONF_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
            CONF_THIRD_PARTY_MQTT_TOKEN: "123456789",
        },
    )
    obj._local_mqtt_config_applied_signature = None  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_no_host_warned = False  # ruff: ignore[private-member-access]
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]
    obj._device_index = {  # ruff: ignore[private-member-access]
        "device-1": {PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: "SV3PM123456"}},
    }
    obj.data = {
        "device-1": {
            PAYLOAD_THIRD_PARTY_MQTT_CONFIG: {
                FIELD_THIRD_PARTY_MQTT_TOKEN: "123456789",
            },
        },
    }
    readback = AsyncMock(return_value=None)
    obj._async_query_third_party_mqtt_config_readback = readback  # ruff: ignore[private-member-access]
    setter = AsyncMock(return_value=None)
    obj.async_set_third_party_mqtt_config = setter

    assert await coordinator.async_apply_local_mqtt_config_to_devices() is True

    readback.assert_awaited_once_with("device-1")
    setter.assert_awaited_once_with(
        "device-1",
        enable=True,
        ip="192.168.2.212",
        port=_LOCAL_MQTT_PORT,
        username="mqtt_user",
        password="mqtt_password",
        token="123456789",
    )
    assert obj._local_mqtt_config_diagnostics["last_status"] == (  # ruff: ignore[private-member-access]
        "config_confirmed_awaiting_device_traffic"
    )


@pytest.mark.asyncio()
async def test_one_devices_traffic_does_not_confirm_every_device() -> None:
    """Each configured device must publish before the shared config is healthy."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    obj = cast("Any", coordinator)
    options = {
        CONF_THIRD_PARTY_MQTT_ENABLE: True,
        CONF_THIRD_PARTY_MQTT_IP: "192.168.2.212",
        CONF_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
        CONF_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
        CONF_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
        CONF_THIRD_PARTY_MQTT_TOKEN: "123456789",
    }
    obj.entry = SimpleNamespace(data={}, options=options)
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_no_host_warned = False  # ruff: ignore[private-member-access]
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]
    obj._device_index = {  # ruff: ignore[private-member-access]
        "device-1": {PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: "SV3PM123456"}},
        "device-2": {PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: "SV3PM789012"}},
    }
    obj.data = {
        device_id: {
            PAYLOAD_THIRD_PARTY_MQTT_CONFIG: {
                FIELD_THIRD_PARTY_MQTT_TOKEN: "123456789",
            },
        }
        for device_id in obj._device_index  # ruff: ignore[private-member-access]
    }
    obj._local_mqtt_config_applied_signature = (  # ruff: ignore[private-member-access]
        "192.168.2.212",
        _LOCAL_MQTT_PORT,
        "mqtt_user",
        "mqtt_password",
        (("device-1", "123456789"), ("device-2", "123456789")),
        ("device-1", "device-2"),
    )
    obj._local_mqtt_device_traffic_observed = True  # ruff: ignore[private-member-access]
    obj._local_mqtt_device_traffic_observed_ids = {"device-1"}  # ruff: ignore[private-member-access]
    readback = AsyncMock(return_value=None)
    obj._async_query_third_party_mqtt_config_readback = readback  # ruff: ignore[private-member-access]
    setter = AsyncMock(return_value=None)
    obj.async_set_third_party_mqtt_config = setter

    assert await coordinator.async_apply_local_mqtt_config_to_devices() is True

    assert {call.args[0] for call in readback.await_args_list} == {
        "device-1",
        "device-2",
    }
    assert setter.await_count == 2  # ruff: ignore[magic-value-comparison]
    assert obj._local_mqtt_config_diagnostics["last_status"] == (  # ruff: ignore[private-member-access]
        "config_confirmed_awaiting_device_traffic"
    )


def test_blank_setter_token_reuses_persisted_token_after_restart() -> None:
    """A fresh coordinator reuses the hidden token persisted in options."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        options={CONF_THIRD_PARTY_MQTT_TOKEN: "123456789"},
    )
    update_entry = MagicMock()
    obj.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=update_entry),
    )
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]

    assert coordinator._stable_third_party_mqtt_token("") == (  # ruff: ignore[private-member-access]
        "123456789",
        True,
    )
    update_entry.assert_not_called()


@pytest.mark.asyncio()
async def test_automatic_bridge_generates_and_persists_missing_app_token() -> None:
    """A missing device/options token gets one stable App-style fallback."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        data={},
        options={
            CONF_THIRD_PARTY_MQTT_ENABLE: True,
            CONF_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            CONF_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            CONF_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            CONF_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
        },
    )
    update_entry = MagicMock()
    obj.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=update_entry),
    )
    obj._local_mqtt_config_applied_signature = None  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_no_host_warned = False  # ruff: ignore[private-member-access]
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]
    obj._device_index = {  # ruff: ignore[private-member-access]
        "device-1": {PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: "SV3PM123456"}},
    }
    obj.data = {"device-1": {}}
    readback = AsyncMock(return_value=None)
    obj._async_query_third_party_mqtt_config_readback = readback  # ruff: ignore[private-member-access]
    setter = AsyncMock(return_value=None)
    obj.async_set_third_party_mqtt_config = setter

    assert await coordinator.async_apply_local_mqtt_config_to_devices() is True

    readback.assert_awaited_once_with("device-1")
    await_args = setter.await_args
    assert await_args is not None
    sent_token = await_args.kwargs["token"]
    assert len(sent_token) == 9  # ruff: ignore[magic-value-comparison]
    assert sent_token.isdecimal()
    update_entry.assert_called_once()
    assert (
        update_entry.call_args.kwargs["options"][CONF_THIRD_PARTY_MQTT_TOKEN]
        == sent_token
    )


@pytest.mark.asyncio()
async def test_automatic_bridge_skips_write_when_3047_matches() -> None:
    """A matching readback skips the write once device traffic proved the bridge.

    The read-back alone is not sufficient: it only shows what the device has
    stored. Live, a device answered 3047 with a perfect match while publishing
    nothing, so the write was skipped forever and the bridge never came up.
    Observed traffic is what licenses the skip.
    """
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        data={},
        options={
            CONF_THIRD_PARTY_MQTT_ENABLE: True,
            CONF_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            CONF_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            CONF_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            CONF_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
        },
    )
    obj.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=MagicMock()),
    )
    obj._local_mqtt_config_applied_signature = None  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_no_host_warned = False  # ruff: ignore[private-member-access]
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]
    obj._device_index = {  # ruff: ignore[private-member-access]
        "device-1": {
            PAYLOAD_DEVICE_META: {
                FIELD_DEVICE_SN: "SV3PM123456",
                FIELD_MODEL_CODE: 3001,
            }
        },
    }
    obj.data = {"device-1": {"device": {"deviceSn": "SV3PM123456"}}}
    # The device has already delivered frames, so its read-back is trustworthy.
    obj._local_mqtt_head_traffic_observed_ids = {"device-1"}  # ruff: ignore[private-member-access]
    call_order: list[str] = []

    def _readback(_device_id: str) -> dict[str, Any]:
        call_order.append("3047")
        return {
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
            FIELD_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            FIELD_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            FIELD_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            FIELD_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
            FIELD_THIRD_PARTY_MQTT_TOKEN: "123456789",
        }

    obj._async_query_third_party_mqtt_config_readback = AsyncMock(  # ruff: ignore[private-member-access]
        side_effect=_readback,
    )
    obj.async_set_third_party_mqtt_config = AsyncMock()

    assert await coordinator.async_apply_local_mqtt_config_to_devices() is True
    assert call_order == ["3047"]
    obj.async_set_third_party_mqtt_config.assert_not_awaited()
    assert obj._local_mqtt_config_diagnostics["last_status"] == "already_configured"  # ruff: ignore[private-member-access]
    obj.hass.config_entries.async_update_entry.assert_not_called()

    client = JackeryLocalMqttClient.__new__(JackeryLocalMqttClient)
    client._connected = True  # ruff: ignore[private-member-access]
    client.async_publish = AsyncMock()  # type: ignore[method-assign]
    client.async_subscribe_device_responses = AsyncMock()  # type: ignore[method-assign]
    obj._local_mqtt_client = client  # ruff: ignore[private-member-access]

    sent = await coordinator.async_poll_local_mqtt_devices("hb")
    client.async_subscribe_device_responses.assert_awaited_once_with("SV3PM123456")
    assert sent == 5  # ruff: ignore[magic-value-comparison]
    assert client.async_publish.await_count == sent
    assert {call.args[1]["token"] for call in client.async_publish.await_args_list} == {
        "123456789"
    }


@pytest.mark.asyncio()
async def test_matching_readback_without_traffic_still_rearms_the_bridge() -> None:
    """A silent device gets a fresh 3046 even though its 3047 read-back matches.

    Live regression: the device answered 3047 with an exact match on every
    attempt, so ``write_count`` stayed 0 and ``last_status`` stuck on
    ``already_configured`` — while it published nothing. Because the retry
    ladder only engages on ``config_confirmed_awaiting_device_traffic``, which
    requires a write, the bridge could never recover on its own.
    """
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        data={},
        options={
            CONF_THIRD_PARTY_MQTT_ENABLE: True,
            CONF_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            CONF_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            CONF_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            CONF_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
        },
    )
    obj.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=MagicMock()),
    )
    obj._local_mqtt_config_applied_signature = None  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_no_host_warned = False  # ruff: ignore[private-member-access]
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]
    obj._device_index = {  # ruff: ignore[private-member-access]
        "device-1": {
            PAYLOAD_DEVICE_META: {
                FIELD_DEVICE_SN: "SV3PM123456",
                FIELD_MODEL_CODE: 3001,
            }
        },
    }
    obj.data = {"device-1": {"device": {"deviceSn": "SV3PM123456"}}}
    # No frame has ever arrived from this device.
    obj._local_mqtt_head_traffic_observed_ids = set()  # ruff: ignore[private-member-access]

    obj._async_query_third_party_mqtt_config_readback = AsyncMock(  # ruff: ignore[private-member-access]
        return_value={
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
            FIELD_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            FIELD_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            FIELD_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            FIELD_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
            FIELD_THIRD_PARTY_MQTT_TOKEN: "123456789",
        },
    )
    obj.async_set_third_party_mqtt_config = AsyncMock()

    assert await coordinator.async_apply_local_mqtt_config_to_devices() is True

    obj.async_set_third_party_mqtt_config.assert_awaited_once()
    diagnostics = obj._local_mqtt_config_diagnostics  # ruff: ignore[private-member-access]
    assert diagnostics["write_count"] == 1
    # This status is what the bounded retry ladder waits on.
    assert diagnostics["last_status"] == "config_confirmed_awaiting_device_traffic"


@pytest.mark.asyncio()
async def test_automatic_bridge_writes_only_after_verified_3047_mismatch() -> None:
    """A real field mismatch still performs one ordered corrective write."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        data={},
        options={
            CONF_THIRD_PARTY_MQTT_ENABLE: True,
            CONF_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            CONF_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            CONF_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            CONF_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
        },
    )
    obj.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=MagicMock()),
    )
    obj._local_mqtt_config_applied_signature = None  # ruff: ignore[private-member-access]
    obj._local_mqtt_config_diagnostics = {}  # ruff: ignore[private-member-access]
    obj._local_mqtt_no_host_warned = False  # ruff: ignore[private-member-access]
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]
    obj._device_index = {  # ruff: ignore[private-member-access]
        "device-1": {PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: "SV3PM123456"}},
    }
    obj.data = {"device-1": {}}
    call_order: list[str] = []

    async def _readback(_device_id: str) -> dict[str, Any]:
        await asyncio.sleep(0)
        call_order.append("3047")
        return {
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
            FIELD_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            FIELD_THIRD_PARTY_MQTT_PORT: 1884,
            FIELD_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            FIELD_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
            FIELD_THIRD_PARTY_MQTT_TOKEN: "123456789",
        }

    async def _set_config(_device_id: str, **kwargs: Any) -> None:
        await asyncio.sleep(0)
        call_order.append("3046")
        assert kwargs["port"] == _LOCAL_MQTT_PORT
        assert kwargs["token"] == "123456789"

    obj._async_query_third_party_mqtt_config_readback = AsyncMock(  # ruff: ignore[private-member-access]
        side_effect=_readback,
    )
    obj.async_set_third_party_mqtt_config = AsyncMock(side_effect=_set_config)

    assert await coordinator.async_apply_local_mqtt_config_to_devices() is True
    assert call_order == ["3047", "3046"]
    assert obj._local_mqtt_config_diagnostics["write_count"] == 1  # ruff: ignore[private-member-access]


def _rediscovery_coordinator(*, connected: bool) -> tuple[Any, MagicMock]:
    """Build the runtime-discovery slice needed by the cmd=113 lifecycle test."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj._last_discovery_refresh_monotonic = float("-inf")  # ruff: ignore[private-member-access]
    obj._slow_metrics_interval_sec = 60  # ruff: ignore[private-member-access]
    obj._device_index = {"old-device": {}}  # ruff: ignore[private-member-access]
    obj._mqtt = SimpleNamespace(is_connected=connected)  # ruff: ignore[private-member-access]
    schedule = MagicMock()
    obj.async_schedule_local_mqtt_device_config = schedule
    return obj, schedule


@pytest.mark.asyncio()
async def test_runtime_discovery_pushes_config_to_new_device_when_connected() -> None:
    """A device added after startup receives 3046/BLE-113 without reconnect."""
    coordinator, schedule = _rediscovery_coordinator(connected=True)

    async def _discover() -> bool:
        await asyncio.sleep(0)
        coordinator._device_index["new-device"] = {}  # ruff: ignore[private-member-access]
        return True

    coordinator.async_discover = _discover

    await coordinator._async_refresh_discovery_if_due()  # ruff: ignore[private-member-access]

    schedule.assert_called_once_with()


@pytest.mark.asyncio()
async def test_runtime_discovery_schedules_config_while_cloud_disconnected() -> None:
    """BLE can configure a newly discovered device without Cloud-MQTT state."""
    coordinator, schedule = _rediscovery_coordinator(connected=False)

    async def _discover() -> bool:
        await asyncio.sleep(0)
        coordinator._device_index["new-device"] = {}  # ruff: ignore[private-member-access]
        return True

    coordinator.async_discover = _discover

    await coordinator._async_refresh_discovery_if_due()  # ruff: ignore[private-member-access]

    schedule.assert_called_once_with()


@pytest.mark.asyncio()
async def test_runtime_discovery_without_new_device_does_not_push_config() -> None:
    """An unchanged discovery snapshot does not emit redundant cmd=113 work."""
    coordinator, schedule = _rediscovery_coordinator(connected=True)
    coordinator.async_discover = AsyncMock(return_value=True)

    await coordinator._async_refresh_discovery_if_due()  # ruff: ignore[private-member-access]

    schedule.assert_not_called()


def test_incomplete_3047_echo_does_not_resolve_readback_waiter() -> None:
    """Incomplete or undecodable 3047 bodies cannot confirm or persist config."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    waiter = MagicMock()
    waiter.done.return_value = False
    obj._device_index = {}  # ruff: ignore[private-member-access]
    obj.data = {"device-1": {PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "SV3PM123456"}}}
    started = time.monotonic()
    obj._third_party_mqtt_readback_contexts = {  # ruff: ignore[private-member-access]
        waiter: command_dispatcher._ThirdPartyMqttReadbackContext(  # ruff: ignore[private-member-access]
            received_after=started,
            device_sn="SV3PM123456",
        )
    }
    obj._third_party_mqtt_config_waiters = {"device-1": [waiter]}  # ruff: ignore[private-member-access]
    observer = MagicMock()
    obj._local_mqtt_config_observer = observer  # ruff: ignore[private-member-access]
    obj._decode_third_party_mqtt_config_body = lambda _device_id, body: dict(body)  # ruff: ignore[private-member-access]

    for body in (
        {},
        {
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
            FIELD_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            FIELD_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            FIELD_THIRD_PARTY_MQTT_USERNAME: "ciphertext",
            FIELD_THIRD_PARTY_MQTT_PASSWORD: "ciphertext",
            FIELD_THIRD_PARTY_MQTT_TOKEN: "ciphertext",
            "_decode_error": "missing_bluetooth_key",
        },
        {
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
            FIELD_THIRD_PARTY_MQTT_IP: "192.168.2.212",
            FIELD_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
            FIELD_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
            FIELD_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
            FIELD_THIRD_PARTY_MQTT_TOKEN: "",
        },
    ):
        coordinator._store_third_party_mqtt_config_body(  # ruff: ignore[private-member-access]
            "device-1",
            body,
            ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
            received_at_monotonic=time.monotonic(),
            reported_device_sn="SV3PM123456",
        )

    waiter.set_result.assert_not_called()
    observer.assert_not_called()

    complete = {
        FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
        FIELD_THIRD_PARTY_MQTT_IP: "192.168.2.212",
        FIELD_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
        FIELD_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
        FIELD_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
        FIELD_THIRD_PARTY_MQTT_TOKEN: "123456789",
    }
    for received_at, owner in (
        (None, "SV3PM123456"),
        (started - 1, "SV3PM123456"),
        (time.monotonic(), "SV3PM789012"),
    ):
        coordinator._store_third_party_mqtt_config_body(  # ruff: ignore[private-member-access]
            "device-1",
            complete,
            ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
            received_at_monotonic=received_at,
            reported_device_sn=owner,
        )
        waiter.set_result.assert_not_called()
        observer.assert_not_called()

    coordinator._store_third_party_mqtt_config_body(  # ruff: ignore[private-member-access]
        "device-1",
        complete,
        ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
        received_at_monotonic=time.monotonic(),
        reported_device_sn="SV3PM123456",
    )

    waiter.set_result.assert_called_once_with({**complete, "_raw_body": complete})
    observer.assert_not_called()
    assert obj._local_mqtt_device_tokens == {"device-1": "123456789"}  # ruff: ignore[private-member-access]


@pytest.mark.asyncio()
async def test_third_party_mqtt_write_retries_stale_complete_readback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale first 3047 response is retried inside the bounded confirmation."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    obj = cast("Any", coordinator)
    obj.entry = SimpleNamespace(
        options={CONF_THIRD_PARTY_MQTT_TOKEN: "123456789"},
    )
    obj._generated_third_party_mqtt_token = None  # ruff: ignore[private-member-access]
    obj._device_index = {}  # ruff: ignore[private-member-access]
    obj.data = {"device-1": {PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "SV3PM123456"}}}
    obj.device_bluetooth_key = lambda _device_id: b"0123456789abcdef"
    obj._async_publish_command_ble_first = AsyncMock(return_value=None)  # ruff: ignore[private-member-access]
    expected = {
        FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
        FIELD_THIRD_PARTY_MQTT_IP: "192.168.2.212",
        FIELD_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
        FIELD_THIRD_PARTY_MQTT_USERNAME: "mqtt_user",
        FIELD_THIRD_PARTY_MQTT_PASSWORD: "mqtt_password",
        FIELD_THIRD_PARTY_MQTT_TOKEN: "123456789",
    }
    stale = {
        FIELD_THIRD_PARTY_MQTT_ENABLE: 0,
        FIELD_THIRD_PARTY_MQTT_IP: "",
        FIELD_THIRD_PARTY_MQTT_PORT: _LOCAL_MQTT_PORT,
        FIELD_THIRD_PARTY_MQTT_USERNAME: "",
        FIELD_THIRD_PARTY_MQTT_PASSWORD: "",
        FIELD_THIRD_PARTY_MQTT_TOKEN: "",
    }
    query = AsyncMock(side_effect=(stale, expected))
    obj._async_query_third_party_mqtt_config_readback = query  # ruff: ignore[private-member-access]
    observer = MagicMock()
    obj._local_mqtt_config_observer = observer  # ruff: ignore[private-member-access]
    monkeypatch.setattr(
        command_dispatcher,
        "_THIRD_PARTY_MQTT_READBACK_RETRY_DELAY_SEC",
        0.0,
    )

    await coordinator.async_set_third_party_mqtt_config(
        "device-1",
        enable=True,
        ip="192.168.2.212",
        port=_LOCAL_MQTT_PORT,
        username="mqtt_user",
        password="mqtt_password",
        token="123456789",
    )

    assert query.await_count == _EXPECTED_CONFIG_PUSH_COUNT
    observer.assert_called_once_with(expected)
