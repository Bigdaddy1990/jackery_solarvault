"""Regression coverage for Layer-5 lifetime counters across HA restarts."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from custom_components.jackery_solarvault.const import (
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_DEVICE_SN,
    FIELD_IN_EGY,
    FIELD_TOTAL_ENERGY,
    PAYLOAD_BATTERY_PACKS,
    PAYLOAD_CT_METER,
    PAYLOAD_SMART_PLUGS,
)
from custom_components.jackery_solarvault.sensor import (
    BATTERY_PACK_SENSOR_DESCRIPTIONS,
    SMART_METER_SENSOR_DESCRIPTIONS,
    SMART_PLUG_SENSOR_DESCRIPTIONS,
    STAT_DESCRIPTIONS,
    JackeryBatteryPackSensor,
    JackerySmartMeterSensor,
    JackerySmartPlugSensor,
    JackeryStatSensor,
    _StatCacheSnapshot,  # ruff: ignore[import-private-name]
    _async_restored_lifetime_energy_value,  # ruff: ignore[import-private-name]
    _async_restored_pack_measurement_value,  # ruff: ignore[import-private-name]
)
from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.const import ATTR_RESTORED, UnitOfEnergy, UnitOfPower

_DEVICE_ID = "dev-1"


def test_live_main_and_pack_counters_use_hundredths_of_kwh() -> None:
    """Captured Layer-5 counters convert from 0.01 kWh to native kWh."""
    main = next(
        item for item in STAT_DESCRIPTIONS if item.key == "battery_charge_energy"
    )
    pack = next(
        item
        for item in BATTERY_PACK_SENSOR_DESCRIPTIONS
        if item.key == "lifetime_charge_energy"
    )

    assert main.transform(54_762) == pytest.approx(547.62)
    assert pack.transform(26_779) == pytest.approx(267.79)


def _lifetime_restore_entity(stored: SensorExtraStoredData) -> SimpleNamespace:
    """Pair stored sensor data with a matching entity and physical parent."""
    unique_id = f"{_DEVICE_ID}_battery_charge_energy"
    state = SimpleNamespace(
        attributes={
            "energy_owner": {"parent_serial": "parent-1"},
            "source_unique_id": unique_id,
        }
    )
    return SimpleNamespace(
        _device_id=_DEVICE_ID,
        unique_id=unique_id,
        coordinator=SimpleNamespace(
            _device_index={_DEVICE_ID: {"device_meta": {FIELD_DEVICE_SN: "PARENT-1"}}}
        ),
        async_get_last_state=lambda: _async_value(state),
        async_get_last_sensor_data=lambda: _async_value(stored),
    )


@pytest.mark.asyncio()
async def test_restore_validator_accepts_nonnegative_kwh_lifetime_value() -> None:
    """HA's stored native kWh value remains usable while Layer 5 is absent."""
    entity = _lifetime_restore_entity(
        SensorExtraStoredData(54.25, UnitOfEnergy.KILO_WATT_HOUR)
    )

    restored = await _async_restored_lifetime_energy_value(
        cast("Any", entity),
        UnitOfEnergy.KILO_WATT_HOUR,
    )

    assert restored == pytest.approx(54.25)


@pytest.mark.asyncio()
async def test_restore_validator_converts_legacy_wh_lifetime_value() -> None:
    """A prior Wh state becomes the equivalent native kWh lifetime anchor."""
    entity = _lifetime_restore_entity(
        SensorExtraStoredData(108_550, UnitOfEnergy.WATT_HOUR)
    )

    restored = await _async_restored_lifetime_energy_value(
        cast("Any", entity),
        UnitOfEnergy.KILO_WATT_HOUR,
    )

    assert restored == pytest.approx(108.55)


async def _async_value(value: Any) -> Any:  # ruff: ignore[unused-async]
    """Return one value through the same await boundary as RestoreSensor."""
    return value


def test_system_lifetime_restore_is_replaced_by_real_transport_value() -> None:
    """A restored battery total is temporary and never overrides fresh telemetry."""
    description = next(
        item for item in STAT_DESCRIPTIONS if item.key == "battery_charge_energy"
    )
    sensor = JackeryStatSensor(
        cast("Any", SimpleNamespace()),
        _DEVICE_ID,
        description,
    )
    sensor._restored_lifetime_value = 54.25  # ruff: ignore[private-member-access]

    sensor._apply_cache_snapshot(  # ruff: ignore[private-member-access]
        _StatCacheSnapshot(None, {"source_section": "properties"}, "properties")
    )
    assert sensor.native_value == pytest.approx(54.25)
    assert sensor.extra_state_attributes["value_restored"] is True

    sensor._apply_cache_snapshot(  # ruff: ignore[private-member-access]
        _StatCacheSnapshot(55.0, {"source_section": "properties"}, "properties")
    )
    assert sensor.native_value == pytest.approx(55.0)
    assert "value_restored" not in sensor.extra_state_attributes


