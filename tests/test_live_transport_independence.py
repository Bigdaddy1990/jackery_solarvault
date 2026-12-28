"""Regression tests for transport-independent entities and ordered live merges."""

import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import logging
from types import MethodType, SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault import (
    button as button_module,
    coordinator as coordinator_module,
    sensor as sensor_module,
)
from custom_components.jackery_solarvault.const import (
    ACTION_ID_EPS_ENABLED,
    ACTION_ID_PORTABLE_OUTPUT_AC,
    FIELD_ACCESSORIES,
    FIELD_ACTION_ID,
    FIELD_BODY,
    FIELD_CHARGE_PLAN_PW,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_POWER,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_VOLT,
    FIELD_DEVICE_ID,
    FIELD_DEVICE_SN,
    FIELD_DEV_TYPE,
    FIELD_ENERGY_PLAN_PW,
    FIELD_IN_PW,
    FIELD_IP,
    FIELD_MESSAGE_TYPE,
    FIELD_ONLINE_STATUS,
    FIELD_PV1,
    FIELD_PV_PW,
    FIELD_SW_EPS,
    FIELD_SW_EPS_STATE,
    FIELD_TIMESTAMP,
    MQTT_CMD_DEVICE_PROPERTY_CHANGE,
    MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
    MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
    PAYLOAD_BATTERY_PACKS,
    PAYLOAD_CT_METER,
    PAYLOAD_DEVICE,
    PAYLOAD_DISCOVERY,
    PAYLOAD_PROPERTIES,
    PAYLOAD_SYSTEM,
    PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID,
    SUBDEVICE_DEV_TYPE_BATTERY_PACK,
    SUBDEVICE_DEV_TYPE_CT,
    SUBDEVICE_DEV_TYPE_METER_HEAD,
    SUBDEVICE_DEV_TYPE_SMOKE,
    SUBDEVICE_DEV_TYPE_SOCKET,
    SUBDEVICE_FIELD_LAST_SEEN_AT,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
    _serialize_mqtt_messages_by_device,  # regression-tests callback ordering wrapper  # ruff: ignore[import-private-name]
    merge_shelly_cloud_item,
    mqtt_payload_observed_at,
    normalize_local_mqtt_payload,
    normalize_shelly_cloud_payload,
)
from custom_components.jackery_solarvault.entity import JackeryEntity
from custom_components.jackery_solarvault.ingest import TransportSource
from custom_components.jackery_solarvault.util import coordinator_entity_signature
from homeassistant.exceptions import HomeAssistantError

_LIVE_PV_W = 321
_CLOUD_PV_W = 100
_HTTP_PV_W = 450
_LIVE_CT_POWER_W = 900
_SHELLY_CT_POWER_W = 100
_CT_VOLTAGE_V = 230
_PLAN_POWER_W = 800

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from homeassistant.core import HomeAssistant


class _ImmediateBackgroundEntry:
    """Config-entry test double that schedules HA background tasks immediately."""

    @staticmethod
    def async_create_background_task(
        _hass: object,
        coro: Coroutine[Any, Any, Any],
        *,
        name: str,
        eager_start: bool,
    ) -> asyncio.Task[Any]:
        """Schedule the given coroutine like Home Assistant's config entry helper."""
        del eager_start
        return asyncio.create_task(coro, name=name)


def _set_test_attr(target: object, name: str, value: Any) -> None:
    """Set private coordinator seams used by narrow regression test doubles."""
    setattr(target, name, value)


async def test_home_and_ct_entities_register_without_current_values(
    hass: HomeAssistant,
) -> None:
    """A restart without push transports must re-create stable registry entities."""
    coordinator = MagicMock(name="coordinator")
    coordinator.data = {
        "dev-1": {
            PAYLOAD_PROPERTIES: {},
            PAYLOAD_DEVICE: {},
            PAYLOAD_DISCOVERY: {},
            PAYLOAD_SYSTEM: {},
        },
    }
    coordinator.has_smart_meter_accessory.return_value = True
    coordinator.async_add_listener.return_value = lambda: None
    entry = SimpleNamespace(
        entry_id="test-entry",
        data={},
        options={},
        runtime_data=coordinator,
        async_on_unload=MagicMock(),
    )
    added: list[Any] = []

    await sensor_module.async_setup_entry(
        hass,
        cast("Any", entry),
        cast("Any", added.extend),
    )

    unique_ids = {entity.unique_id for entity in added}
    assert "dev-1_energy_plan_power" in unique_ids
    assert "dev-1_grid_standard" in unique_ids
    assert "dev-1_smart_mode_active" in unique_ids
    assert "dev-1_today_load" in unique_ids
    assert "dev-1_alarm_count" in unique_ids
    assert "dev-1_firmware_version" in unique_ids
    assert "dev-1_smart_meter_lifetime_import_energy" in unique_ids
    assert "dev-1_smart_meter_phase_3_lifetime_import_energy" in unique_ids
    assert "dev-1_home_consumption_power" in unique_ids
    unsupported_voltage = next(
        entity
        for entity in added
        if entity.unique_id == "dev-1_smart_meter_phase_1_voltage"
    )
    unsupported_voltage._refresh_cache()  # ruff: ignore[private-member-access]
    coordinator.is_device_reachable.return_value = True
    # A reachable device without the field is ``unknown``, not ``unavailable``.
    assert unsupported_voltage.native_value is None
    assert unsupported_voltage.available is True