def test_pack_lifetime_restore_is_replaced_by_real_transport_value() -> None:
    """A pack keeps its prior total until a fresh inEgy counter arrives."""
    sensor = JackeryBatteryPackSensor.__new__(JackeryBatteryPackSensor)
    mutable = cast("Any", sensor)
    mutable.coordinator = SimpleNamespace(
        data={
            _DEVICE_ID: {
                PAYLOAD_BATTERY_PACKS: [{FIELD_DEVICE_SN: "PACK-1"}],
            }
        }
    )
    mutable._device_id = _DEVICE_ID  # ruff: ignore[private-member-access]
    mutable._pack_index = 1  # ruff: ignore[private-member-access]
    mutable._pack_sn = "PACK-1"  # ruff: ignore[private-member-access]
    mutable._pack_key = "battery_pack_pack_1"  # ruff: ignore[private-member-access]
    mutable.entity_description = next(
        item
        for item in BATTERY_PACK_SENSOR_DESCRIPTIONS
        if item.key == "lifetime_charge_energy"
    )
    mutable._cached_native_value = None  # ruff: ignore[private-member-access]
    mutable._cached_attrs = {}  # ruff: ignore[private-member-access]
    mutable._restored_lifetime_value = 26.523  # ruff: ignore[private-member-access]

    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value == pytest.approx(26.523)
    assert mutable._cached_attrs["value_restored"] is True  # ruff: ignore[private-member-access]

    mutable.coordinator.data[_DEVICE_ID][PAYLOAD_BATTERY_PACKS][0][FIELD_IN_EGY] = (
        26_600
    )
    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value == pytest.approx(266.0)
    assert "value_restored" not in mutable._cached_attrs  # ruff: ignore[private-member-access]


@pytest.mark.asyncio()
async def test_pack_power_restore_reads_stored_watt_value() -> None:
    """An unchanged pack power value can survive a restart."""
    state = SimpleNamespace(attributes={"pack_serial_number": "PACK-1"})
    entity = SimpleNamespace(
        _pack_sn="PACK-1",
        async_get_last_state=lambda: _async_value(state),
        async_get_last_sensor_data=lambda: _async_value(
            SensorExtraStoredData(23.9, UnitOfPower.WATT)
        ),
    )

    restored = await _async_restored_pack_measurement_value(
        cast("Any", entity),
        UnitOfPower.WATT,
    )

    assert restored == pytest.approx(23.9)


def test_pack_temperature_requires_a_current_frame() -> None:
    """An old HA value must not masquerade as a current pack temperature."""
    sensor = JackeryBatteryPackSensor.__new__(JackeryBatteryPackSensor)
    mutable = cast("Any", sensor)
    mutable.coordinator = SimpleNamespace(
        data={
            _DEVICE_ID: {
                PAYLOAD_BATTERY_PACKS: [{FIELD_DEVICE_SN: "PACK-1", "inPw": 0}],
            }
        }
    )
    mutable._device_id = _DEVICE_ID  # ruff: ignore[private-member-access]
    mutable._pack_index = 1  # ruff: ignore[private-member-access]
    mutable._pack_sn = "PACK-1"  # ruff: ignore[private-member-access]
    mutable._pack_key = "battery_pack_pack_1"  # ruff: ignore[private-member-access]
    mutable.entity_description = next(
        item
        for item in BATTERY_PACK_SENSOR_DESCRIPTIONS
        if item.key == "cell_temperature"
    )
    mutable._cached_native_value = None  # ruff: ignore[private-member-access]
    mutable._cached_attrs = {}  # ruff: ignore[private-member-access]
    mutable._restored_lifetime_value = 23.9  # ruff: ignore[private-member-access]

    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value is None
    assert "value_restored" not in mutable._cached_attrs  # ruff: ignore[private-member-access]

    mutable.coordinator.data[_DEVICE_ID][PAYLOAD_BATTERY_PACKS][0]["cellTemp"] = 251
    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value == pytest.approx(25.1)
    assert "value_restored" not in mutable._cached_attrs  # ruff: ignore[private-member-access]