async def test_discovered_accessory_sensors_register_before_live_push(
    hass: HomeAssistant,
) -> None:
    """Discovery topology keeps accessory identities stable without MQTT/BLE."""
    coordinator = MagicMock(name="coordinator")
    coordinator.data = {
        "dev-1": {
            PAYLOAD_PROPERTIES: {},
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [
                    {
                        FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_BATTERY_PACK,
                        FIELD_DEVICE_SN: "pack-1",
                    },
                    {
                        FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_METER_HEAD,
                        FIELD_DEVICE_SN: "meter-1",
                    },
                    {
                        FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET,
                        FIELD_DEVICE_SN: "plug-1",
                    },
                    {
                        FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SMOKE,
                        FIELD_DEVICE_SN: "smoke-1",
                    },
                ],
            },
        },
    }
    coordinator._battery_pack_identity_overrides = {}  # ruff: ignore[private-member-access]
    for method_name in (
        "battery_pack_identity_serial",
        "battery_pack_observed_serial",
        "set_battery_pack_identity_override",
    ):
        setattr(
            coordinator,
            method_name,
            MethodType(getattr(JackerySolarVaultCoordinator, method_name), coordinator),
        )
    coordinator.has_smart_meter_accessory.return_value = False
    coordinator.async_add_listener.return_value = lambda: None
    entry = SimpleNamespace(
        entry_id="test-entry",
        data={},
        options={},
        runtime_data=coordinator,
        async_on_unload=MagicMock(),
    )
    added: list[Any] = []

    await sensor_module.async_setup_entry(
        hass,
        cast("Any", entry),
        cast("Any", added.extend),
    )

    unique_ids = {entity.unique_id for entity in added}
    assert "dev-1_battery_pack_pack_1_soc" in unique_ids
    assert "dev-1_meter_head_meter_1_input_power" in unique_ids
    assert "dev-1_smart_plug_plug_1_input_power" in unique_ids
    assert "dev-1_sub_device_smoke_1_alert_count" in unique_ids


async def test_home_and_plug_buttons_register_from_http_discovery() -> None:
    """Buttons do not require a BLE/local-MQTT property snapshot."""
    coordinator = MagicMock(name="coordinator")
    coordinator.data = {
        "dev-1": {
            PAYLOAD_PROPERTIES: {},
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [
                    {
                        FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET,
                        FIELD_DEVICE_SN: "plug-1",
                    },
                ],
            },
        },
    }
    coordinator.device_supports_advanced.return_value = True
    coordinator.async_add_listener.return_value = lambda: None
    entry = SimpleNamespace(
        runtime_data=coordinator,
        async_on_unload=MagicMock(),
    )
    added: list[Any] = []

    await button_module.async_setup_entry(
        cast("Any", None),
        cast("Any", entry),
        cast("Any", added.extend),
    )

    unique_ids = {entity.unique_id for entity in added}
    assert "dev-1_reboot_device" in unique_ids
    assert "dev-1_smart_plug_plug-1_read_schedule" in unique_ids


def test_entity_signature_tracks_discovery_accessory_topology() -> None:
    """Late accessory discovery triggers platform registration listeners."""
    empty = coordinator_entity_signature({
        "dev-1": {PAYLOAD_SYSTEM: {FIELD_ACCESSORIES: []}},
    })
    discovered = coordinator_entity_signature({
        "dev-1": {
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [
                    {
                        FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET,
                        FIELD_DEVICE_SN: "plug-1",
                    },
                ],
            },
        },
    })

    assert discovered != empty


def test_stale_cloud_offline_flag_does_not_hide_fresh_transport() -> None:
    """Fresh HTTP/MQTT/BLE reachability wins over a stale onlineStatus=0."""
    coordinator = MagicMock(name="coordinator")
    coordinator.data = {
        "dev-1": {PAYLOAD_DEVICE: {FIELD_ONLINE_STATUS: 0}},
    }
    coordinator.last_update_success = True
    coordinator.is_device_reachable.return_value = True
    entity = JackeryEntity(coordinator, "dev-1", "test")

    assert entity.available is True


def test_successful_recent_http_fetch_proves_device_reachability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP keeps entities usable when BLE and local MQTT are disabled."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    coordinator._configured_update_interval = timedelta(seconds=15)  # ruff: ignore[private-member-access]
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator._last_http_device_refresh_monotonic = {"dev-1": 100.0}  # ruff: ignore[private-member-access]
    coordinator.data = {"dev-1": {}}
    coordinator_any = cast("Any", coordinator)
    coordinator_any.is_device_locally_reachable = MethodType(
        lambda _self, _device_id: False,
        coordinator,
    )
    monkeypatch.setattr(coordinator_module.time, "monotonic", lambda: 110.0)

    assert coordinator.is_device_reachable("dev-1") is True