def test_smart_meter_lifetime_restore_is_replaced_by_real_transport_value() -> None:
    """A CT lifetime total survives a gap and yields to the next real frame."""
    description = next(
        item
        for item in SMART_METER_SENSOR_DESCRIPTIONS
        if item.key == "lifetime_import_energy"
    )
    sensor = JackerySmartMeterSensor(
        cast("Any", SimpleNamespace(data={_DEVICE_ID: {PAYLOAD_CT_METER: {}}})),
        _DEVICE_ID,
        description,
    )
    mutable = cast("Any", sensor)
    mutable._restored_lifetime_value = 77.92  # ruff: ignore[private-member-access]

    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value == pytest.approx(77.92)
    assert mutable._cached_attrs["value_restored"] is True  # ruff: ignore[private-member-access]

    mutable.coordinator.data[_DEVICE_ID][PAYLOAD_CT_METER] = {
        FIELD_CT_TOTAL_PHASE_ENERGY: 78_000,
    }
    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value == pytest.approx(78.0)
    assert "value_restored" not in mutable._cached_attrs  # ruff: ignore[private-member-access]


def test_smart_plug_lifetime_restore_is_replaced_by_real_transport_value() -> None:
    """A plug total survives a gap and yields to the next real PlugSub frame."""
    sensor = JackerySmartPlugSensor.__new__(JackerySmartPlugSensor)
    mutable = cast("Any", sensor)
    mutable.coordinator = SimpleNamespace(data={_DEVICE_ID: {PAYLOAD_SMART_PLUGS: []}})
    mutable._device_id = _DEVICE_ID  # ruff: ignore[private-member-access]
    mutable._plug_index = 1  # ruff: ignore[private-member-access]
    mutable._plug_sn = "PLUG-1"  # ruff: ignore[private-member-access]
    mutable._plug_key = "smart_plug_plug_1"  # ruff: ignore[private-member-access]
    mutable.entity_description = next(
        item for item in SMART_PLUG_SENSOR_DESCRIPTIONS if item.key == "total_energy"
    )
    mutable._reset_period = mutable.entity_description.reset_period  # ruff: ignore[private-member-access]
    mutable._cached_native_value = None  # ruff: ignore[private-member-access]
    mutable._cached_attrs = {}  # ruff: ignore[private-member-access]
    mutable._restored_lifetime_value = 12.5  # ruff: ignore[private-member-access]

    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value == pytest.approx(12.5)

    mutable.coordinator.data[_DEVICE_ID][PAYLOAD_SMART_PLUGS] = [
        {FIELD_DEVICE_SN: "PLUG-1", FIELD_TOTAL_ENERGY: 12.6},
    ]
    sensor._refresh_cache()  # ruff: ignore[private-member-access]
    assert sensor.native_value == pytest.approx(12.6)
    assert "value_restored" not in mutable._cached_attrs  # ruff: ignore[private-member-access]


def test_restored_value_never_uses_the_ha_reserved_attribute() -> None:
    """Never mark a restored value with HA's reserved ``restored`` attribute.

    Live 2026-09-28: the frontend showed a restored pack value as "no
    longer provided by jackery_solarvault" — ``restored`` is HA's marker for
    orphaned registry placeholders (ATTR_RESTORED).
    """
    sensor = JackeryBatteryPackSensor.__new__(JackeryBatteryPackSensor)
    mutable = cast("Any", sensor)
    mutable.coordinator = SimpleNamespace(
        data={_DEVICE_ID: {PAYLOAD_BATTERY_PACKS: [{FIELD_DEVICE_SN: "PACK-1"}]}}
    )
    mutable._device_id = _DEVICE_ID  # ruff: ignore[private-member-access]
    mutable._pack_index = 1  # ruff: ignore[private-member-access]
    mutable._pack_sn = "PACK-1"  # ruff: ignore[private-member-access]
    mutable._pack_key = "battery_pack_pack_1"  # ruff: ignore[private-member-access]
    mutable.entity_description = next(
        item for item in BATTERY_PACK_SENSOR_DESCRIPTIONS if item.key == "charge_power"
    )
    mutable._cached_native_value = None  # ruff: ignore[private-member-access]
    mutable._cached_attrs = {}  # ruff: ignore[private-member-access]
    mutable._restored_lifetime_value = 16.7  # ruff: ignore[private-member-access]

    sensor._refresh_cache()  # ruff: ignore[private-member-access]

    assert sensor.native_value == pytest.approx(16.7)
    assert ATTR_RESTORED not in mutable._cached_attrs  # ruff: ignore[private-member-access]
    assert mutable._cached_attrs["value_restored"] is True  # ruff: ignore[private-member-access]