def _source_priority_coordinator() -> JackerySolarVaultCoordinator:
    """Return a minimal coordinator shell for source-priority merge tests."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    coordinator._configured_update_interval = timedelta(seconds=15)  # ruff: ignore[private-member-access]
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator.data = {}
    _set_test_attr(coordinator, "_device_index", {"dev-1": {}})
    coordinator._property_source_state = {}  # ruff: ignore[private-member-access]
    coordinator._accessory_source_state = {}  # ruff: ignore[private-member-access]
    coordinator._property_overrides = {}  # ruff: ignore[private-member-access]
    _set_test_attr(coordinator, "_live_property_received_monotonic", {})
    _set_test_attr(coordinator, "_live_ct_received_monotonic", {})
    coordinator._last_property_push_monotonic = float("-inf")  # ruff: ignore[private-member-access]
    return coordinator  # pyrefly: ignore [no-any-return-implicit]


def test_ble_frames_are_pushed_immediately_without_coalescing() -> None:
    """Every accepted BLE frame reaches HA instead of replacing a pending frame."""
    coordinator = _source_priority_coordinator()
    coordinator.data = {
        "dev-1": {PAYLOAD_PROPERTIES: {FIELD_PV_PW: 0}},
    }
    coordinator._device_registry_observer = None  # ruff: ignore[private-member-access]
    observed: list[int] = []

    def _capture_committed_value() -> None:
        observed.append(
            coordinator.data["dev-1"][PAYLOAD_PROPERTIES][FIELD_PV_PW],
        )

    cast("Any", vars(coordinator))["_listeners"] = {
        "test-listener": (_capture_committed_value, None)
    }

    coordinator._schedule_ble_partial_update(  # ruff: ignore[private-member-access]
        "dev-1",
        {PAYLOAD_PROPERTIES: {FIELD_PV_PW: 596}},
    )
    coordinator._schedule_ble_partial_update(  # ruff: ignore[private-member-access]
        "dev-1",
        {PAYLOAD_PROPERTIES: {FIELD_PV_PW: 609}},
    )

    assert observed == [596, 609]
    assert coordinator.data["dev-1"][PAYLOAD_PROPERTIES][FIELD_PV_PW] == 609  # ruff: ignore[magic-value-comparison]


def test_ble_freshness_metadata_alone_does_not_wake_all_entities() -> None:
    """An unchanged CT sample updates transport freshness without a HA state storm."""
    coordinator = _source_priority_coordinator()
    coordinator.data = {
        "dev-1": {
            PAYLOAD_CT_METER: {
                FIELD_CT_VOLT: _CT_VOLTAGE_V,
                SUBDEVICE_FIELD_LAST_SEEN_AT: "2026-08-23T00:00:00+00:00",
            },
        },
    }
    coordinator._device_registry_observer = None  # ruff: ignore[private-member-access]
    listener = MagicMock()
    cast("Any", vars(coordinator))["_listeners"] = {"test-listener": (listener, None)}

    coordinator._schedule_ble_partial_update(  # ruff: ignore[private-member-access]
        "dev-1",
        {
            PAYLOAD_CT_METER: {
                FIELD_CT_VOLT: _CT_VOLTAGE_V,
                SUBDEVICE_FIELD_LAST_SEEN_AT: "2026-08-23T00:00:01+00:00",
            },
        },
    )

    listener.assert_not_called()


def _command_coordinator() -> JackerySolarVaultCoordinator:
    """Return a minimal coordinator shell for independent command tests."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    coordinator_any = cast("Any", coordinator)
    coordinator_any.hass = SimpleNamespace()
    coordinator_any.entry = _ImmediateBackgroundEntry()
    _set_test_attr(coordinator, "_mqtt_session_generation", 0)
    _set_test_attr(coordinator, "_cloud_mqtt_command_attempt_sequence", 0)
    _set_test_attr(coordinator, "_bind_cloud_command_attempt", MagicMock())
    _set_test_attr(
        coordinator,
        "_record_successful_command_transports",
        MagicMock(),
    )
    _set_test_attr(
        coordinator,
        "_record_independent_cloud_mqtt_result",
        MagicMock(),
    )
    # pyrefly: ignore [no-any-return-implicit]
    return coordinator


def test_cloud_mqtt_replaces_unauthenticated_local_property_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloud values replace unauthenticated LAN values without a freshness delay."""
    clock = {"now": 100.0}
    monkeypatch.setattr(
        coordinator_module.time,
        "monotonic",
        lambda: clock["now"],
    )
    coordinator = _source_priority_coordinator()

    merged = coordinator._merge_main_properties_for_device(  # ruff: ignore[private-member-access]
        "dev-1",
        {},
        {FIELD_PV_PW: _LIVE_PV_W},
        source=TransportSource.LOCAL_MQTT,
    )
    merged = coordinator._merge_main_properties_for_device(  # ruff: ignore[private-member-access]
        "dev-1",
        merged,
        {
            FIELD_PV_PW: _CLOUD_PV_W,
            FIELD_CHARGE_PLAN_PW: _PLAN_POWER_W,
        },
        source=TransportSource.CLOUD_MQTT,
    )

    assert merged[FIELD_PV_PW] == _CLOUD_PV_W
    assert merged[FIELD_CHARGE_PLAN_PW] == _PLAN_POWER_W

    merged = coordinator._merge_main_properties_for_device(  # ruff: ignore[private-member-access]
        "dev-1",
        merged,
        {FIELD_PV_PW: _LIVE_PV_W},
        source=TransportSource.LOCAL_MQTT,
    )
    assert merged[FIELD_PV_PW] == _LIVE_PV_W

    clock["now"] = 101.0
    merged = coordinator._merge_main_properties_for_device(  # ruff: ignore[private-member-access]
        "dev-1",
        merged,
        {FIELD_PV_PW: _CLOUD_PV_W},
        source=TransportSource.CLOUD_MQTT,
    )

    assert merged[FIELD_PV_PW] == _CLOUD_PV_W


def test_fresh_ble_property_beats_http_while_http_fills_missing_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP stays active but cannot reverse a fresh BLE field."""
    monkeypatch.setattr(coordinator_module.time, "monotonic", lambda: 100.0)
    coordinator = _source_priority_coordinator()

    merged = coordinator._merge_main_properties_for_device(  # ruff: ignore[private-member-access]
        "dev-1",
        {},
        {FIELD_ENERGY_PLAN_PW: _LIVE_CT_POWER_W},
        source=TransportSource.BLE,
    )
    merged = coordinator._merge_main_properties_for_device(  # ruff: ignore[private-member-access]
        "dev-1",
        merged,
        {FIELD_ENERGY_PLAN_PW: 0, FIELD_PV_PW: _HTTP_PV_W},
        source=TransportSource.HTTP,
    )

    assert merged[FIELD_ENERGY_PLAN_PW] == _LIVE_CT_POWER_W
    assert merged[FIELD_PV_PW] == _HTTP_PV_W


def test_cloud_mqtt_replaces_unauthenticated_local_ct_property(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloud CT power replaces unauthenticated LAN values and supplies voltage."""
    monkeypatch.setattr(coordinator_module.time, "monotonic", lambda: 100.0)
    coordinator = _source_priority_coordinator()
    updated: dict[str, Any] = {}

    coordinator._merge_subdevice_data(  # ruff: ignore[private-member-access]
        updated,
        {FIELD_CT_POWER: _LIVE_CT_POWER_W},
        device_id="dev-1",
        source_transport=TransportSource.LOCAL_MQTT,
    )
    coordinator._merge_subdevice_data(  # ruff: ignore[private-member-access]
        updated,
        {
            FIELD_CT_POWER: _SHELLY_CT_POWER_W,
            FIELD_CT_VOLT: _CT_VOLTAGE_V,
        },
        device_id="dev-1",
        source_transport=TransportSource.CLOUD_MQTT,
    )

    assert updated[PAYLOAD_CT_METER][FIELD_CT_POWER] == _SHELLY_CT_POWER_W
    assert updated[PAYLOAD_CT_METER][FIELD_CT_VOLT] == _CT_VOLTAGE_V

    coordinator._merge_subdevice_data(  # ruff: ignore[private-member-access]
        updated,
        {FIELD_CT_POWER: _LIVE_CT_POWER_W},
        device_id="dev-1",
        source_transport=TransportSource.LOCAL_MQTT,
    )

    assert updated[PAYLOAD_CT_METER][FIELD_CT_POWER] == _LIVE_CT_POWER_W


def test_ble_ct_energy_is_normalized_to_shelly_wh_scale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BLE deci-Wh counters must agree with equivalent Shelly-Cloud Wh values."""
    monkeypatch.setattr(coordinator_module.time, "monotonic", lambda: 100.0)
    coordinator = _source_priority_coordinator()
    updated: dict[str, Any] = {}
    cloud_energy = {
        FIELD_CT_A_PHASE_ENERGY: 10_000,
        FIELD_CT_B_PHASE_ENERGY: 20_000,
        FIELD_CT_C_PHASE_ENERGY: 30_000,
        FIELD_CT_TOTAL_PHASE_ENERGY: 60_000,
        FIELD_CT_A_NEGATIVE_PHASE_ENERGY: 1_000,
        FIELD_CT_B_NEGATIVE_PHASE_ENERGY: 2_000,
        FIELD_CT_C_NEGATIVE_PHASE_ENERGY: 3_000,
        FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY: 6_000,
    }
    coordinator._merge_subdevice_data(  # ruff: ignore[private-member-access]
        updated,
        cloud_energy,
        device_id="dev-1",
        source_transport=TransportSource.CLOUD_MQTT,
    )
    coordinator._merge_subdevice_data(  # ruff: ignore[private-member-access]
        updated,
        {field: value / 10 for field, value in cloud_energy.items()},
        device_id="dev-1",
        source_transport=TransportSource.BLE,
    )

    for field, value in cloud_energy.items():
        assert updated[PAYLOAD_CT_METER][field] == value


async def test_cloud_subdevice_frame_is_ingested_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A `/device` subdevice frame must not traverse the accessory ingest twice."""
    coordinator = _source_priority_coordinator()
    current: dict[str, Any] = {
        PAYLOAD_PROPERTIES: {},
        PAYLOAD_DEVICE: {},
    }
    coordinator._merge_subdevice_data(  # ruff: ignore[private-member-access]
        current,
        {FIELD_CT_POWER: _LIVE_CT_POWER_W},
        device_id="dev-1",
        source_transport=TransportSource.LOCAL_MQTT,
    )
    coordinator.data = {"dev-1": current}
    _set_test_attr(coordinator, "_async_payload_debug_event", AsyncMock())
    _set_test_attr(coordinator, "_schedule_battery_pack_ota_enrichment", MagicMock())

    coordinator._device_registry_observer = None  # ruff: ignore[private-member-access]
    cast("Any", vars(coordinator))["_listeners"] = {}

    with caplog.at_level(
        logging.DEBUG,
        logger="custom_components.jackery_solarvault.coordinator",
    ):
        accepted = await coordinator.async_handle_mqtt_message(
            "hb/app/user/device",
            {
                FIELD_DEVICE_ID: "dev-1",
                FIELD_MESSAGE_TYPE: MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
                "body": {FIELD_CT_POWER: _SHELLY_CT_POWER_W},
            },
        )

    assert accepted == "dev-1"
    rejections = [
        record
        for record in caplog.records
        if "rejected ct_meter/ct fields" in record.getMessage()
    ]
    assert not rejections
    assert coordinator.data["dev-1"][PAYLOAD_CT_METER][FIELD_CT_POWER] == (
        _SHELLY_CT_POWER_W
    )


@pytest.mark.parametrize("nested_pv", [False, True])
async def test_stale_first_cloud_mqtt_snapshot_preserves_cached_state(
    nested_pv: bool,
) -> None:
    """A six-hour-old retained cloud frame cannot replace cached live state."""
    coordinator = _source_priority_coordinator()
    field = FIELD_PV1 if nested_pv else FIELD_PV_PW
    cached_value: Any = {FIELD_PV_PW: _LIVE_PV_W} if nested_pv else _LIVE_PV_W
    replay_value: Any = {FIELD_PV_PW: 900, "pvVolt": 400} if nested_pv else 900
    coordinator.data = {
        "dev-1": {
            PAYLOAD_PROPERTIES: {field: cached_value},
            PAYLOAD_DEVICE: {},
        }
    }
    coordinator._device_index = {"dev-1": {}}  # ruff: ignore[private-member-access]
    _set_test_attr(coordinator, "_async_payload_debug_event", AsyncMock())
    _set_test_attr(coordinator, "_schedule_battery_pack_ota_enrichment", MagicMock())
    _set_test_attr(coordinator, "_device_registry_observer", None)
    cast("Any", vars(coordinator))["_listeners"] = {}
    accepted = await coordinator.async_handle_mqtt_message(
        "hb/app/user/device",
        {
            FIELD_DEVICE_ID: "dev-1",
            FIELD_MESSAGE_TYPE: MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            FIELD_TIMESTAMP: (datetime.now(UTC) - timedelta(hours=6)).timestamp(),
            FIELD_BODY: {field: replay_value},
        },
    )

    assert accepted == "dev-1"
    expected = {FIELD_PV_PW: _LIVE_PV_W, "pvVolt": 400} if nested_pv else _LIVE_PV_W
    assert coordinator.data["dev-1"][PAYLOAD_PROPERTIES][field] == expected


async def test_portable_write_uses_ble_before_cloud_mqtt() -> None:
    """Portable action IDs dispatch through every supported app transport."""
    coordinator = _command_coordinator()
    ble_mock = AsyncMock(return_value=True)
    publish_mock = AsyncMock()
    coordinator_any = cast("Any", coordinator)
    coordinator_any.async_send_ble_command = ble_mock
    _set_test_attr(coordinator, "_async_publish_command", publish_mock)

    await coordinator._async_publish_command_ble_first(  # ruff: ignore[private-member-access]
        "dev-1",
        message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
        action_id=ACTION_ID_PORTABLE_OUTPUT_AC,
        cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[ACTION_ID_PORTABLE_OUTPUT_AC],
        body_fields={"ac": 1},
    )

    ble_mock.assert_awaited_once()
    publish_mock.assert_awaited_once()


async def test_portable_write_falls_back_to_cloud_mqtt_after_ble_failure() -> None:
    """A portable BLE error cannot swallow the Cloud-MQTT fallback."""
    coordinator = _command_coordinator()
    ble_mock = AsyncMock(side_effect=RuntimeError("BLE unavailable"))
    publish_mock = AsyncMock()
    coordinator_any = cast("Any", coordinator)
    coordinator_any.async_send_ble_command = ble_mock
    _set_test_attr(coordinator, "_async_publish_command", publish_mock)

    await coordinator._async_publish_command_ble_first(  # ruff: ignore[private-member-access]
        "dev-1",
        message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
        action_id=ACTION_ID_PORTABLE_OUTPUT_AC,
        cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[ACTION_ID_PORTABLE_OUTPUT_AC],
        body_fields={"ac": 1},
    )

    publish_mock.assert_awaited_once()


async def test_mqtt_frames_for_one_device_keep_callback_order() -> None:
    """A delayed older frame cannot finish after and overwrite a newer frame."""
    release_first = asyncio.Event()
    events: list[str] = []

    class _OrderedHandler:
        def __init__(self) -> None:
            self.data: dict[str, dict[str, Any]] = {"dev-1": {}}
            self._mqtt_message_locks: dict[str, asyncio.Lock] = {}

        @staticmethod
        def _resolve_device_id_from_mqtt(_payload: dict[str, Any]) -> str:
            return "dev-1"

        @_serialize_mqtt_messages_by_device
        async def handle(self, topic: str, _payload: dict[str, Any]) -> str:
            assert self.data
            events.append(f"start:{topic}")
            if topic == "first":
                await release_first.wait()
            events.append(f"end:{topic}")
            return "dev-1"

    handler = _OrderedHandler()
    first = asyncio.ensure_future(handler.handle("first", {}))
    await asyncio.sleep(0)
    second = asyncio.ensure_future(handler.handle("second", {}))
    await asyncio.sleep(0)

    assert events == ["start:first"]
    release_first.set()
    await asyncio.gather(first, second)
    assert events == ["start:first", "end:first", "start:second", "end:second"]


async def test_ble_proxy_failure_cannot_block_cloud_command_fallback() -> None:
    """A failed optional BLE/ESPHome path must still dispatch through cloud MQTT."""
    coordinator = _command_coordinator()
    ble_mock = AsyncMock(
        side_effect=HomeAssistantError("ESPHome Bluetooth proxy unavailable"),
    )
    publish_mock = AsyncMock()
    coordinator_any = cast("Any", coordinator)
    coordinator_any.async_send_ble_command = ble_mock
    _set_test_attr(coordinator, "_async_publish_command", publish_mock)

    await coordinator._async_publish_command_ble_first(  # ruff: ignore[private-member-access]
        "device-1",
        message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
        action_id=ACTION_ID_EPS_ENABLED,
        cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE,
        body_fields={FIELD_SW_EPS: 1},
    )

    publish_mock.assert_awaited_once()
    await_args = publish_mock.await_args
    assert await_args is not None
    assert await_args.args == ("device-1",)
    assert await_args.kwargs["message_type"] == MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE
    assert await_args.kwargs["action_id"] == ACTION_ID_EPS_ENABLED
    assert await_args.kwargs["cmd"] == MQTT_CMD_DEVICE_PROPERTY_CHANGE
    assert await_args.kwargs["body_fields"] == {FIELD_SW_EPS: 1}
    assert await_args.kwargs["ensure_mqtt"] is True


def test_local_metadata_does_not_hide_top_level_live_body() -> None:
    """messageType/actionId on body-only LAN JSON must not drop live fields."""
    normalized = normalize_local_mqtt_payload({
        FIELD_MESSAGE_TYPE: "UploadCombineData",
        FIELD_ACTION_ID: 3012,
        FIELD_DEVICE_ID: "dev-1",
        FIELD_PV_PW: _LIVE_PV_W,
    })

    assert normalized[FIELD_DEVICE_ID] == "dev-1"
    assert normalized["body"][FIELD_PV_PW] == _LIVE_PV_W


def test_local_ts_is_promoted_to_protocol_observation_time() -> None:
    """LAN ``ts`` orders body-only and enveloped frames in shared ingest."""
    raw_ts = 1_787_424_795
    body_only = normalize_local_mqtt_payload({
        "ts": raw_ts,
        FIELD_DEVICE_ID: "dev-1",
        FIELD_PV_PW: _LIVE_PV_W,
    })
    enveloped = normalize_local_mqtt_payload({
        "ts": raw_ts,
        FIELD_DEVICE_ID: "dev-1",
        "body": {FIELD_PV_PW: _LIVE_PV_W},
    })

    assert body_only[FIELD_TIMESTAMP] == raw_ts
    assert enveloped[FIELD_TIMESTAMP] == raw_ts
    assert mqtt_payload_observed_at(body_only) is not None
    assert mqtt_payload_observed_at(enveloped) is not None


def test_invalid_local_ts_never_blocks_live_payload_normalization() -> None:
    """Malformed JSON timestamp containers cannot discard the live body."""
    for invalid_ts in ({}, []):
        body_only = normalize_local_mqtt_payload({
            "ts": invalid_ts,
            FIELD_DEVICE_ID: "dev-1",
            FIELD_PV_PW: _LIVE_PV_W,
        })
        enveloped = normalize_local_mqtt_payload({
            "ts": invalid_ts,
            FIELD_DEVICE_ID: "dev-1",
            "body": {FIELD_PV_PW: _LIVE_PV_W},
        })

        assert FIELD_TIMESTAMP not in body_only
        assert FIELD_TIMESTAMP not in enveloped
        assert body_only["body"][FIELD_PV_PW] == _LIVE_PV_W
        assert enveloped["body"][FIELD_PV_PW] == _LIVE_PV_W


async def test_body_only_local_mqtt_routes_each_live_control_and_pv_field() -> None:
    """A single-field LAN frame must reach properties without envelope metadata."""
    field_values: tuple[tuple[str, object], ...] = (
        (FIELD_CHARGE_PLAN_PW, 800),
        (FIELD_ENERGY_PLAN_PW, 700),
        (FIELD_SW_EPS, 1),
        (FIELD_SW_EPS_STATE, 1),
        (FIELD_PV1, {"pw": _LIVE_PV_W}),
    )

    for field, value in field_values:
        coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
        coordinator.data = {"dev-1": {PAYLOAD_PROPERTIES: {}}}
        coordinator._device_index = {"dev-1": {}}  # ruff: ignore[private-member-access]
        coordinator._property_overrides = {}  # ruff: ignore[private-member-access]
        coordinator._last_property_push_monotonic = float("-inf")  # ruff: ignore[private-member-access]
        _set_test_attr(coordinator, "_live_property_received_monotonic", {})
        coordinator._local_mqtt_last_message_monotonic = float("-inf")  # ruff: ignore[private-member-access]
        coordinator._local_mqtt_last_device_message_monotonic = {}  # ruff: ignore[private-member-access]
        captured: dict[str, dict[str, Any]] = {}

        async def _debug_event(  # ruff: ignore[unused-async]
            _event_or_factory: object,
        ) -> None:
            return

        _set_test_attr(coordinator, "_async_payload_debug_event", _debug_event)
        _set_test_attr(coordinator, "_push_partial_update", captured.update)
        _set_test_attr(
            coordinator,
            "_schedule_battery_pack_ota_enrichment",
            lambda _device_id: None,
        )

        await coordinator.async_handle_local_mqtt_message(
            "jackery/live",
            {FIELD_DEVICE_ID: "dev-1", field: value},
        )

        assert captured["dev-1"][PAYLOAD_PROPERTIES][field] == value


def test_stale_shelly_cache_fills_but_does_not_replace_live_ct() -> None:
    """A cached Shelly response may add fields but not reverse live CT power."""
    entry = {
        PAYLOAD_CT_METER: {
            FIELD_DEVICE_SN: "5c013b048e3c",
            FIELD_CT_POWER: _LIVE_CT_POWER_W,
        },
    }

    assert merge_shelly_cloud_item(
        entry,
        {
            FIELD_DEVICE_SN: "5c013b048e3c",
            FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_CT,
            FIELD_CT_POWER: _SHELLY_CT_POWER_W,
            FIELD_CT_VOLT: _CT_VOLTAGE_V,
        },
        fill_only=True,
    )
    assert entry[PAYLOAD_CT_METER][FIELD_CT_POWER] == _LIVE_CT_POWER_W
    assert entry[PAYLOAD_CT_METER][FIELD_CT_VOLT] == _CT_VOLTAGE_V


def test_shelly_ip_address_is_not_copied_into_input_power() -> None:
    """Shelly network metadata and portable PowerBody ``ip`` must not collide."""
    normalized = normalize_shelly_cloud_payload({FIELD_IP: "192.168.2.109"})

    assert normalized[FIELD_IP] == "192.168.2.109"
    assert FIELD_IN_PW not in normalized


@pytest.mark.parametrize("known_pack", [True, False])
@pytest.mark.parametrize("local_mqtt", [True, False])
async def test_mqtt_pack_cell_temperature_push_reaches_its_pack(
    known_pack: bool,
    local_mqtt: bool,
) -> None:
    """A sparse cmd 107 pack push routes through either MQTT transport."""
    coordinator = _source_priority_coordinator()
    packs = (
        [{FIELD_DEVICE_SN: "PACK-SN", "devType": 1, "batSoc": 5}] if known_pack else []
    )
    coordinator.data = {
        "dev-1": {
            PAYLOAD_PROPERTIES: {"cellTemp": 179},
            PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "HEAD-SN"},
            PAYLOAD_BATTERY_PACKS: packs,
        }
    }
    coordinator._device_index = {"dev-1": {}}  # ruff: ignore[private-member-access]
    _set_test_attr(coordinator, "_async_payload_debug_event", AsyncMock())
    _set_test_attr(coordinator, "_schedule_battery_pack_ota_enrichment", MagicMock())
    _set_test_attr(coordinator, "_mqtt_session_actions_seen", set())
    _set_test_attr(coordinator, "_synchronize_mqtt_session_generation", MagicMock())
    _set_test_attr(coordinator, "_local_mqtt_last_device_message_monotonic", {})

    def _capture(new_data: dict[str, dict[str, Any]], **_kwargs: object) -> None:
        for device_id, partial in new_data.items():
            coordinator.data.setdefault(device_id, {}).update(partial)

    _set_test_attr(coordinator, "_push_partial_update", _capture)
    payload = {
        FIELD_DEVICE_ID: "dev-1",
        FIELD_MESSAGE_TYPE: MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
        "actionId": 0,
        FIELD_TIMESTAMP: datetime.now(UTC).timestamp(),
        FIELD_BODY: {
            "cellTemp": 251,
            "cmd": 107,
            FIELD_DEVICE_SN: "PACK-SN",
            "messageId": 0,
        },
    }
    if local_mqtt:
        payload["type"] = 107
        assert await coordinator.async_handle_local_mqtt_message(
            "hb/device/HEAD-SN/event", payload
        )
    else:
        await coordinator.async_handle_mqtt_message("hb/app/user/device", payload)

    entry = coordinator.data["dev-1"]
    pack_rows = [
        row
        for row in entry[PAYLOAD_BATTERY_PACKS]
        if row.get(FIELD_DEVICE_SN) == "PACK-SN"
    ]
    assert pack_rows
    assert pack_rows[0]["cellTemp"] == 251  # ruff: ignore[magic-value-comparison]
    assert entry[PAYLOAD_PROPERTIES]["cellTemp"] == 179  # ruff: ignore[magic-value-comparison]


@pytest.mark.parametrize("local_mqtt", [False, True])
@pytest.mark.parametrize("primary_serial", [None, "PACK-1", "PACK-3"])
@pytest.mark.parametrize("supplementary_key", ["subDevices", "subDevice"])
@pytest.mark.parametrize("anonymous_supplementary", [False, True])
async def test_parallel_pack_lists_keep_all_serial_owned_fields(
    local_mqtt: bool,
    primary_serial: str | None,
    supplementary_key: str,
    anonymous_supplementary: bool,
) -> None:
    """One recognized pack list must not hide another list in the same frame."""
    coordinator = _source_priority_coordinator()
    original_packs = [
        {FIELD_DEVICE_SN: "PACK-1", "devType": 1, "inEgy": 10},
        {FIELD_DEVICE_SN: "PACK-2", "devType": 1, "inEgy": 20},
        {FIELD_DEVICE_SN: "PACK-3", "devType": 1, "inEgy": 36400},
    ]
    coordinator.data = {
        "dev-1": {
            PAYLOAD_PROPERTIES: {"cellTemp": 179},
            PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "HEAD-SN"},
            PAYLOAD_BATTERY_PACKS: original_packs,
        }
    }
    coordinator._device_index = {"dev-1": {}}  # ruff: ignore[private-member-access]
    _set_test_attr(coordinator, "_async_payload_debug_event", AsyncMock())
    _set_test_attr(coordinator, "_schedule_battery_pack_ota_enrichment", MagicMock())
    _set_test_attr(coordinator, "_local_mqtt_last_device_message_monotonic", {})
    _set_test_attr(coordinator, "_device_registry_observer", None)
    cast("Any", vars(coordinator))["_listeners"] = {}
    _set_test_attr(coordinator, "_mqtt_session_actions_seen", set())
    primary: dict[str, Any] = {"batSoc": 55}
    if primary_serial is not None:
        primary[FIELD_DEVICE_SN] = primary_serial
    supplementary = {
        FIELD_DEVICE_SN: "PACK-3",
        "cellTemp": 274,
        "inPw": 300,
        "outPw": 0,
        "inEgy": 36435,
        "outEgy": 34652,
        "version": "1.2.3",
    }
    if anonymous_supplementary:
        supplementary.pop(FIELD_DEVICE_SN)
    payload = {
        FIELD_DEVICE_ID: "dev-1",
        FIELD_DEVICE_SN: "HEAD-SN",
        FIELD_MESSAGE_TYPE: MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
        "type": 107,
        "actionId": 0,
        FIELD_BODY: {
            "devType": 1,
            "batteryPacks": [primary],
            supplementary_key: [supplementary],
        },
    }
    original_payload = deepcopy(payload)

    if local_mqtt:
        assert await coordinator.async_handle_local_mqtt_message(
            "hb/device/HEAD-SN/event", payload
        )
    else:
        await coordinator.async_handle_mqtt_message("hb/app/user/device", payload)

    entry = coordinator.data["dev-1"]
    rows = {
        row[FIELD_DEVICE_SN]: row
        for row in entry[PAYLOAD_BATTERY_PACKS]
        if row.get(FIELD_DEVICE_SN) is not None
    }
    if primary_serial is not None:
        assert rows[primary_serial]["batSoc"] == primary["batSoc"]
    else:
        assert "batSoc" not in rows["PACK-3"]
        assert any(
            row.get(FIELD_DEVICE_SN) is None and row.get("batSoc") == primary["batSoc"]
            for row in entry[PAYLOAD_BATTERY_PACKS]
        )
    if anonymous_supplementary:
        assert any(
            row.get(FIELD_DEVICE_SN) is None
            and all(row.get(key) == value for key, value in supplementary.items())
            for row in entry[PAYLOAD_BATTERY_PACKS]
        )
        for original_pack in original_packs:
            serial = original_pack[FIELD_DEVICE_SN]
            expected = dict(original_pack)
            if serial == primary_serial:
                expected.update(primary)
            assert rows[serial] == expected
    else:
        assert all(rows["PACK-3"][key] == value for key, value in supplementary.items())
    assert rows["PACK-2"] == original_packs[1]
    if primary_serial != "PACK-1":
        assert rows["PACK-1"] == original_packs[0]
    assert entry[PAYLOAD_PROPERTIES] == {"cellTemp": 179}
    assert payload == original_payload


@pytest.mark.parametrize("anonymous_primary", [False, True])
def test_parallel_pack_lists_do_not_identify_anonymous_rows(
    anonymous_primary: bool,
) -> None:
    """Positions in different lists cannot prove a shared physical identity."""
    identified = {FIELD_DEVICE_SN: "PACK-3", "cellTemp": 274}
    anonymous = {"batSoc": 55}
    primary = anonymous if anonymous_primary else identified
    supplementary = identified if anonymous_primary else anonymous
    payload = {"batteryPacks": [primary], "subDevices": [supplementary]}
    original_payload = deepcopy(payload)

    extracted = JackerySolarVaultCoordinator._battery_packs_from_source(payload)  # ruff: ignore[private-member-access]

    assert extracted == [primary, supplementary]
    assert payload == original_payload


@pytest.mark.parametrize("explicit_parent_id", [True, False])
@pytest.mark.parametrize("explicit_pack_type", [True, False])
@pytest.mark.parametrize("temperature_present", [True, False])
@pytest.mark.parametrize("wrapped_updates", [False, True])
async def test_flat_local_pack_update_keeps_serial_temperature_and_lifetimes(
    explicit_parent_id: bool,
    explicit_pack_type: bool,
    temperature_present: bool,
    wrapped_updates: bool,
) -> None:
    """A flattened HomeSubModel increment belongs to its serial, not pack one."""
    coordinator = _source_priority_coordinator()
    original_packs = [
        {FIELD_DEVICE_SN: "PACK-1", "devType": 1, "inEgy": 10},
        {FIELD_DEVICE_SN: "PACK-2", "devType": 1, "inEgy": 20},
        {FIELD_DEVICE_SN: "PACK-3", "devType": 1, "inEgy": 36400},
    ]
    coordinator.data = {
        "dev-1": {
            PAYLOAD_PROPERTIES: {"cellTemp": 179},
            PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "HEAD-SN"},
            PAYLOAD_BATTERY_PACKS: original_packs,
        }
    }
    coordinator._device_index = {"dev-1": {}}  # ruff: ignore[private-member-access]
    _set_test_attr(coordinator, "_async_payload_debug_event", AsyncMock())
    _set_test_attr(coordinator, "_schedule_battery_pack_ota_enrichment", MagicMock())
    _set_test_attr(coordinator, "_local_mqtt_last_device_message_monotonic", {})
    _set_test_attr(coordinator, "_device_registry_observer", None)
    cast("Any", vars(coordinator))["_listeners"] = {}
    payload: dict[str, Any] = {
        "type": 107,
        "devType": 1,
        "cmd": 107,
        FIELD_DEVICE_SN: "PACK-3",
        "cellTemp": 274,
        "batSoc": 55,
        "inPw": 300,
        "outPw": 0,
        "inEgy": 36435,
        "outEgy": 34652,
        "version": "1.2.3",
    }
    if explicit_parent_id:
        payload[FIELD_DEVICE_ID] = "dev-1"
    if not explicit_pack_type:
        payload.pop("devType")
    if not temperature_present:
        payload.pop("cellTemp")
    pack_fields = ("cellTemp", "batSoc", "inPw", "outPw", "inEgy", "outEgy", "version")
    expected_fields = {key: payload[key] for key in pack_fields if key in payload}
    if wrapped_updates:
        payload["updates"] = {key: payload.pop(key) for key in expected_fields}

    assert await coordinator.async_handle_local_mqtt_message(
        "hb/device/HEAD-SN/event", payload
    )
    entry = coordinator.data["dev-1"]
    rows = {row[FIELD_DEVICE_SN]: row for row in entry[PAYLOAD_BATTERY_PACKS]}
    assert rows["PACK-1"] == original_packs[0]
    assert rows["PACK-2"] == original_packs[1]
    assert all(rows["PACK-3"][key] == value for key, value in expected_fields.items())
    assert entry[PAYLOAD_PROPERTIES]["cellTemp"] == 179  # ruff: ignore[magic-value-comparison]
