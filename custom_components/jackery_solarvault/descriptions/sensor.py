"""Sensor descriptions for Jackery SolarVault integration.

All descriptions follow HA-standard ``SensorEntityDescription`` with
``value_fn(entity) -> StateType``.
"""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from math import isfinite
from typing import TYPE_CHECKING, Any, Literal, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    CURRENCY_EURO,
    MAX_LENGTH_STATE_STATE,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfMass,
    UnitOfPower,
    UnitOfReactivePower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.helpers.typing import UNDEFINED

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.helpers.typing import StateType, UndefinedType

    from ..entity import JackeryEntity
    from ..sensor import (
        JackeryBatteryPackSensor,
        JackeryBreakerSensor,
        JackeryMeterHeadSensor,
        JackerySavingsDetailSensor,
        JackerySensor as JackerySensorEntity,
        JackerySmartMeterSensor,
        JackerySmartPlugSensor,
        JackeryStatSensor,
        JackerySubdeviceAlarmSensor,
    )

from itertools import starmap

from ..const import (
    APP_DEVICE_STAT_AC_TO_BATTERY,
    APP_DEVICE_STAT_AC_TO_ONGRID,
    APP_DEVICE_STAT_BATTERY_CHARGE,
    APP_DEVICE_STAT_BATTERY_DISCHARGE,
    APP_DEVICE_STAT_BATTERY_TO_AC,
    APP_DEVICE_STAT_BATTERY_TO_GRID,
    APP_DEVICE_STAT_ONGRID_TO_AC_LOAD,
    APP_DEVICE_STAT_ONGRID_TO_BATTERY,
    APP_DEVICE_STAT_PV_TO_AC,
    APP_DEVICE_STAT_PV_TO_BATTERY,
    APP_DEVICE_STAT_PV_TO_ONGRID,
    APP_SECTION_BATTERY_STAT,
    APP_SECTION_BATTERY_TRENDS,
    APP_SECTION_CT_STAT,
    APP_SECTION_EPS_STAT,
    APP_SECTION_HOME_STAT,
    APP_SECTION_HOME_TRENDS,
    APP_SECTION_PV_STAT,
    APP_SECTION_PV_TRENDS,
    APP_SECTION_SYMMETRY_STAT,
    APP_SECTION_TODAY_ENERGY,
    APP_STAT_PV1_ENERGY,
    APP_STAT_PV2_ENERGY,
    APP_STAT_PV3_ENERGY,
    APP_STAT_PV4_ENERGY,
    APP_STAT_TODAY_BATTERY_CHARGE,
    APP_STAT_TODAY_BATTERY_DISCHARGE,
    APP_STAT_TODAY_BATTERY_ENERGY,
    APP_STAT_TODAY_GRID_IMPORT_ENERGY,
    APP_STAT_TODAY_HOME_LOAD_ENERGY,
    APP_STAT_TODAY_LOAD,
    APP_STAT_TODAY_SOLAR_ENERGY,
    APP_STAT_TOTAL_CARBON,
    APP_STAT_TOTAL_CHARGE,
    APP_STAT_TOTAL_CT_INPUT_ENERGY,
    APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
    APP_STAT_TOTAL_DISCHARGE,
    APP_STAT_TOTAL_GENERATION,
    APP_STAT_TOTAL_HOME_ENERGY,
    APP_STAT_TOTAL_IN_EPS_ENERGY,
    APP_STAT_TOTAL_IN_GRID_ENERGY,
    APP_STAT_TOTAL_OUT_EPS_ENERGY,
    APP_STAT_TOTAL_OUT_GRID_ENERGY,
    APP_STAT_TOTAL_REVENUE,
    APP_STAT_TOTAL_SOLAR_ENERGY,
    APP_STAT_TOTAL_SOLAR_REVENUE,
    APP_STAT_UNIT,
    APP_UNIT_KWH,
    BOX_FAULT_FIELDS,
    CT_NEGATIVE_PHASE_POWER_FIELDS,
    CT_POSITIVE_PHASE_POWER_FIELDS,
    CT_THIRD_PV_POWER_PAIRS,
    CT_TOTAL_POWER_PAIR,
    DATE_TYPE_DAY,
    DATE_TYPE_MONTH,
    DATE_TYPE_WEEK,
    DATE_TYPE_YEAR,
    DEFAULT_NULL_SEMANTICS,
    DEFAULT_STORM_WARNING_MINUTES,
    FIELD_ABILITY,
    FIELD_ACCD,
    FIELD_ACDT,
    FIELD_ACIP,
    FIELD_ACMODE,
    FIELD_ACOHZ,
    FIELD_ACOV,
    FIELD_ACOV1,
    FIELD_ACPS,
    FIELD_ACPSP,
    FIELD_ACPSS,
    FIELD_ALARM_ID,
    FIELD_ALERT_COUNT,
    FIELD_AST,
    FIELD_AUTO_STANDBY,
    FIELD_BATTERY_SOURCES,
    FIELD_BATTERY_USAGE,
    FIELD_BAT_IN_PW,
    FIELD_BAT_NUM,
    FIELD_BAT_OUT_PW,
    FIELD_BAT_SOC,
    FIELD_BAT_STATE,
    FIELD_BC,
    FIELD_BLE_BOX_HOUSE_POWER,
    FIELD_BLE_BOX_MAINS_POWER,
    FIELD_BLE_PORTABLE_INPUT_POWER,
    FIELD_BLE_PORTABLE_OUTPUT_POWER,
    FIELD_BLS,
    FIELD_BOX,
    FIELD_BOX_AUTO_BACKUP_RESERVE,
    FIELD_BOX_BACKUP_EFFECTIVE_PERIOD,
    FIELD_BOX_CIRCUIT_RESERVE_THRESHOLD,
    FIELD_BOX_SCHEDULED_BACKUP_RESERVE,
    FIELD_BOX_SELF_USE_BACKUP_RESERVE,
    FIELD_BPC,
    FIELD_BT,
    FIELD_CELL_TEMP,
    FIELD_CHARGE_PLAN_PW,
    FIELD_CHARGING_ENERGY,
    FIELD_CIP,
    FIELD_CL,
    FIELD_COMM_MODE,
    FIELD_COMM_STATE,
    FIELD_COP,
    FIELD_CS,
    FIELD_CSC,
    FIELD_CSL,
    FIELD_CST,
    FIELD_CT_APPARENT_POWER,
    FIELD_CT_APPARENT_POWER1,
    FIELD_CT_APPARENT_POWER2,
    FIELD_CT_APPARENT_POWER3,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_CURRENT1,
    FIELD_CT_CURRENT2,
    FIELD_CT_CURRENT3,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_FREQUENCY,
    FIELD_CT_FUN_FORM,
    FIELD_CT_POWER,
    FIELD_CT_POWER1,
    FIELD_CT_POWER2,
    FIELD_CT_POWER3,
    FIELD_CT_POWER_FACTOR,
    FIELD_CT_POWER_FACTOR1,
    FIELD_CT_POWER_FACTOR2,
    FIELD_CT_POWER_FACTOR3,
    FIELD_CT_REACTIVE_POWER,
    FIELD_CT_REACTIVE_POWER1,
    FIELD_CT_REACTIVE_POWER2,
    FIELD_CT_REACTIVE_POWER3,
    FIELD_CT_STAT,
    FIELD_CT_STATE,
    FIELD_CT_TEMPERATURE_C,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_VOLT,
    FIELD_CT_VOLT1,
    FIELD_CT_VOLT2,
    FIELD_CT_VOLT3,
    FIELD_DEFAULT_PW,
    FIELD_DEVICE_ID,
    FIELD_DEVICE_OFFLINE_TIME,
    FIELD_DEVICE_ONLINE_TIME,
    FIELD_DEVICE_SN,
    FIELD_DHG_RECALL,
    FIELD_DISCHARGING_ENERGY,
    FIELD_DL,
    FIELD_DT,
    FIELD_DYNAMIC_OR_SINGLE,
    FIELD_EC,
    FIELD_EIP,
    FIELD_EMAC,
    FIELD_END_TS,
    FIELD_ENERGY_PLAN_PW,
    FIELD_ETH_PORT,
    FIELD_F,
    FIELD_FOLLOW_METER,
    FIELD_FUNC_ENABLE,
    FIELD_GRID_IN_PW,
    FIELD_GRID_OUT_PW,
    FIELD_GRID_STAT,
    FIELD_GRID_STATE,
    FIELD_GRID_STATE_ALT,
    FIELD_HOME_SOURCES,
    FIELD_IAC,
    FIELD_IACPW,
    FIELD_IDC,
    FIELD_IN_EGY,
    FIELD_IN_GRID_SIDE_PW,
    FIELD_IN_ONGRID_PW,
    FIELD_IN_PW,
    FIELD_IP,
    FIELD_IPAL_PW,
    FIELD_IS_CONTRACT_AUTH,
    FIELD_IS_FIRMWARE_UPGRADE,
    FIELD_IS_FOLLOW_METER_PW,
    FIELD_IS_PACK_CONNECT,
    FIELD_IT,
    FIELD_LM,
    FIELD_MAC,
    FIELD_MANUAL,
    FIELD_MAX_GRID_STD_PW,
    FIELD_MAX_INV_STD_PW,
    FIELD_MAX_IOT_NUM,
    FIELD_MAX_OUT_PW,
    FIELD_MAX_SYS_IN_PW,
    FIELD_MAX_SYS_OUT_PW,
    FIELD_MINS_INTERVAL,
    FIELD_NEXTDAY_HIGH,
    FIELD_NEXTDAY_LOW,
    FIELD_OAC1_NAME,
    FIELD_OAC2,
    FIELD_OAC2_NAME,
    FIELD_OACL1,
    FIELD_OACL1_PW,
    FIELD_OACL2,
    FIELD_OACL2_PW,
    FIELD_OACPW,
    FIELD_OACT,
    FIELD_OACT1,
    FIELD_OACT2,
    FIELD_ODCC,
    FIELD_ODCCT,
    FIELD_ODCT,
    FIELD_ODCU,
    FIELD_ODCUT,
    FIELD_ODC_PORT,
    FIELD_OFF_GRID_AUTO_OFF_TIME,
    FIELD_OFF_GRID_DOWN,
    FIELD_OFF_GRID_DOWN_TIME,
    FIELD_OFF_GRID_TIME,
    FIELD_ONGRID_STAT,
    FIELD_ON_GRID_STAT,
    FIELD_OP,
    FIELD_OPAL_PW,
    FIELD_OT,
    FIELD_OTHER_LOAD_PW,
    FIELD_OUT_EGY,
    FIELD_OUT_GRID_SIDE_PW,
    FIELD_OUT_ONGRID_PW,
    FIELD_OUT_PW,
    FIELD_PAL,
    FIELD_PC,
    FIELD_PM,
    FIELD_PMB,
    FIELD_PR,
    FIELD_PRICE_COMPANY_NAME,
    FIELD_PSS,
    FIELD_PV1,
    FIELD_PV2,
    FIELD_PV3,
    FIELD_PV4,
    FIELD_PV_MAX_CHG_POWER,
    FIELD_PV_PW,
    FIELD_PV_SOURCES,
    FIELD_PV_USAGE,
    FIELD_RB,
    FIELD_REBOOT,
    FIELD_SFC,
    FIELD_SINGLE_PRICE,
    FIELD_SLTB,
    FIELD_SOC,
    FIELD_SOCKET_LAST_UPDATE_TS,
    FIELD_SOCKET_PRIORITY,
    FIELD_SOCKET_SWITCH_CYCLE,
    FIELD_SOC_CHARGE_LIMIT,
    FIELD_SOC_CHG_LIMIT,
    FIELD_SOC_DISCHARGE_LIMIT,
    FIELD_SOC_DISCHG_LIMIT,
    FIELD_SOC_FORCE_CHG,
    FIELD_SPH,
    FIELD_SPH_PC,
    FIELD_SRL,
    FIELD_SS,
    FIELD_STACK_IN_PW,
    FIELD_STACK_OUT_PW,
    FIELD_STANDBY_PW,
    FIELD_START_TS,
    FIELD_STAT,
    FIELD_STORM,
    FIELD_SW_EPS_IN_PW,
    FIELD_SW_EPS_OUT_PW,
    FIELD_SW_EPS_STATE,
    FIELD_SYS_TOTAL_PV_PW,
    FIELD_TA,
    FIELD_TEMP_UNIT,
    FIELD_TODAY_ENERGY,
    FIELD_TODAY_HIGH,
    FIELD_TODAY_LOW,
    FIELD_TOTAL_ENERGY,
    FIELD_TOTAL_N,
    FIELD_TOTAL_P,
    FIELD_TP,
    FIELD_TT,
    FIELD_UPDATE_STATUS,
    FIELD_UPS,
    FIELD_USBA1,
    FIELD_USBA2,
    FIELD_USBA3,
    FIELD_USBC1,
    FIELD_USBC2,
    FIELD_USBC3,
    FIELD_VERSION,
    FIELD_WIP,
    FIELD_WNAME,
    FIELD_WORK_MODEL,
    FIELD_WPC,
    FIELD_WPS,
    FIELD_WSIG,
    FIELD_WSS,
    JACKERY_LIVE_ENERGY_UNITS_PER_KWH,
    PAYLOAD_AIEMS_ENERGY_PREDICTION,
    PAYLOAD_AIEMS_MODE_STATUS,
    PAYLOAD_BATTERY_TRENDS,
    PAYLOAD_CT_METER,
    PAYLOAD_DEVICE_ALERT,
    PAYLOAD_DEVICE_STATISTIC,
    PAYLOAD_DYNAMIC_PRICE,
    PAYLOAD_ELECTRICITY_STRATEGY,
    PAYLOAD_HOME_TRENDS,
    PAYLOAD_LOCAL_DAILY_ENERGY,
    PAYLOAD_PORTABLE_CT_STATISTICS,
    PAYLOAD_PRICE,
    PAYLOAD_PROPERTIES,
    PAYLOAD_PV_TRENDS,
    PAYLOAD_SMART_MODE,
    PAYLOAD_SMART_SCHEDULE,
    PAYLOAD_STATISTIC,
    PAYLOAD_TASK_PLAN,
    PAYLOAD_TOU_SCHEDULE,
    PAYLOAD_WEATHER_PLAN,
    PAYLOAD_WIFI_LIST,
    SAVINGS_PRICE_PRECISION,
)
from ..entity import ALL_LIVE_DATA_SOURCES, HTTP_DATA_SOURCES, LAYER5_DATA_SOURCES
from ..util import (
    accessory_ip_address,
    calculated_smart_meter_power,
    directional_power_value,
    effective_period_total_value,
    jackery_inverter_ac_input_power,
    jackery_inverter_ac_output_power,
    safe_float,
    safe_int,
)

# ---------------------------------------------------------------------------
# Helper functions used by value_fns
# ---------------------------------------------------------------------------


_MAX_SHARE_PERCENT = 100


def _state_value(value: object) -> StateType:
    """Return only scalar values accepted by Home Assistant's state machine."""
    return value if value is None or isinstance(value, (str, int, float)) else None


def _identity(x: object) -> StateType:
    return _state_value(x)


def _firmware_update_availability(value: object) -> str | None:
    if value is True or value in {1, "1", "true", "True"}:
        return "available"
    if value is False or value in {0, "0", "false", "False"}:
        return "not_available"
    return None


def _div(divisor: float) -> Callable[[object], float | None]:
    def _f(v: object) -> float | None:
        if not isinstance(v, (int, float, str)):
            return None
        parsed = safe_float(v)
        return parsed / divisor if parsed is not None else None

    return _f


def _flag_int(v: object) -> int | None:
    return int(v) if isinstance(v, bool) else safe_int(v)


def safe_bool(v: object) -> bool | None:
    """Convert a value to bool safely."""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.lower() in {"1", "true", "yes", "on"}
    return None


def first_nonblank_int(v: object) -> int | None:
    """Get the first non-blank int from a value."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            return int(float(s))
        except (TypeError, ValueError) as _ignored:
            return None
    return None


def property_data_sources(*fields: str, layer5_proven: bool = False) -> tuple[str, ...]:
    """Return the canonical source family for property-model fields."""
    return ALL_LIVE_DATA_SOURCES if layer5_proven and fields else HTTP_DATA_SOURCES


def _get_prop(entity: JackeryEntity, key: str) -> StateType:
    """Get property from merged properties."""
    props = entity.merged_properties or {}
    return _state_value(props.get(key))


def _battery_count_for_family(entity: JackeryEntity) -> StateType:
    """Read the count field belonging to the current App device family."""
    family = entity.coordinator.device_family(entity.device_id)
    if family not in {"home", "box"}:
        return None
    if not entity.coordinator.property_fields_match_family(
        entity.device_id, (FIELD_BAT_NUM,)
    ):
        return None
    return _get_prop(entity, FIELD_BAT_NUM)


def _get_fresh_ble_or_app_power(
    entity: JackeryEntity, ble_field: str, app_field: str
) -> StateType:
    """Prefer the BLE value while present; never substitute a stale BLE value."""
    if ble_field in (entity.merged_properties or {}):
        return _first_non_none_state(
            entity.coordinator.fresh_ble_power(entity.device_id, ble_field),
            entity.coordinator.fresh_app_power(entity.device_id, app_field),
        )
    return _get_prop(entity, app_field)


def _get_payload_section(
    entity: JackeryEntity,
    section: str,
    key: str,
) -> StateType:
    """Get value from a payload section."""
    return _state_value(entity.payload_section_for_sources(section).get(key))


def _get_ct_meter(entity: JackeryEntity) -> dict[str, Any]:
    """Get CT meter payload from entity."""
    return entity.payload.get(PAYLOAD_CT_METER) or {}


def _smart_meter_value_fn(
    entity: JackeryEntity, description: JackerySmartMeterSensorDescription
) -> StateType:
    """Get smart meter value from CT meter payload using description logic."""
    ct = _get_ct_meter(entity)
    if description.key == "ip_address":
        return accessory_ip_address(ct)
    # Inline the logic from _smart_meter_description_value to avoid circular import
    raw = None
    if description.calculation:
        raw = calculated_smart_meter_power(ct, description.calculation)
    if raw is None and (description.aliases or description.negative_aliases):
        raw = directional_power_value(
            ct,
            description.aliases,
            description.negative_aliases,
        )
    if raw is None and (description.sum_fields or description.negative_sum_fields):
        raw = directional_power_value(
            ct,
            description.sum_fields,
            description.negative_sum_fields,
        )
    if raw is None:
        raw = ct.get(description.field)
    if raw is None:
        for fallback in description.fallback_fields:
            raw = ct.get(fallback)
            if raw is not None:
                break
    if raw is None:
        return None
    value = description.transform(raw)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    result = round(value, 2) if isinstance(value, float) else value
    return _state_value(result)


def _get_payload_http_prop(entity: JackeryEntity, key: str) -> StateType:
    """Get property from HTTP properties payload section."""
    payload = entity.payload.get("http_properties")
    if isinstance(payload, dict):
        return _state_value(payload.get(key))
    return None


def _get_first_list_count(
    entity: JackeryEntity, section: str, *keys: str
) -> int | None:
    """Get count of first list in payload section."""
    payload = entity.payload.get(section)
    if not isinstance(payload, dict):
        return None
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return len(value)
    return None


def _portable_wifi_names(payload: dict[str, Any]) -> list[str] | None:
    """Return only a valid Portable Wi-Fi-list response."""
    section = payload.get(PAYLOAD_WIFI_LIST)
    names = section.get(FIELD_F) if isinstance(section, dict) else None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return None
    return list(names)


def _portable_wifi_count(entity: JackerySensorEntity) -> int | None:
    names = _portable_wifi_names(entity.payload)
    return len(names) if names is not None else None


def _portable_ground_serial(entity: JackerySensorEntity) -> str | None:
    serial = _get_prop(entity, "grdAccSn")
    return serial.strip() or None if isinstance(serial, str) else None


def _task_plan_value(task_plan: dict[str, Any], *keys: str) -> StateType:
    """Get value from task plan trying multiple keys."""
    for key in keys:
        if key in task_plan:
            return _state_value(task_plan[key])
    return None


def _first_non_none[T](*values: T | None) -> T | None:
    """Return the first value that is present, preserving false and zero."""
    return next((value for value in values if value is not None), None)


def _first_non_none_state(*values: StateType) -> StateType:
    """Return the first ``StateType`` value that is present, preserving zero.

    Concretely typed (rather than the generic ``_first_non_none``) so it can be
    used inline in a ``value_fn`` lambda without confusing mypy's inference
    over the ``str | int | float | None`` union.
    """
    return next((value for value in values if value is not None), None)


def _storm_minutes_from_plan(weather_plan: dict[str, Any]) -> int | None:
    """Extract storm warning minutes from weather-plan root or row variants."""
    for key in (FIELD_WPC, FIELD_MINS_INTERVAL):
        value = safe_int(weather_plan.get(key))
        if value is not None and value >= 0:
            return value

    storm = weather_plan.get(FIELD_STORM)
    if isinstance(storm, list):
        for row in storm:
            if not isinstance(row, dict):
                continue
            for key in (FIELD_WPC, FIELD_MINS_INTERVAL):
                value = safe_int(row.get(key))
                if value is not None and value >= 0:
                    return value
        return DEFAULT_STORM_WARNING_MINUTES if storm else 0
    return None


def _storm_minutes_fallback(
    props: dict[str, Any],
    weather_plan: dict[str, Any],
    task_plan: dict[str, Any],
) -> int | None:
    """Derive warning minutes when only the enabled state is available."""
    enabled = _first_non_none(
        props.get(FIELD_WPS),
        weather_plan.get(FIELD_WPS),
        _task_plan_value(task_plan, FIELD_WPS),
    )
    if enabled is not None:
        value = safe_int(enabled)
        if value is None:
            return None
        return DEFAULT_STORM_WARNING_MINUTES if value else 0

    storm = weather_plan.get(FIELD_STORM)
    if isinstance(storm, list):
        return DEFAULT_STORM_WARNING_MINUTES if storm else 0
    return None


def _storm_warning_enabled_value(entity: JackeryEntity) -> int | None:
    """Read the enabled marker without treating zero as missing."""
    payload = entity.payload or {}
    weather_plan = payload.get(PAYLOAD_WEATHER_PLAN) or {}
    task_plan = payload.get(PAYLOAD_TASK_PLAN) or {}
    return _first_non_none(
        _flag_int(_get_prop(entity, FIELD_WPS)),
        _flag_int(weather_plan.get(FIELD_WPS)),
        _flag_int(_task_plan_value(task_plan, FIELD_WPS)),
    )


def _storm_warning_minutes_value(entity: JackeryEntity) -> int | None:
    """Read warning minutes across migrated payload variants, preserving zero."""
    payload = entity.payload or {}
    weather_plan = payload.get(PAYLOAD_WEATHER_PLAN) or {}
    task_plan = payload.get(PAYLOAD_TASK_PLAN) or {}
    return _first_non_none(
        safe_int(_get_prop_any(entity, FIELD_WPC, FIELD_MINS_INTERVAL)),
        _storm_minutes_from_plan(weather_plan),
        safe_int(_task_plan_value(task_plan, FIELD_WPC, FIELD_MINS_INTERVAL)),
        _storm_minutes_fallback(
            payload.get(PAYLOAD_PROPERTIES) or {},
            weather_plan,
            task_plan,
        ),
    )


def _storm_display_rows(entity: JackeryEntity) -> list[Any] | None:
    """Select only the weather rows owned by the current device family."""
    family = entity.coordinator.device_family(entity.device_id)
    is_online = (
        entity.coordinator.device_is_online(entity.device_id)
        if hasattr(entity.coordinator, "device_is_online")
        else getattr(entity, "available", False)
    )
    if family == "box":
        if not entity.coordinator.property_fields_match_family(
            entity.device_id, (FIELD_STORM,)
        ):
            return None
        rows = entity.merged_properties.get(FIELD_STORM)
        if rows is None and is_online:
            return []
    elif family in {"home", "portable"}:
        weather_matches = getattr(
            entity.coordinator, "weather_plan_matches_family", None
        )
        if callable(weather_matches) and not weather_matches(entity.device_id):
            return None
        plan = (entity.payload or {}).get(PAYLOAD_WEATHER_PLAN)
        rows = plan.get(FIELD_STORM) if isinstance(plan, dict) else None
        if rows is None and is_online:
            return []
    else:
        return None
    return rows if isinstance(rows, list) else None


def _storm_plan_display_type(entity: JackeryEntity) -> str | None:
    """Mirror the App's earliest storm-row display when its values are known."""
    rows = _storm_display_rows(entity)
    if rows is None:
        return None
    earliest: tuple[int, int] | None = None
    selected: dict[str, Any] | None = None
    for row in rows:
        if not isinstance(row, dict):
            return None
        start = safe_int(row.get(FIELD_START_TS))
        end = safe_int(row.get(FIELD_END_TS))
        if start is None or end is None:
            return None
        order = (start, end)
        if earliest is None or order < earliest:
            earliest = order
            selected = row
    if selected is None:
        return "no_alert"
    manual = safe_int(selected.get(FIELD_MANUAL))
    if manual is None:
        return None
    return "manual_backup" if manual == 1 else "storm_warning"


def _get_pv_channel_power(
    entity: JackeryEntity,
    channel_key: str,
) -> StateType:
    """Read per-channel PV power from merged properties."""
    props = entity.merged_properties or {}
    channel = props.get(channel_key)
    if not isinstance(channel, dict):
        return None
    return _state_value(channel.get(FIELD_PV_PW))


def _get_prop_any(entity: JackeryEntity, *keys: str) -> StateType:
    """Get first non-None property from merged properties."""
    props = entity.merged_properties or {}
    for key in keys:
        if key in props and props.get(key) is not None:
            return _state_value(props.get(key))
    return None


def _get_prop_or_disconnected(entity: JackeryEntity, key: str) -> StateType:
    """Get property or return disconnected placeholder."""
    props = entity.merged_properties or {}
    value = props.get(key)
    return _state_value(value) if value is not None else "—"


# ---------------------------------------------------------------------------
# Description classes
# ---------------------------------------------------------------------------


def _section_share(
    entity: JackeryEntity, section: str, key: str, part: str
) -> StateType:
    """Return one percentage of an App energy-flow share object (e.g. pvUsage)."""
    shares = entity.payload_section_for_sources(section).get(key)
    # App 2.4.2 SysChartVM consumes each reported share, including explicit zero.
    # A missing split may use matching-period flows; a reported zero is not missing.
    if isinstance(shares, dict):
        # The PV usage chart can report an all-zero placeholder even when
        # complete day flows prove a nonzero split. Keep genuine App shares,
        # including individual zero values, and never borrow a daily split
        # for a different period.
        pv_usage_placeholder = (
            key == FIELD_PV_USAGE
            and (
                section == PAYLOAD_PV_TRENDS
                or section.startswith(f"{PAYLOAD_PV_TRENDS}_")
            )
            and all(name in shares for name in ("home", "battery", "ac"))
            and all(
                (value := safe_float(shares[name])) is not None
                and isfinite(value)
                and value == 0
                for name in ("home", "battery", "ac")
            )
        )
        if not pv_usage_placeholder:
            requested_value = safe_float(shares.get(part))
            if (
                requested_value is None
                or not 0 <= requested_value <= _MAX_SHARE_PERCENT
            ):
                return None
            return requested_value
    base_section = section
    period = section.rsplit("_", 1)[-1]
    if period in {DATE_TYPE_WEEK, DATE_TYPE_MONTH, DATE_TYPE_YEAR}:
        base_section = section.removesuffix(f"_{period}")
    metrics = {
        (PAYLOAD_BATTERY_TRENDS, FIELD_BATTERY_SOURCES): {
            "pv": APP_DEVICE_STAT_PV_TO_BATTERY,
            "home": APP_DEVICE_STAT_ONGRID_TO_BATTERY,
            "ac": APP_DEVICE_STAT_AC_TO_BATTERY,
        },
        (PAYLOAD_BATTERY_TRENDS, FIELD_BATTERY_USAGE): {
            "home": APP_DEVICE_STAT_BATTERY_TO_GRID,
            "ac": APP_DEVICE_STAT_BATTERY_TO_AC,
        },
        (PAYLOAD_PV_TRENDS, FIELD_PV_USAGE): {
            "home": APP_DEVICE_STAT_PV_TO_ONGRID,
            "battery": APP_DEVICE_STAT_PV_TO_BATTERY,
            "ac": APP_DEVICE_STAT_PV_TO_AC,
        },
    }.get((base_section, key))
    if metrics is None or part not in metrics:
        return None
    # Period shares require their own complete HTTP split, never today's deltas.
    if base_section != section:
        prefix = (
            APP_SECTION_BATTERY_STAT
            if base_section == PAYLOAD_BATTERY_TRENDS
            else APP_SECTION_PV_STAT
        )
        flow_section = f"{prefix}_{period}"
        source = entity.payload_section_for_sources(flow_section)
        if str(source.get(APP_STAT_UNIT) or "").lower() != APP_UNIT_KWH:
            return None
    else:
        flow_section = PAYLOAD_LOCAL_DAILY_ENERGY
        source = entity.payload_section_for_sources(flow_section)
    flows: dict[str, float] = {}
    for name, metric in metrics.items():
        delta = (
            effective_period_total_value(source, flow_section, metric)
            if base_section != section
            else safe_float(source.get(metric))
        )
        if delta is None or not isfinite(delta) or delta < 0:
            return None
        flows[name] = delta
    total = sum(flows.values())
    return (
        round(100 * (flows[part] / total), 2) if total > 0 and isfinite(total) else None
    )


def _device_meta_timestamp(entity: JackeryEntity, key: str) -> datetime | None:
    """Return an epoch-milliseconds device-meta field as an aware UTC datetime."""
    millis = safe_float(entity.device_meta.get(key))
    if millis is None or not isfinite(millis) or millis <= 0:
        return None
    try:
        return datetime.fromtimestamp(millis / 1000, UTC)
    except (OverflowError, ValueError, OSError) as _ignored:
        return None


def _default_sensor_value(entity: JackerySensorEntity) -> StateType:
    """Evaluate the historical getter/transform contract for compatibility."""
    description = entity.entity_description
    getter = description.getter
    if getter is None:
        return None
    raw = getter(entity.merged_properties or {})
    if raw is None:
        for fallback in description.fallbacks:
            raw = fallback(entity._payload)  # ruff:ignore[private-member-access]  # legacy fallback contract receives the complete device payload
            if raw is not None:
                break
    value = description.transform(raw)
    if description.value_map is not None:
        try:
            return cast("StateType", description.value_map.get(value, value))
        except TypeError:
            return cast("StateType", value)
    return cast("StateType", value)


def _main_battery_observed_energy(  # ruff: ignore[too-many-locals]
    entity: JackerySensorEntity, direction: str
) -> float | None:
    """Read only an explicitly partial, own-power-derived Recorder estimate."""
    payload = getattr(entity, "_payload", None)
    section = (
        payload.get("main_battery_observed_energy")
        if isinstance(payload, dict)
        else None
    )
    row = section.get(direction) if isinstance(section, dict) else None
    expected_metric = {
        "charge": "battery_charge_power",
        "discharge": "battery_discharge_power",
    }.get(direction)
    if not isinstance(row, dict) or expected_metric is None:
        return None
    value = row.get("value")
    seconds = row.get("observed_seconds")
    entity_id = row.get("source_entity_id")
    coordinator = getattr(entity, "coordinator", None)
    device_id = getattr(entity, "_device_id", None)
    resolve_serial = getattr(coordinator, "_resolve_device_sn", None)
    current_serial = resolve_serial(device_id) if callable(resolve_serial) else None
    owner_serial = row.get("owner_serial")
    parent_epochs = getattr(coordinator, "_http_parent_identity_epochs", {})
    binding_epochs = getattr(coordinator, "_system_binding_epochs", {})
    if (
        row.get("source") != "recorder_own_main_power"  # ruff: ignore[too-many-boolean-expressions]
        or row.get("source_metric") != expected_metric
        or row.get("partial") is not True
        or str(row.get("unit", "")).strip().casefold() != "kwh"
        or isinstance(value, bool)
        or not isinstance(value, int | float)
        or not isfinite(value)
        or value < 0
        or isinstance(seconds, bool)
        or not isinstance(seconds, int | float)
        or not isfinite(seconds)
        or seconds <= 0
        or not isinstance(entity_id, str)
        or not entity_id.startswith("sensor.")
        or not isinstance(owner_serial, str)
        or not owner_serial.strip()
        or not isinstance(current_serial, str)
        or owner_serial.strip().casefold() != current_serial.strip().casefold()
        or not isinstance(parent_epochs, dict)
        or not isinstance(binding_epochs, dict)
        or type(row.get("owner_parent_epoch")) is not int
        or type(row.get("owner_binding_epoch")) is not int
        or row["owner_parent_epoch"] != parent_epochs.get(device_id, 0)
        or row["owner_binding_epoch"] != binding_epochs.get(device_id, 0)
    ):
        return None
    try:
        start = datetime.fromisoformat(row["observed_since"])
        end = datetime.fromisoformat(row["observed_until"])
        if start.utcoffset() is None or end.utcoffset() is None:
            return None
        duration = end.timestamp() - start.timestamp()
    except (KeyError, TypeError, ValueError, OverflowError, OSError) as _ignored:
        return None
    if duration <= 0 or seconds > duration + 0.001:
        return None
    return float(value)


@dataclass(frozen=True, kw_only=True)
class _JackerySensorEntityDescription(SensorEntityDescription):
    """Apply integration-wide entity-registry defaults to sensor metadata."""

    # HA generates these inherited fields dynamically; declare their exact
    # public types for our dataclass constructor and replacement operations.
    key: str
    translation_key: str | None = None
    name: str | UndefinedType | None = UNDEFINED
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = None
    native_unit_of_measurement: str | None = None
    options: list[str] | None = None
    entity_category: EntityCategory | None = None
    icon: str | None = None
    entity_registry_enabled_default: bool = True

    def __post_init__(self) -> None:
        """Disable diagnostic entities until a user explicitly enables them."""
        if self.entity_category is EntityCategory.DIAGNOSTIC:
            object.__setattr__(self, "entity_registry_enabled_default", False)


@dataclass(frozen=True, kw_only=True)
class JackerySensorDescription(_JackerySensorEntityDescription):
    """Sensor description supporting entity value_fn and legacy raw getters."""

    value_fn: Callable[[JackerySensorEntity], StateType | datetime] = (
        _default_sensor_value
    )
    getter: Callable[[dict[str, Any]], Any] | None = None
    transform: Callable[[Any], Any] = _identity
    fallbacks: tuple[Callable[[dict[str, Any]], Any], ...] = ()
    value_map: dict[int, str] | None = None
    smali_field: str | None = None
    app_fields: tuple[str, ...] = ()
    family_fields: tuple[str, ...] = ()
    data_sources: tuple[str, ...] = ()
    device_registry_role: str = "head"
    null_semantics: str = DEFAULT_NULL_SEMANTICS
    recorder_allowed: bool = True
    ha_derived: bool = False
    reset_period: Literal["day", "week", "month", "year"] | None = None

    def __post_init__(self) -> None:
        """Resolve getter fields, App fields, and their proven source family."""
        super().__post_init__()
        getter_fields = tuple(getattr(self.getter, "app_fields", ()))
        app_fields = self.app_fields or getter_fields
        if not app_fields and self.smali_field:
            app_fields = (self.smali_field,)
        object.__setattr__(self, "app_fields", app_fields)
        if self.getter is None:
            fields = app_fields

            def _get(properties: dict[str, Any]) -> StateType:
                for field_name in fields:
                    value = properties.get(field_name)
                    if value is not None:
                        return _state_value(value)
                return None

            object.__setattr__(self, "getter", _get)
        if not self.data_sources:
            object.__setattr__(
                self,
                "data_sources",
                property_data_sources(
                    *app_fields,
                    layer5_proven=bool(
                        getattr(self.getter, "layer5_data_source", False)
                    ),
                ),
            )


def _default_stat_value(entity: JackeryStatSensor) -> StateType:
    """Evaluate the historical statistic section/key contract."""
    description = entity.entity_description
    payload = entity.payload or {}
    source = payload.get(description.section)
    raw = source.get(description.stat_key) if isinstance(source, dict) else None
    if raw is None:
        for section, stat_key in description.fallback_sources:
            fallback = payload.get(section)
            if isinstance(fallback, dict) and fallback.get(stat_key) is not None:
                raw = fallback.get(stat_key)
                break
    return cast("StateType", description.transform(raw))


@dataclass(frozen=True, kw_only=True)
class JackeryStatSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for statistics with value_fn."""

    value_fn: Callable[[JackeryStatSensor], StateType] = _default_stat_value
    stat_key: str
    section: str = PAYLOAD_STATISTIC
    fallback_sources: tuple[tuple[str, str], ...] = ()
    reset_period: Literal["day", "week", "month", "year"] | None = None
    data_sources: tuple[str, ...] = HTTP_DATA_SOURCES
    device_registry_role: str = "head"
    transform: Callable[[Any], Any] = _identity


@dataclass(frozen=True, kw_only=True)
class JackeryBatteryPackSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for battery pack entries."""

    value_fn: Callable[[JackeryBatteryPackSensor], StateType]
    field: str
    transform: Callable[[Any], Any] = _identity
    data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES
    reset_period: Literal["day", "week", "month", "year"] | None = None


@dataclass(frozen=True, kw_only=True)
class JackerySmartPlugSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for smart plug entries."""

    value_fn: Callable[[JackerySmartPlugSensor], StateType]
    field: str
    transform: Callable[[Any], Any] = _identity
    reset_period: Literal["day", "week", "month", "year"] | None = None
    data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES


@dataclass(frozen=True, kw_only=True)
class JackeryMeterHeadSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for meter head entries."""

    value_fn: Callable[[JackeryMeterHeadSensor], StateType]
    field: str
    transform: Callable[[Any], Any] = _identity
    data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES
    reset_period: Literal["day", "week", "month", "year"] | None = None


@dataclass(frozen=True, kw_only=True)
class JackerySmartMeterSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for CT / smart-meter payloads."""

    value_fn: Callable[[JackerySmartMeterSensor], StateType]
    field: str
    calculation: str | None = None
    aliases: tuple[str, ...] = ()
    negative_aliases: tuple[str, ...] = ()
    sum_fields: tuple[str, ...] = ()
    negative_sum_fields: tuple[str, ...] = ()
    fallback_fields: tuple[str, ...] = ()
    transform: Callable[[Any], Any] = _identity
    data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES
    reset_period: Literal["day", "week", "month", "year"] | None = None


def _default_savings_detail_value(
    entity: JackerySavingsDetailSensor,
) -> StateType:
    """Evaluate the historical nested savings path contract."""
    description = entity.entity_description
    return cast(
        "StateType",
        description.transform(entity.get_savings_value(description.path)),
    )


@dataclass(frozen=True, kw_only=True)
class JackerySavingsDetailSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for calculated savings detail values."""

    value_fn: Callable[[JackerySavingsDetailSensor], StateType] = (
        _default_savings_detail_value
    )
    path: tuple[str, ...]
    transform: Callable[[Any], Any] = safe_float
    data_sources: tuple[str, ...] = HTTP_DATA_SOURCES
    reset_period: Literal["day", "week", "month", "year"] | None = None


@dataclass(frozen=True, kw_only=True)
class JackeryBreakerSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for circuit breaker entries."""

    value_fn: Callable[[JackeryBreakerSensor], StateType]
    field: str
    transform: Callable[[Any], Any] = _identity
    data_sources: tuple[str, ...] = LAYER5_DATA_SOURCES


@dataclass(frozen=True, kw_only=True)
class JackerySubdeviceAlarmSensorDescription(_JackerySensorEntityDescription):
    """Sensor description for subdevice alarm entries."""

    value_fn: Callable[[JackerySubdeviceAlarmSensor], StateType]
    field: str
    transform: Callable[[Any], Any] = _identity
    data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES


# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Sensor description tuples (migrated from sensor.py)
# ---------------------------------------------------------------------------

SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        app_fields=(FIELD_SOC,),
        # pyrefly: ignore [unexpected-keyword]
        key="soc",
        value_fn=lambda e: _get_prop(e, FIELD_SOC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_soc",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.BATTERY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BAT_SOC,),
        # pyrefly: ignore [unexpected-keyword]
        key="bat_soc",
        device_registry_role="main_battery",
        value_fn=lambda e: _get_prop(e, FIELD_BAT_SOC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_soc_internal",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.BATTERY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CELL_TEMP,),
        # pyrefly: ignore [unexpected-keyword]
        key="cell_temperature",
        device_registry_role="main_battery",
        value_fn=lambda e: _div(10)(_get_prop(e, FIELD_CELL_TEMP)),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="cell_temperature",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TEMPERATURE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BAT_IN_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_charge_power",
        device_registry_role="main_battery",
        value_fn=lambda e: _first_non_none_state(
            _get_prop(e, FIELD_BAT_IN_PW),
            _get_payload_http_prop(e, FIELD_BAT_IN_PW),
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_charge_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BAT_OUT_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_discharge_power",
        device_registry_role="main_battery",
        value_fn=lambda e: _first_non_none_state(
            _get_prop(e, FIELD_BAT_OUT_PW),
            _get_payload_http_prop(e, FIELD_BAT_OUT_PW),
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_discharge_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PV_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="pv_power_total",
        value_fn=lambda e: _get_prop(e, FIELD_PV_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_power_total",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SYS_TOTAL_PV_PW,),
        key="system_reported_pv_power",
        value_fn=lambda e: safe_float(_get_prop(e, FIELD_SYS_TOTAL_PV_PW)),
        translation_key="system_reported_pv_power",
        data_sources=ALL_LIVE_DATA_SOURCES,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PV1,),
        # pyrefly: ignore [unexpected-keyword]
        key="pv1_power",
        device_registry_role="pv_input_1",
        value_fn=lambda e: _get_pv_channel_power(e, FIELD_PV1),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv1_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PV2,),
        # pyrefly: ignore [unexpected-keyword]
        key="pv2_power",
        device_registry_role="pv_input_2",
        value_fn=lambda e: _get_pv_channel_power(e, FIELD_PV2),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv2_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PV3,),
        # pyrefly: ignore [unexpected-keyword]
        key="pv3_power",
        device_registry_role="pv_input_3",
        value_fn=lambda e: _get_pv_channel_power(e, FIELD_PV3),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv3_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PV4,),
        # pyrefly: ignore [unexpected-keyword]
        key="pv4_power",
        device_registry_role="pv_input_4",
        value_fn=lambda e: _get_pv_channel_power(e, FIELD_PV4),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv4_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IN_GRID_SIDE_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="grid_in_power",
        value_fn=lambda e: _get_prop(e, FIELD_IN_GRID_SIDE_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="grid_in_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OUT_GRID_SIDE_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="grid_out_power",
        value_fn=lambda e: _get_prop(e, FIELD_OUT_GRID_SIDE_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="grid_out_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="inverter_ac_input_power",
        app_fields=(FIELD_GRID_IN_PW, FIELD_IN_ONGRID_PW),
        getter=jackery_inverter_ac_input_power,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="inverter_ac_input_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="inverter_ac_output_power",
        app_fields=(FIELD_GRID_OUT_PW, FIELD_OUT_ONGRID_PW),
        getter=jackery_inverter_ac_output_power,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="inverter_ac_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SW_EPS_IN_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="eps_in_power",
        value_fn=lambda e: _get_prop(e, FIELD_SW_EPS_IN_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_in_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SW_EPS_OUT_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="eps_out_power",
        value_fn=lambda e: _get_prop(e, FIELD_SW_EPS_OUT_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_out_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_STACK_IN_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="stack_in_power",
        value_fn=lambda e: _get_prop(e, FIELD_STACK_IN_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="stack_in_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_STACK_OUT_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="stack_out_power",
        value_fn=lambda e: _get_prop(e, FIELD_STACK_OUT_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="stack_out_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WSIG,),
        # pyrefly: ignore [unexpected-keyword]
        key="wifi_signal",
        value_fn=lambda e: _get_prop(e, FIELD_WSIG),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="wifi_signal",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WNAME,),
        # pyrefly: ignore [unexpected-keyword]
        key="wifi_name",
        value_fn=lambda e: _get_prop(e, FIELD_WNAME),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="wifi_name",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WIP,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        key="wifi_ip",
        value_fn=lambda e: _get_prop(e, FIELD_WIP),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="wifi_ip",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAC,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        key="mac_address",
        value_fn=lambda e: _get_prop(e, FIELD_MAC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="mac_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ETH_PORT,),
        # pyrefly: ignore [unexpected-keyword]
        key="eth_port",
        value_fn=lambda e: _get_prop(e, FIELD_ETH_PORT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eth_port",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ABILITY,),
        # pyrefly: ignore [unexpected-keyword]
        key="ability_bits",
        value_fn=lambda e: _get_prop(e, FIELD_ABILITY),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ability_bits",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAX_IOT_NUM,),
        # pyrefly: ignore [unexpected-keyword]
        key="max_iot_num",
        value_fn=lambda e: _get_prop(e, FIELD_MAX_IOT_NUM),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="max_iot_num",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SW_EPS_STATE,),
        # pyrefly: ignore [unexpected-keyword]
        key="eps_switch_state",
        value_fn=lambda e: _get_prop(e, FIELD_SW_EPS_STATE),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_switch_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_REBOOT,),
        # pyrefly: ignore [unexpected-keyword]
        key="reboot_flag",
        value_fn=lambda e: _get_prop(e, FIELD_REBOOT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="reboot_flag",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SOC_CHARGE_LIMIT, FIELD_SOC_CHG_LIMIT),
        # pyrefly: ignore [unexpected-keyword]
        key="soc_charge_limit",
        value_fn=lambda e: _get_prop_any(
            e, FIELD_SOC_CHG_LIMIT, FIELD_SOC_CHARGE_LIMIT
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="soc_charge_limit",
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SOC_DISCHARGE_LIMIT, FIELD_SOC_DISCHG_LIMIT),
        # pyrefly: ignore [unexpected-keyword]
        key="soc_discharge_limit",
        value_fn=lambda e: _get_prop_any(
            e, FIELD_SOC_DISCHG_LIMIT, FIELD_SOC_DISCHARGE_LIMIT
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="soc_discharge_limit",
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAX_OUT_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="max_output_power",
        value_fn=lambda e: _get_prop(e, FIELD_MAX_OUT_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="max_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAX_INV_STD_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="max_inverter_power",
        value_fn=lambda e: _get_prop(e, FIELD_MAX_INV_STD_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="max_inverter_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAX_GRID_STD_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="max_grid_standard_power",
        value_fn=lambda e: _get_prop(e, FIELD_MAX_GRID_STD_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="max_grid_standard_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_EIP,),
        # pyrefly: ignore [unexpected-keyword]
        key="ethernet_ip",
        value_fn=lambda e: _get_prop_or_disconnected(e, FIELD_EIP),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ethernet_ip",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ETH_PORT,),
        # pyrefly: ignore [unexpected-keyword]
        key="ethernet_port",
        value_fn=lambda e: _get_prop(e, FIELD_ETH_PORT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ethernet_port",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_EMAC,),
        # pyrefly: ignore [unexpected-keyword]
        key="ethernet_mac",
        value_fn=lambda e: _get_prop_or_disconnected(e, FIELD_EMAC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ethernet_mac",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_count",
        app_fields=(FIELD_BAT_NUM, FIELD_BC),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=_battery_count_for_family,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_count",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BAT_STATE,),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_state",
        value_fn=lambda e: _get_prop(e, FIELD_BAT_STATE),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_AUTO_STANDBY,),
        # pyrefly: ignore [unexpected-keyword]
        key="auto_standby",
        value_fn=lambda e: _get_prop(e, FIELD_AUTO_STANDBY),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="auto_standby",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_STAT,),
        # pyrefly: ignore [unexpected-keyword]
        key="system_state",
        value_fn=lambda e: _get_prop(e, FIELD_STAT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="system_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ONGRID_STAT, FIELD_ON_GRID_STAT),
        # pyrefly: ignore [unexpected-keyword]
        key="ongrid_state",
        value_fn=lambda e: _get_prop_any(e, FIELD_ONGRID_STAT, FIELD_ON_GRID_STAT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ongrid_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CT_STAT, FIELD_CT_STATE),
        # pyrefly: ignore [unexpected-keyword]
        key="ct_state",
        value_fn=lambda e: _get_prop_any(e, FIELD_CT_STAT, FIELD_CT_STATE),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_GRID_STAT, FIELD_GRID_STATE, FIELD_GRID_STATE_ALT),
        # pyrefly: ignore [unexpected-keyword]
        key="grid_state",
        value_fn=lambda e: _get_prop_any(
            e, FIELD_GRID_STATE, FIELD_GRID_STATE_ALT, FIELD_GRID_STAT
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="grid_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WORK_MODEL,),
        # pyrefly: ignore [unexpected-keyword]
        key="work_mode",
        value_fn=lambda e: _first_non_none_state(
            _get_prop(e, FIELD_WORK_MODEL),
            _task_plan_value(
                (e.payload or {}).get(PAYLOAD_TASK_PLAN) or {},
                FIELD_WORK_MODEL,
            ),
            7
            if safe_int(
                ((e.payload or {}).get(PAYLOAD_PRICE) or {}).get(
                    FIELD_DYNAMIC_OR_SINGLE
                )
            )
            == 1
            else None,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="work_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAX_SYS_OUT_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="max_system_output_power",
        value_fn=lambda e: _get_prop(e, FIELD_MAX_SYS_OUT_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="max_system_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAX_SYS_IN_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="max_system_input_power",
        value_fn=lambda e: _get_prop(e, FIELD_MAX_SYS_IN_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="max_system_input_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OFF_GRID_TIME,),
        # pyrefly: ignore [unexpected-keyword]
        key="off_grid_time",
        value_fn=lambda e: _first_non_none_state(
            _get_prop(e, FIELD_OFF_GRID_TIME),
            _task_plan_value(
                (e.payload or {}).get(PAYLOAD_TASK_PLAN) or {},
                FIELD_OFF_GRID_TIME,
                FIELD_OFF_GRID_DOWN_TIME,
                FIELD_OFF_GRID_AUTO_OFF_TIME,
            ),
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="off_grid_time",
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTime.MINUTES,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_DEFAULT_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="default_power",
        value_fn=lambda e: _get_prop(e, FIELD_DEFAULT_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="default_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_STANDBY_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="standby_power",
        value_fn=lambda e: _get_prop(e, FIELD_STANDBY_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="standby_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OTHER_LOAD_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="other_load_power",
        value_fn=lambda e: _get_prop(e, FIELD_OTHER_LOAD_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="other_load_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ENERGY_PLAN_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="energy_plan_power",
        value_fn=lambda e: _get_prop(e, FIELD_ENERGY_PLAN_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="energy_plan_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CHARGE_PLAN_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_plan_power",
        value_fn=lambda e: _get_prop(e, FIELD_CHARGE_PLAN_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_plan_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IS_FOLLOW_METER_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="follow_meter_state",
        value_fn=lambda e: _first_non_none_state(
            _get_prop(e, FIELD_IS_FOLLOW_METER_PW),
            _task_plan_value(
                (e.payload or {}).get(PAYLOAD_TASK_PLAN) or {},
                FIELD_IS_FOLLOW_METER_PW,
                FIELD_FOLLOW_METER,
            ),
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="follow_meter_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OFF_GRID_DOWN,),
        # pyrefly: ignore [unexpected-keyword]
        key="off_grid_shutdown_state",
        value_fn=lambda e: _first_non_none_state(
            _get_prop(e, FIELD_OFF_GRID_DOWN),
            _task_plan_value(
                (e.payload or {}).get(PAYLOAD_TASK_PLAN) or {}, FIELD_OFF_GRID_DOWN
            ),
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="off_grid_shutdown_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_FUNC_ENABLE,),
        # pyrefly: ignore [unexpected-keyword]
        key="function_enable_flags",
        value_fn=lambda e: _get_prop(e, FIELD_FUNC_ENABLE),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="function_enable_flags",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_TEMP_UNIT,),
        # pyrefly: ignore [unexpected-keyword]
        key="temp_unit",
        value_fn=lambda e: {
            "0": UnitOfTemperature.CELSIUS,
            "1": UnitOfTemperature.FAHRENHEIT,
        }.get(str(_get_prop(e, FIELD_TEMP_UNIT))),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="temp_unit",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_STORM,),
        data_sources=LAYER5_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        key="storm_plan_display_type",
        value_fn=_storm_plan_display_type,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="storm_plan_display_type",
        device_class=SensorDeviceClass.ENUM,
        options=["manual_backup", "no_alert", "storm_warning"],
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WPS,),
        # pyrefly: ignore [unexpected-keyword]
        key="storm_warning_enabled",
        value_fn=_storm_warning_enabled_value,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="storm_warning_enabled",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MINS_INTERVAL, FIELD_WPC),
        # pyrefly: ignore [unexpected-keyword]
        key="storm_warning_minutes",
        value_fn=_storm_warning_minutes_value,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="storm_warning_minutes",
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTime.MINUTES,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(APP_DEVICE_STAT_AC_TO_BATTERY,),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_to_battery_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_to_battery_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        app_fields=(APP_DEVICE_STAT_AC_TO_ONGRID,),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_to_grid_side_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_to_grid_side_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        app_fields=(APP_DEVICE_STAT_BATTERY_TO_AC,),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_to_ac_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_to_ac_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        app_fields=(APP_DEVICE_STAT_ONGRID_TO_AC_LOAD,),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        key="grid_side_to_ac_load_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="grid_side_to_ac_load_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        app_fields=(APP_DEVICE_STAT_PV_TO_AC,),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        key="pv_to_ac_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_to_ac_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        app_fields=(APP_DEVICE_STAT_PV_TO_ONGRID,),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        key="pv_to_grid_side_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_to_grid_side_lifetime_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(e, PAYLOAD_PV_TRENDS, FIELD_PV_SOURCES, "pv"),
        # pyrefly: ignore [unexpected-keyword]
        key="today_pv_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_pv_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(e, PAYLOAD_PV_TRENDS, FIELD_PV_SOURCES, "ac"),
        # pyrefly: ignore [unexpected-keyword]
        key="today_pv_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_pv_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(e, PAYLOAD_PV_TRENDS, FIELD_PV_USAGE, "home"),
        # pyrefly: ignore [unexpected-keyword]
        key="today_pv_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_pv_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_PV_TRENDS, FIELD_PV_USAGE, "battery"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_pv_usage_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_pv_usage_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(e, PAYLOAD_PV_TRENDS, FIELD_PV_USAGE, "ac"),
        # pyrefly: ignore [unexpected-keyword]
        key="today_pv_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_pv_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_HOME_TRENDS, FIELD_HOME_SOURCES, "pv"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_home_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_home_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_HOME_TRENDS, FIELD_HOME_SOURCES, "battery"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_home_source_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_home_source_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_HOME_TRENDS, FIELD_HOME_SOURCES, "ac"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_home_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_home_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_BATTERY_TRENDS, FIELD_BATTERY_SOURCES, "pv"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_battery_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_battery_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_BATTERY_TRENDS, FIELD_BATTERY_SOURCES, "home"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_battery_source_home_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_battery_source_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_BATTERY_TRENDS, FIELD_BATTERY_SOURCES, "ac"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_battery_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_battery_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_BATTERY_TRENDS, FIELD_BATTERY_USAGE, "home"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_battery_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_battery_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        value_fn=lambda e: _section_share(
            e, PAYLOAD_BATTERY_TRENDS, FIELD_BATTERY_USAGE, "ac"
        ),
        # pyrefly: ignore [unexpected-keyword]
        key="today_battery_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_battery_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PV_MAX_CHG_POWER,),
        # pyrefly: ignore [unexpected-keyword]
        key="pv_max_charge_power",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_max_charge_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SOC_FORCE_CHG,),
        # pyrefly: ignore [unexpected-keyword]
        key="soc_force_charge",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="soc_force_charge",
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="main_battery_charge_energy_derived",
        device_registry_role="main_battery",
        value_fn=lambda e: _main_battery_observed_energy(e, "charge"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="main_battery_charge_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="main_battery_discharge_energy_derived",
        device_registry_role="main_battery",
        value_fn=lambda e: _main_battery_observed_energy(e, "discharge"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="main_battery_discharge_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="last_alarm_id",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_DEVICE_ALERT, FIELD_ALARM_ID
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="last_alarm_id",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="bms1_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "bms1"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="bms1_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="bms2_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "bms2"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="bms2_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="bms3_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "bms3"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="bms3_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="bms4_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "bms4"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="bms4_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="bms5_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "bms5"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="bms5_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="bms6_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "bms6"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="bms6_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ems1_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "ems1"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ems1_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ems2_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "ems2"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ems2_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pcs1_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "pcs1"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pcs1_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pcs2_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "pcs2"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pcs2_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pcs3_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "pcs3"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pcs3_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pcs4_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "pcs4"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pcs4_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pcs5_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "pcs5"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pcs5_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="iot1_fault_code",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_DEVICE_ALERT, "iot1"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="iot1_fault_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_pv_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_PV_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_pv_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_pv_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_PV_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_pv_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_pv_usage_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_PV_USAGE,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_pv_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_pv_usage_battery_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_PV_USAGE,
            "battery",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_pv_usage_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_pv_usage_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_PV_USAGE,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_pv_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_home_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_HOME_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_home_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_home_source_battery_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_HOME_SOURCES,
            "battery",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_home_source_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_home_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_HOME_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_home_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_battery_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_BATTERY_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_battery_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_battery_source_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_BATTERY_SOURCES,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_battery_source_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_battery_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_BATTERY_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_battery_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_battery_usage_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_BATTERY_USAGE,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_battery_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="week_battery_usage_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_WEEK}",
            FIELD_BATTERY_USAGE,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="week_battery_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_pv_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_PV_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_pv_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_pv_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_PV_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_pv_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_pv_usage_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_PV_USAGE,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_pv_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_pv_usage_battery_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_PV_USAGE,
            "battery",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_pv_usage_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_pv_usage_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_PV_USAGE,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_pv_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_home_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_HOME_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_home_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_home_source_battery_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_HOME_SOURCES,
            "battery",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_home_source_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_home_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_HOME_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_home_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_battery_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_BATTERY_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_battery_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_battery_source_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_BATTERY_SOURCES,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_battery_source_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_battery_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_BATTERY_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_battery_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_battery_usage_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_BATTERY_USAGE,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_battery_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="month_battery_usage_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_MONTH}",
            FIELD_BATTERY_USAGE,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="month_battery_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_pv_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_PV_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_pv_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_pv_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_PV_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_pv_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_pv_usage_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_PV_USAGE,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_pv_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_pv_usage_battery_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_PV_USAGE,
            "battery",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_pv_usage_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_pv_usage_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_PV_USAGE,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_pv_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_home_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_HOME_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_home_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_home_source_battery_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_HOME_SOURCES,
            "battery",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_home_source_battery_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_home_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_HOME_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_home_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_battery_source_pv_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_BATTERY_SOURCES,
            "pv",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_battery_source_pv_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_battery_source_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_BATTERY_SOURCES,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_battery_source_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_battery_source_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_BATTERY_SOURCES,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_battery_source_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_battery_usage_home_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_BATTERY_USAGE,
            "home",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_battery_usage_home_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="year_battery_usage_ac_share",
        value_fn=lambda e: _section_share(
            e,
            f"{APP_SECTION_BATTERY_TRENDS}_{DATE_TYPE_YEAR}",
            FIELD_BATTERY_USAGE,
            "ac",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="year_battery_usage_ac_share",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="last_online",
        value_fn=lambda e: _device_meta_timestamp(e, FIELD_DEVICE_ONLINE_TIME),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="last_online",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TIMESTAMP,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="last_offline",
        value_fn=lambda e: _device_meta_timestamp(e, FIELD_DEVICE_OFFLINE_TIME),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="last_offline",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TIMESTAMP,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

# Preserve historical head IDs with the same energy and device metadata.
# Historical IDs share the explicitly partial own-power estimate, when present.
SENSOR_DESCRIPTIONS += tuple(
    replace(
        description,
        key=description.key.removesuffix("_derived"),
        translation_key=f"{description.key.removesuffix("_derived")}_direct",
    )
    for description in SENSOR_DESCRIPTIONS
    if description.key
    in {"main_battery_charge_energy_derived", "main_battery_discharge_energy_derived"}
)

STAT_DESCRIPTIONS: tuple[JackeryStatSensorDescription, ...] = (
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="today_load",
        stat_key=APP_STAT_TODAY_LOAD,
        section=PAYLOAD_STATISTIC,
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_STATISTIC, APP_STAT_TODAY_LOAD
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_load",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="total_generation",
        stat_key=APP_STAT_TOTAL_GENERATION,
        section=PAYLOAD_STATISTIC,
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_STATISTIC, APP_STAT_TOTAL_GENERATION
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="total_generation",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="total_revenue",
        stat_key=APP_STAT_TOTAL_REVENUE,
        section=PAYLOAD_STATISTIC,
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_STATISTIC, APP_STAT_TOTAL_REVENUE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="total_revenue",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=CURRENCY_EURO,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="total_carbon_saved",
        stat_key=APP_STAT_TOTAL_CARBON,
        section=PAYLOAD_STATISTIC,
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_STATISTIC, APP_STAT_TOTAL_CARBON
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="total_carbon_saved",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_charge_energy",
        stat_key=APP_DEVICE_STAT_BATTERY_CHARGE,
        section=PAYLOAD_PROPERTIES,
        value_fn=lambda e: _div(100)(
            _get_payload_section(e, PAYLOAD_PROPERTIES, APP_DEVICE_STAT_BATTERY_CHARGE)
        ),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_charge_energy",
        data_sources=ALL_LIVE_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_discharge_energy",
        stat_key=APP_DEVICE_STAT_BATTERY_DISCHARGE,
        section=PAYLOAD_PROPERTIES,
        value_fn=lambda e: _div(100)(
            _get_payload_section(
                e, PAYLOAD_PROPERTIES, APP_DEVICE_STAT_BATTERY_DISCHARGE
            )
        ),
        transform=_div(100),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_discharge_energy",
        data_sources=ALL_LIVE_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pv_week_energy",
        stat_key=APP_STAT_TOTAL_SOLAR_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}", APP_STAT_TOTAL_SOLAR_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pv_month_energy",
        stat_key=APP_STAT_TOTAL_SOLAR_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}", APP_STAT_TOTAL_SOLAR_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pv_year_energy",
        stat_key=APP_STAT_TOTAL_SOLAR_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}", APP_STAT_TOTAL_SOLAR_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pv_revenue_day",
        stat_key=APP_STAT_TOTAL_SOLAR_REVENUE,
        section=PAYLOAD_PV_TRENDS,
        transform=safe_float,
        fallback_sources=(
            (
                f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_DAY}",
                APP_STAT_TOTAL_SOLAR_REVENUE,
            ),
        ),
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_PV_TRENDS, APP_STAT_TOTAL_SOLAR_REVENUE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_revenue_day",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.MONETARY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=CURRENCY_EURO,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pv_revenue_week",
        stat_key=APP_STAT_TOTAL_SOLAR_REVENUE,
        transform=safe_float,
        section=f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_WEEK}",
        fallback_sources=(
            (
                f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}",
                APP_STAT_TOTAL_SOLAR_REVENUE,
            ),
        ),
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_WEEK}",
            APP_STAT_TOTAL_SOLAR_REVENUE,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_revenue_week",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.MONETARY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=CURRENCY_EURO,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pv_revenue_month",
        stat_key=APP_STAT_TOTAL_SOLAR_REVENUE,
        transform=safe_float,
        section=f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_MONTH}",
        fallback_sources=(
            (
                f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}",
                APP_STAT_TOTAL_SOLAR_REVENUE,
            ),
        ),
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_MONTH}",
            APP_STAT_TOTAL_SOLAR_REVENUE,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_revenue_month",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.MONETARY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=CURRENCY_EURO,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pv_revenue_year",
        stat_key=APP_STAT_TOTAL_SOLAR_REVENUE,
        section=f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_YEAR}",
        transform=safe_float,
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_PV_TRENDS}_{DATE_TYPE_YEAR}",
            APP_STAT_TOTAL_SOLAR_REVENUE,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="pv_revenue_year",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.MONETARY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=CURRENCY_EURO,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv1_day_energy",
        device_registry_role="pv_input_1",
        stat_key=APP_STAT_PV1_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}", APP_STAT_PV1_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv1_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv1_week_energy",
        device_registry_role="pv_input_1",
        stat_key=APP_STAT_PV1_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}", APP_STAT_PV1_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv1_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv1_month_energy",
        device_registry_role="pv_input_1",
        stat_key=APP_STAT_PV1_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}", APP_STAT_PV1_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv1_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv1_year_energy",
        device_registry_role="pv_input_1",
        stat_key=APP_STAT_PV1_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}", APP_STAT_PV1_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv1_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv2_day_energy",
        device_registry_role="pv_input_2",
        stat_key=APP_STAT_PV2_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}", APP_STAT_PV2_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv2_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv2_week_energy",
        device_registry_role="pv_input_2",
        stat_key=APP_STAT_PV2_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}", APP_STAT_PV2_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv2_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv2_month_energy",
        device_registry_role="pv_input_2",
        stat_key=APP_STAT_PV2_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}", APP_STAT_PV2_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv2_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv2_year_energy",
        device_registry_role="pv_input_2",
        stat_key=APP_STAT_PV2_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}", APP_STAT_PV2_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv2_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv3_day_energy",
        device_registry_role="pv_input_3",
        stat_key=APP_STAT_PV3_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}", APP_STAT_PV3_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv3_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv3_week_energy",
        device_registry_role="pv_input_3",
        stat_key=APP_STAT_PV3_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}", APP_STAT_PV3_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv3_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv3_month_energy",
        device_registry_role="pv_input_3",
        stat_key=APP_STAT_PV3_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}", APP_STAT_PV3_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv3_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv3_year_energy",
        device_registry_role="pv_input_3",
        stat_key=APP_STAT_PV3_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}", APP_STAT_PV3_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv3_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv4_day_energy",
        device_registry_role="pv_input_4",
        stat_key=APP_STAT_PV4_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}", APP_STAT_PV4_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv4_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv4_week_energy",
        device_registry_role="pv_input_4",
        stat_key=APP_STAT_PV4_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_WEEK}", APP_STAT_PV4_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv4_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv4_month_energy",
        device_registry_role="pv_input_4",
        stat_key=APP_STAT_PV4_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_MONTH}", APP_STAT_PV4_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv4_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_pv4_year_energy",
        device_registry_role="pv_input_4",
        stat_key=APP_STAT_PV4_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_YEAR}", APP_STAT_PV4_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_pv4_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="home_day_energy",
        stat_key=APP_STAT_TOTAL_HOME_ENERGY,
        section=f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_DAY}",
        fallback_sources=((PAYLOAD_HOME_TRENDS, APP_STAT_TOTAL_HOME_ENERGY),),
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="home_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="home_week_energy",
        stat_key=APP_STAT_TOTAL_HOME_ENERGY,
        section=f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_WEEK}", APP_STAT_TOTAL_HOME_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="home_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="home_month_energy",
        stat_key=APP_STAT_TOTAL_HOME_ENERGY,
        section=f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_MONTH}",
            APP_STAT_TOTAL_HOME_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="home_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="home_year_energy",
        stat_key=APP_STAT_TOTAL_HOME_ENERGY,
        section=f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_HOME_TRENDS}_{DATE_TYPE_YEAR}", APP_STAT_TOTAL_HOME_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="home_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_ongrid_input_week_energy",
        stat_key=APP_STAT_TOTAL_IN_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_WEEK}",
            APP_STAT_TOTAL_IN_GRID_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_ongrid_input_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_ongrid_input_month_energy",
        stat_key=APP_STAT_TOTAL_IN_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_MONTH}",
            APP_STAT_TOTAL_IN_GRID_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_ongrid_input_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_ongrid_input_year_energy",
        stat_key=APP_STAT_TOTAL_IN_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_YEAR}",
            APP_STAT_TOTAL_IN_GRID_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_ongrid_input_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_ongrid_output_week_energy",
        stat_key=APP_STAT_TOTAL_OUT_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_WEEK}",
            APP_STAT_TOTAL_OUT_GRID_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_ongrid_output_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_ongrid_output_month_energy",
        stat_key=APP_STAT_TOTAL_OUT_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_MONTH}",
            APP_STAT_TOTAL_OUT_GRID_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_ongrid_output_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_ongrid_output_year_energy",
        stat_key=APP_STAT_TOTAL_OUT_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_YEAR}",
            APP_STAT_TOTAL_OUT_GRID_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_ongrid_output_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_input_day_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_INPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_CT_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_CT_INPUT_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_input_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_input_week_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_INPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_CT_STAT}_{DATE_TYPE_WEEK}", APP_STAT_TOTAL_CT_INPUT_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_input_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_input_month_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_INPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_CT_STAT}_{DATE_TYPE_MONTH}",
            APP_STAT_TOTAL_CT_INPUT_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_input_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_input_year_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_INPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_CT_STAT}_{DATE_TYPE_YEAR}", APP_STAT_TOTAL_CT_INPUT_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_input_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_output_day_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_CT_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_CT_OUTPUT_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_output_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_output_week_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_CT_STAT}_{DATE_TYPE_WEEK}",
            APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_output_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_output_month_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_CT_STAT}_{DATE_TYPE_MONTH}",
            APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_output_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ct_output_year_energy",
        device_registry_role="smart_meter",
        stat_key=APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        section=f"{APP_SECTION_CT_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_CT_STAT}_{DATE_TYPE_YEAR}",
            APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ct_output_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_charge_week_energy",
        stat_key=APP_STAT_TOTAL_CHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_WEEK}", APP_STAT_TOTAL_CHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_charge_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_charge_month_energy",
        stat_key=APP_STAT_TOTAL_CHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_MONTH}", APP_STAT_TOTAL_CHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_charge_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_charge_year_energy",
        stat_key=APP_STAT_TOTAL_CHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_YEAR}", APP_STAT_TOTAL_CHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_charge_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_discharge_week_energy",
        stat_key=APP_STAT_TOTAL_DISCHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_WEEK}", APP_STAT_TOTAL_DISCHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_discharge_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_discharge_month_energy",
        stat_key=APP_STAT_TOTAL_DISCHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_MONTH}", APP_STAT_TOTAL_DISCHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_discharge_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="battery_discharge_year_energy",
        stat_key=APP_STAT_TOTAL_DISCHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_YEAR}", APP_STAT_TOTAL_DISCHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_discharge_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_input_day_energy",
        stat_key=APP_STAT_TOTAL_IN_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_IN_EPS_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_input_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_input_week_energy",
        stat_key=APP_STAT_TOTAL_IN_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_WEEK}", APP_STAT_TOTAL_IN_EPS_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_input_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_input_month_energy",
        stat_key=APP_STAT_TOTAL_IN_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_MONTH}", APP_STAT_TOTAL_IN_EPS_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_input_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_input_year_energy",
        stat_key=APP_STAT_TOTAL_IN_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_YEAR}", APP_STAT_TOTAL_IN_EPS_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_input_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_output_day_energy",
        stat_key=APP_STAT_TOTAL_OUT_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_OUT_EPS_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_output_day_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_output_week_energy",
        stat_key=APP_STAT_TOTAL_OUT_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_WEEK}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_WEEK}", APP_STAT_TOTAL_OUT_EPS_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_output_week_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_WEEK,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_output_month_energy",
        stat_key=APP_STAT_TOTAL_OUT_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_MONTH}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_MONTH}",
            APP_STAT_TOTAL_OUT_EPS_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_output_month_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_MONTH,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="eps_output_year_energy",
        stat_key=APP_STAT_TOTAL_OUT_EPS_ENERGY,
        section=f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_YEAR}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_EPS_STAT}_{DATE_TYPE_YEAR}", APP_STAT_TOTAL_OUT_EPS_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="eps_output_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_YEAR,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="today_feed_in_energy",
        stat_key=APP_STAT_TODAY_SOLAR_ENERGY,
        section=APP_SECTION_TODAY_ENERGY,
        value_fn=lambda e: _get_payload_section(
            e, APP_SECTION_TODAY_ENERGY, APP_STAT_TODAY_SOLAR_ENERGY
        ),
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_solar_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="today_grid_import_energy",
        stat_key=APP_STAT_TODAY_GRID_IMPORT_ENERGY,
        section=APP_SECTION_TODAY_ENERGY,
        # stat/today serves today only; the grid-side input day curve (the
        # documented inOngridEgy fallback) carries the history.
        fallback_sources=(
            (f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_IN_GRID_ENERGY),
        ),
        value_fn=lambda e: _get_payload_section(
            e, APP_SECTION_TODAY_ENERGY, APP_STAT_TODAY_GRID_IMPORT_ENERGY
        ),
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_grid_import_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="today_home_load_energy",
        stat_key=APP_STAT_TODAY_HOME_LOAD_ENERGY,
        section=APP_SECTION_TODAY_ENERGY,
        fallback_sources=((PAYLOAD_HOME_TRENDS, APP_STAT_TOTAL_HOME_ENERGY),),
        value_fn=lambda e: _get_payload_section(
            e, APP_SECTION_TODAY_ENERGY, APP_STAT_TODAY_HOME_LOAD_ENERGY
        ),
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_home_load_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="today_battery_energy",
        stat_key=APP_STAT_TODAY_BATTERY_ENERGY,
        section=APP_SECTION_TODAY_ENERGY,
        fallback_sources=((PAYLOAD_STATISTIC, APP_STAT_TODAY_BATTERY_DISCHARGE),),
        value_fn=lambda e: _get_payload_section(
            e, APP_SECTION_TODAY_ENERGY, APP_STAT_TODAY_BATTERY_ENERGY
        ),
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_battery_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="power_price",
        stat_key=FIELD_SINGLE_PRICE,
        section=PAYLOAD_PRICE,
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_PRICE, FIELD_SINGLE_PRICE),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="power_price",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=f"{CURRENCY_EURO}/kWh",
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_pv_energy",
        stat_key=APP_STAT_TOTAL_SOLAR_ENERGY,
        section=f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_SOLAR_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_pv_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_battery_charge",
        stat_key=APP_STAT_TOTAL_CHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_CHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_battery_charge",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_battery_discharge",
        stat_key=APP_STAT_TOTAL_DISCHARGE,
        section=f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_DISCHARGE
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_battery_discharge",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_ongrid_input",
        stat_key=APP_STAT_TOTAL_IN_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_IN_GRID_ENERGY
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_ongrid_input",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_ongrid_output",
        stat_key=APP_STAT_TOTAL_OUT_GRID_ENERGY,
        section=f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e,
            f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}",
            APP_STAT_TOTAL_OUT_GRID_ENERGY,
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_ongrid_output",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_ongrid_to_battery",
        stat_key=APP_DEVICE_STAT_ONGRID_TO_BATTERY,
        section=PAYLOAD_LOCAL_DAILY_ENERGY,
        fallback_sources=(
            (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_ONGRID_TO_BATTERY),
            (
                f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}",
                APP_DEVICE_STAT_ONGRID_TO_BATTERY,
            ),
        ),
        value_fn=lambda e: _div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH)(
            _get_payload_section(
                e, PAYLOAD_LOCAL_DAILY_ENERGY, APP_DEVICE_STAT_ONGRID_TO_BATTERY
            )
        ),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        data_sources=ALL_LIVE_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_ongrid_to_battery",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_pv_to_battery",
        stat_key=APP_DEVICE_STAT_PV_TO_BATTERY,
        section=PAYLOAD_LOCAL_DAILY_ENERGY,
        fallback_sources=(
            (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_PV_TO_BATTERY),
            (
                f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}",
                APP_DEVICE_STAT_PV_TO_BATTERY,
            ),
        ),
        value_fn=lambda e: _div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH)(
            _get_payload_section(
                e, PAYLOAD_LOCAL_DAILY_ENERGY, APP_DEVICE_STAT_PV_TO_BATTERY
            )
        ),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        data_sources=ALL_LIVE_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_pv_to_battery",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="device_today_battery_to_ongrid",
        stat_key=APP_DEVICE_STAT_BATTERY_TO_GRID,
        section=PAYLOAD_LOCAL_DAILY_ENERGY,
        fallback_sources=(
            (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_BATTERY_TO_GRID),
            (
                f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}",
                APP_DEVICE_STAT_BATTERY_TO_GRID,
            ),
        ),
        value_fn=lambda e: _div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH)(
            _get_payload_section(
                e, PAYLOAD_LOCAL_DAILY_ENERGY, APP_DEVICE_STAT_BATTERY_TO_GRID
            )
        ),
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        data_sources=ALL_LIVE_DATA_SOURCES,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="device_today_battery_to_ongrid",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="symmetry_total_positive",
        stat_key=FIELD_TOTAL_P,
        section=f"{APP_SECTION_SYMMETRY_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_SYMMETRY_STAT}_{DATE_TYPE_DAY}", FIELD_TOTAL_P
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="symmetry_total_positive",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="symmetry_total_negative",
        stat_key=FIELD_TOTAL_N,
        section=f"{APP_SECTION_SYMMETRY_STAT}_{DATE_TYPE_DAY}",
        value_fn=lambda e: _get_payload_section(
            e, f"{APP_SECTION_SYMMETRY_STAT}_{DATE_TYPE_DAY}", FIELD_TOTAL_N
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="symmetry_total_negative",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
    JackeryStatSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="today_battery_charge_energy",
        stat_key=APP_STAT_TODAY_BATTERY_CHARGE,
        section=PAYLOAD_STATISTIC,
        fallback_sources=(
            (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_BATTERY_CHARGE),
            (f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}", APP_STAT_TOTAL_CHARGE),
        ),
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_STATISTIC, APP_STAT_TODAY_BATTERY_CHARGE
        ),
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="today_battery_charge_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
    ),
)

STAT_DESCRIPTIONS += tuple(
    JackeryStatSensorDescription(
        key=f"battery_to_ac_{period}_energy",
        translation_key=f"battery_to_ac_{period}_energy",
        name=f"Battery to AC energy ({period})",
        stat_key=APP_DEVICE_STAT_BATTERY_TO_AC,
        section=f"{APP_SECTION_BATTERY_STAT}_{period}",
        transform=safe_float,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=period,
    )
    for period in (DATE_TYPE_DAY, DATE_TYPE_WEEK, DATE_TYPE_MONTH, DATE_TYPE_YEAR)
)

STAT_DESCRIPTIONS += tuple(
    JackeryStatSensorDescription(
        key=f"grid_to_battery_{period}_energy",
        translation_key=f"grid_to_battery_{period}_energy",
        name=f"Grid to battery energy ({period})",
        stat_key=APP_DEVICE_STAT_ONGRID_TO_BATTERY,
        section=f"{APP_SECTION_BATTERY_STAT}_{period}",
        transform=safe_float,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=period,
    )
    for period in (DATE_TYPE_WEEK, DATE_TYPE_MONTH, DATE_TYPE_YEAR)
)

STAT_DESCRIPTIONS += tuple(
    JackeryStatSensorDescription(
        key=f"battery_to_grid_{period}_energy",
        translation_key=f"battery_to_grid_{period}_energy",
        name=f"Battery to grid energy ({period})",
        stat_key=APP_DEVICE_STAT_BATTERY_TO_GRID,
        section=f"{APP_SECTION_BATTERY_STAT}_{period}",
        transform=safe_float,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=period,
    )
    for period in (DATE_TYPE_WEEK, DATE_TYPE_MONTH, DATE_TYPE_YEAR)
)

AIEMS_STATUS_FIELDS = frozenset({
    "workMode",
    "currentWorkMode",
    "aiStrategy",
    "syncStatus",
    "hasCt",
    "isCtOnline",
    "isDataAuthorized",
    "hasDynamicTariff",
    "isAiModeAvailable",
    "overrideRemainingSeconds",
    "isManualOverride",
    "manualActionMode",
    "isSetLocation",
    "isPriceError",
    "aiModeSocLimits",
})


def _aiems_status_count(entity: JackerySensorEntity) -> int | None:
    status = entity.payload.get(PAYLOAD_AIEMS_MODE_STATUS)
    return (
        len(AIEMS_STATUS_FIELDS & status.keys()) if isinstance(status, dict) else None
    )


AIEMS_STATUS_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        key="aiems_mode_status",
        translation_key="aiems_mode_status",
        data_sources=HTTP_DATA_SOURCES,
        value_fn=_aiems_status_count,
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
)

AIEMS_PREDICTION_FIELDS = frozenset({
    "timestamps",
    "currency",
    "loadData",
    "pvData",
    "priceData",
    "socData",
    "operationPlan",
})


def _aiems_prediction_count(entity: JackerySensorEntity) -> int | None:
    prediction = entity.payload.get(PAYLOAD_AIEMS_ENERGY_PREDICTION)
    timestamps = prediction.get("timestamps") if isinstance(prediction, dict) else None
    return len(timestamps) if isinstance(timestamps, list) else None


AIEMS_PREDICTION_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        key="aiems_energy_prediction",
        translation_key="aiems_energy_prediction",
        data_sources=HTTP_DATA_SOURCES,
        value_fn=_aiems_prediction_count,
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
)


def _portable_ct_statistics_count(entity: JackerySensorEntity) -> int | None:
    statistics = entity.payload.get(PAYLOAD_PORTABLE_CT_STATISTICS)
    return len(statistics) if isinstance(statistics, dict) else None


PORTABLE_CT_STATISTICS_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        key="portable_ct_statistics",
        translation_key="portable_ct_statistics",
        data_sources=HTTP_DATA_SOURCES,
        value_fn=_portable_ct_statistics_count,
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
)


SMART_MODE_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        app_fields=("isActive",),
        # pyrefly: ignore [unexpected-keyword]
        key="smart_mode_active",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_mode_active",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_SMART_MODE, "isActive"),
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=("timeDifference",),
        # pyrefly: ignore [unexpected-keyword]
        key="smart_mode_time_difference",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_mode_time_difference",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_SMART_MODE, "timeDifference"
        ),
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

SMART_SCHEDULE_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="smart_schedule_points",
        value_fn=lambda e: _get_first_list_count(
            e,
            PAYLOAD_SMART_SCHEDULE,
            "xList",
            "priceList",
            "pvPowerList",
            "homeList",
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_schedule_points",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=("profit",),
        # pyrefly: ignore [unexpected-keyword]
        key="smart_schedule_profit",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_SMART_SCHEDULE, "profit"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_schedule_profit",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=("days",),
        # pyrefly: ignore [unexpected-keyword]
        key="smart_schedule_days",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_SMART_SCHEDULE, "days"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_schedule_days",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=("currency",),
        # pyrefly: ignore [unexpected-keyword]
        key="smart_schedule_currency",
        value_fn=lambda e: _get_payload_section(e, PAYLOAD_SMART_SCHEDULE, "currency"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_schedule_currency",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

DYNAMIC_PRICE_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        app_fields=(FIELD_TODAY_LOW,),
        # pyrefly: ignore [unexpected-keyword]
        key="dynamic_price_today_low",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_DYNAMIC_PRICE, FIELD_TODAY_LOW
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dynamic_price_today_low",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_TODAY_HIGH,),
        # pyrefly: ignore [unexpected-keyword]
        key="dynamic_price_today_high",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_DYNAMIC_PRICE, FIELD_TODAY_HIGH
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dynamic_price_today_high",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_NEXTDAY_LOW,),
        # pyrefly: ignore [unexpected-keyword]
        key="dynamic_price_nextday_low",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_DYNAMIC_PRICE, FIELD_NEXTDAY_LOW
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dynamic_price_nextday_low",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_NEXTDAY_HIGH,),
        # pyrefly: ignore [unexpected-keyword]
        key="dynamic_price_nextday_high",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_DYNAMIC_PRICE, FIELD_NEXTDAY_HIGH
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dynamic_price_nextday_high",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PRICE_COMPANY_NAME,),
        # pyrefly: ignore [unexpected-keyword]
        key="dynamic_price_provider",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_DYNAMIC_PRICE, FIELD_PRICE_COMPANY_NAME
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dynamic_price_provider",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IS_CONTRACT_AUTH,),
        # pyrefly: ignore [unexpected-keyword]
        key="dynamic_price_contract_auth",
        value_fn=lambda e: _get_payload_section(
            e, PAYLOAD_DYNAMIC_PRICE, FIELD_IS_CONTRACT_AUTH
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dynamic_price_contract_auth",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

TOU_PLAN_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="tou_plan_tasks",
        value_fn=lambda e: _get_first_list_count(e, PAYLOAD_TOU_SCHEDULE, "tasks"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="tou_plan_tasks",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


def _box_ats_solar_power(  # ruff: ignore[too-many-return-statements]
    entity: JackerySensorEntity,
) -> int | None:
    """Sum the ATS app's connected solar-active AC modules."""
    total = 0
    active = False
    for channel in ("ac1", "ac2"):
        ac = entity.merged_properties.get(channel)
        if not isinstance(ac, dict):
            return None
        connected = safe_int(ac.get("bi"))
        if connected is None:
            return None
        if connected != 1:
            continue
        if not entity.coordinator.property_fields_match_family(
            entity.device_id, (f"{channel}.ss",)
        ) or not entity.coordinator.box_solar_fields_current(
            entity.device_id, channel, ("ss",)
        ):
            return None
        solar_state = safe_int(ac.get("ss"))
        if solar_state is None:
            return None
        if solar_state == 0:
            continue
        if not entity.coordinator.property_fields_match_family(
            entity.device_id, (f"{channel}.acpsp",)
        ) or not entity.coordinator.box_solar_fields_current(
            entity.device_id, channel, ("acpsp",)
        ):
            return None
        power = safe_int(ac.get("acpsp"))
        if power is None or power < 0:
            return None
        total += power
        active = True
    return total if active else None


def _box_ac_property(entity: JackerySensorEntity, channel: str, field: str) -> object:
    """Read one field only from its connected Box AC module."""
    ac = entity.merged_properties.get(channel)
    if not isinstance(ac, dict) or safe_int(ac.get("bi")) in {None, 0}:
        return None
    return ac.get(field)


def _box_ac_value(
    entity: JackerySensorEntity, channel: str, field: str, divisor: int
) -> float | None:
    """Read a connected Box AC module without borrowing another module's values."""
    raw = _box_ac_property(entity, channel, field)
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    value = safe_float(raw)
    return value / divisor if value is not None else None


def _box_ac_mode(entity: JackerySensorEntity, channel: str) -> str | None:
    """Interpret the app's Box AC charging and discharging modes."""
    mode = safe_int(_box_ac_property(entity, channel, "bs"))
    return (
        {0: "idle", 1: "charging", 2: "discharging"}.get(mode)
        if mode is not None
        else None
    )


def _box_ac_description(
    channel: str,
    spec: tuple[str, str, SensorDeviceClass, str, int],
) -> JackerySensorDescription:
    """Describe one app-backed value of a Box AC module."""
    key, field, device_class, unit, divisor = spec
    name = f"box_{channel}_{key}"
    return JackerySensorDescription(
        key=name,
        translation_key=name,
        app_fields=(channel,),
        family_fields=(f"{channel}.bi", f"{channel}.{field}"),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=lambda entity: _box_ac_value(entity, channel, field, divisor),
        device_class=device_class,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=unit,
    )


def _box_ac_metadata_descriptions(channel: str) -> tuple[JackerySensorDescription, ...]:
    """Describe app-visible identity, operating mode and contained batteries."""
    prefix = f"box_{channel}"
    return (
        JackerySensorDescription(
            key=f"{prefix}_serial",
            translation_key=f"{prefix}_serial",
            app_fields=(channel,),
            family_fields=(f"{channel}.bi", f"{channel}.sn"),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=lambda entity: _state_value(
                _box_ac_property(entity, channel, "sn")
            ),
        ),
        JackerySensorDescription(
            key=f"{prefix}_mode",
            translation_key=f"{prefix}_mode",
            app_fields=(channel,),
            family_fields=(f"{channel}.bi", f"{channel}.bs"),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=lambda entity: _box_ac_mode(entity, channel),
        ),
        JackerySensorDescription(
            key=f"{prefix}_model_code",
            translation_key=f"{prefix}_model_code",
            app_fields=(channel,),
            family_fields=(f"{channel}.bi", f"{channel}.mc"),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=lambda entity: safe_int(_box_ac_property(entity, channel, "mc")),
        ),
        JackerySensorDescription(
            key=f"{prefix}_packs",
            translation_key=f"{prefix}_packs",
            app_fields=(channel,),
            family_fields=(f"{channel}.bi", f"{channel}.bp"),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=lambda entity: (
                len(packs)
                if isinstance(packs := _box_ac_property(entity, channel, "bp"), list)
                else None
            ),
        ),
    )


_SETTING_PERCENT_MAX = 100


def _integral_setting_value(
    entity: JackerySensorEntity, field: str, unit: str
) -> int | None:
    """Keep valid integral settings without fabricating a missing value."""
    value = safe_int(_get_prop(entity, field))
    if value is None or value < 0:
        return None
    if unit == PERCENTAGE and value > _SETTING_PERCENT_MAX:
        return None
    return value


def _box_setting_description(
    key: str, field: str, unit: str
) -> JackerySensorDescription:
    """Describe one App-backed Box setting reported in its status."""
    return JackerySensorDescription(
        key=key,
        translation_key=key,
        app_fields=(field,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=lambda entity: _integral_setting_value(entity, field, unit),
        native_unit_of_measurement=unit,
    )


def _box_reported_remaining_hours(entity: JackerySensorEntity) -> float | None:
    value = _integral_setting_value(entity, FIELD_OT, UnitOfTime.HOURS)
    return value / 10 if value is not None else None


def _box_raw_field_description(field: str) -> JackerySensorDescription:
    """Expose an App DTO integer without assigning an unverified meaning."""
    key = f"box_{field}_raw"
    return JackerySensorDescription(
        key=key,
        translation_key=key,
        app_fields=(field,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=lambda entity: safe_int(_get_prop(entity, field)),
    )


def _box_fault_field_description(field: str) -> JackerySensorDescription:
    """Expose one Box App fault field without interpreting its code."""
    key = f"box_fault_{field}_raw"

    def value(entity: JackerySensorEntity) -> StateType:
        fault = entity.merged_properties.get("fz")
        if not isinstance(fault, dict):
            return None
        raw = fault.get(field)
        if field == "loc":
            return (
                raw
                if isinstance(raw, str) and len(raw) <= MAX_LENGTH_STATE_STATE
                else None
            )
        return safe_int(raw)

    return JackerySensorDescription(
        key=key,
        translation_key=key,
        app_fields=("fz",),
        family_fields=(f"fz.{field}",),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=value,
    )


def _strategy_count(entity: JackerySensorEntity, field: str) -> int | None:
    strategy = entity.payload.get(PAYLOAD_ELECTRICITY_STRATEGY)
    if not isinstance(strategy, dict) or field not in strategy:
        return None
    value = strategy[field]
    if field == "cds":
        return len(value) if isinstance(value, list) else None
    if value is None:
        return 0
    return 1 if isinstance(value, dict) else None


BOX_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        key="box_strategy_plans",
        translation_key="box_strategy_plans",
        data_sources=LAYER5_DATA_SOURCES,
        value_fn=lambda entity: _strategy_count(entity, "cds"),
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
    JackerySensorDescription(
        key="box_current_strategy",
        translation_key="box_current_strategy",
        data_sources=LAYER5_DATA_SOURCES,
        value_fn=lambda entity: _strategy_count(entity, "cep"),
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
    JackerySensorDescription(
        key="box_wifi_scan",
        translation_key="box_wifi_scan",
        data_sources=LAYER5_DATA_SOURCES,
        value_fn=_portable_wifi_count,
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
    JackerySensorDescription(
        key="box_ats_solar_power",
        translation_key="box_ats_solar_power",
        app_fields=("ac1", "ac2"),
        family_fields=("ac1.bi", "ac2.bi"),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=_box_ats_solar_power,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    *(_box_raw_field_description(field) for field in ("de", "dg", "dh", "ds")),
    *(_box_fault_field_description(field) for field in BOX_FAULT_FIELDS),
    JackerySensorDescription(
        key="box_reported_battery_level",
        translation_key="box_reported_battery_level",
        app_fields=(FIELD_RB,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=lambda entity: _integral_setting_value(entity, FIELD_RB, PERCENTAGE),
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        key="box_reported_remaining_time",
        translation_key="box_reported_remaining_time",
        app_fields=(FIELD_OT,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=_box_reported_remaining_hours,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.HOURS,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BLE_BOX_MAINS_POWER,),
        key="box_mains_power",
        value_fn=lambda e: e.coordinator.fresh_ble_power(
            e.device_id, FIELD_BLE_BOX_MAINS_POWER
        ),
        translation_key="box_mains_power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BLE_BOX_HOUSE_POWER,),
        key="box_house_power",
        value_fn=lambda e: e.coordinator.fresh_ble_power(
            e.device_id, FIELD_BLE_BOX_HOUSE_POWER
        ),
        translation_key="box_house_power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    *starmap(
        _box_setting_description,
        (
            ("box_reserve_threshold", FIELD_DT, PERCENTAGE),
            ("box_auto_backup_reserve", FIELD_BOX_AUTO_BACKUP_RESERVE, PERCENTAGE),
            (
                "box_scheduled_backup_reserve",
                FIELD_BOX_SCHEDULED_BACKUP_RESERVE,
                PERCENTAGE,
            ),
            (
                "box_self_use_backup_reserve",
                FIELD_BOX_SELF_USE_BACKUP_RESERVE,
                PERCENTAGE,
            ),
            (
                "box_circuit_reserve_threshold",
                FIELD_BOX_CIRCUIT_RESERVE_THRESHOLD,
                PERCENTAGE,
            ),
            (
                "box_backup_effective_period",
                FIELD_BOX_BACKUP_EFFECTIVE_PERIOD,
                UnitOfTime.MINUTES,
            ),
        ),
    ),
    *(
        _box_ac_description(channel, spec)
        for channel in ("ac1", "ac2")
        for spec in (
            ("soc", "rb", SensorDeviceClass.BATTERY, PERCENTAGE, 1),
            ("total_soc", "trb", SensorDeviceClass.BATTERY, PERCENTAGE, 1),
            ("input_power", "ip", SensorDeviceClass.POWER, UnitOfPower.WATT, 1),
            ("output_power", "op", SensorDeviceClass.POWER, UnitOfPower.WATT, 1),
            ("input_time", "it", SensorDeviceClass.DURATION, UnitOfTime.HOURS, 10),
            ("output_time", "ot", SensorDeviceClass.DURATION, UnitOfTime.HOURS, 10),
        )
    ),
    *(
        description
        for channel in ("ac1", "ac2")
        for description in _box_ac_metadata_descriptions(channel)
    ),
)


def _portable_raw_integer(entity: JackerySensorEntity, field: str) -> int | None:
    return safe_int(_get_prop(entity, field))


def _portable_nonnegative_integer(
    entity: JackerySensorEntity, field: str
) -> int | None:
    value = _portable_raw_integer(entity, field)
    return value if value is not None and value >= 0 else None


def _portable_tenths_hour(entity: JackerySensorEntity, field: str) -> float | None:
    value = _portable_nonnegative_integer(entity, field)
    return value / 10 if value is not None else None


def _portable_percent(entity: JackerySensorEntity, field: str) -> int | None:
    value = _portable_raw_integer(entity, field)
    return value if value is not None and 0 <= value <= _SETTING_PERCENT_MAX else None


def _portable_dc_input_power(entity: JackerySensorEntity) -> int | None:
    direct = _portable_nonnegative_integer(entity, FIELD_CIP)
    parallel = _portable_nonnegative_integer(entity, FIELD_ACPSP)
    if direct is None or parallel is None:
        return None
    return direct + parallel // 10


PORTABLE_SENSOR_DESCRIPTIONS: tuple[JackerySensorDescription, ...] = (
    JackerySensorDescription(
        key="portable_strategy_plans",
        translation_key="portable_strategy_plans",
        data_sources=LAYER5_DATA_SOURCES,
        value_fn=lambda entity: _strategy_count(entity, "cds"),
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
    JackerySensorDescription(
        key="portable_current_strategy",
        translation_key="portable_current_strategy",
        data_sources=LAYER5_DATA_SOURCES,
        value_fn=lambda entity: _strategy_count(entity, "cep"),
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
    *(
        JackerySensorDescription(
            key=key,
            translation_key=key,
            app_fields=(field,),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=partial(_portable_percent, field=field),
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=PERCENTAGE,
        )
        for key, field in (
            ("portable_custom_battery_threshold", FIELD_BC),
            ("portable_peak_charge_limit", FIELD_BPC),
        )
    ),
    JackerySensorDescription(
        key="portable_dc_input_power",
        translation_key="portable_dc_input_power",
        app_fields=(FIELD_CIP, FIELD_ACPSP),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=_portable_dc_input_power,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    *(
        JackerySensorDescription(
            key=key,
            translation_key=key,
            app_fields=(field,),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=partial(_portable_raw_integer, field=field),
        )
        for key, field in (
            ("portable_acpsp_raw", FIELD_ACPSP),
            ("portable_acpss_raw", FIELD_ACPSS),
            ("portable_charge_mode_code", FIELD_CS),
            ("portable_light_mode_code", FIELD_LM),
            ("portable_pal_raw", FIELD_PAL),
            ("portable_parallel_port_state", FIELD_PC),
            ("portable_temperature_warning_code", FIELD_TA),
            ("portable_tp_raw", FIELD_TP),
            ("portable_tt_raw", FIELD_TT),
        )
    ),
    JackerySensorDescription(
        key="portable_dc_shared_output_power",
        translation_key="portable_dc_shared_output_power",
        app_fields=(FIELD_COP,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=partial(_portable_nonnegative_integer, field=FIELD_COP),
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    *(
        JackerySensorDescription(
            key=key,
            translation_key=key,
            app_fields=(field,),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=partial(_portable_nonnegative_integer, field=field),
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
        )
        for key, field in (
            ("portable_charge_min_power", FIELD_CSL),
            ("portable_charge_max_power", FIELD_CST),
            ("portable_charge_set_power", FIELD_CSC),
        )
    ),
    *(
        JackerySensorDescription(
            key=f"portable_ac{index}_timer",
            translation_key=f"portable_ac{index}_timer",
            app_fields=(field,),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=partial(_portable_nonnegative_integer, field=field),
            device_class=SensorDeviceClass.DURATION,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTime.SECONDS,
        )
        for index, field in ((1, FIELD_OACT1), (2, FIELD_OACT2))
    ),
    *(
        JackerySensorDescription(
            key=key,
            translation_key=key,
            app_fields=(field,),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=partial(_portable_nonnegative_integer, field=field),
            device_class=SensorDeviceClass.DURATION,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTime.SECONDS,
        )
        for key, field in (
            ("portable_ac_timer", FIELD_OACT),
            ("portable_dc_timer", FIELD_ODCT),
            ("portable_car_timer", FIELD_ODCCT),
            ("portable_usb_timer", FIELD_ODCUT),
        )
    ),
    *(
        JackerySensorDescription(
            key=key,
            translation_key=key,
            app_fields=(field,),
            data_sources=ALL_LIVE_DATA_SOURCES,
            value_fn=partial(_portable_tenths_hour, field=field),
            device_class=SensorDeviceClass.DURATION,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTime.HOURS,
        )
        for key, field in (
            ("portable_input_time", FIELD_IT),
            ("portable_output_time", FIELD_OT),
        )
    ),
    JackerySensorDescription(
        key="portable_ground_accessory_serial",
        translation_key="portable_ground_accessory_serial",
        app_fields=("grdAccSn",),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=_portable_ground_serial,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        key="portable_bs_raw",
        translation_key="portable_bs_raw",
        app_fields=("bs",),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=lambda entity: safe_int(_get_prop(entity, "bs")),
    ),
    JackerySensorDescription(
        key="portable_wifi_scan",
        translation_key="portable_wifi_scan",
        app_fields=(FIELD_F,),
        data_sources=LAYER5_DATA_SOURCES,
        value_fn=_portable_wifi_count,
        entity_category=EntityCategory.DIAGNOSTIC,
        recorder_allowed=False,
    ),
    JackerySensorDescription(
        key="portable_idc_raw",
        translation_key="portable_idc_raw",
        app_fields=(FIELD_IDC,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=lambda entity: safe_int(_get_prop(entity, FIELD_IDC)),
    ),
    JackerySensorDescription(
        key="portable_reserve_restore_threshold",
        translation_key="portable_reserve_restore_threshold",
        app_fields=(FIELD_SRL,),
        data_sources=ALL_LIVE_DATA_SOURCES,
        value_fn=lambda entity: _integral_setting_value(entity, FIELD_SRL, PERCENTAGE),
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IAC,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_input_current",
        value_fn=lambda e: _get_prop(e, FIELD_IAC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_input_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IACPW,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_input_power",
        value_fn=lambda e: _get_prop(e, FIELD_IACPW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_input_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CIP,),
        # pyrefly: ignore [unexpected-keyword]
        key="charging_input_power",
        value_fn=lambda e: _get_prop(e, FIELD_CIP),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charging_input_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACOV,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_voltage",
        value_fn=lambda e: _div(10)(_get_prop(e, FIELD_ACOV)),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_voltage",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.VOLTAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACOHZ,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_frequency",
        value_fn=lambda e: _get_prop(e, FIELD_ACOHZ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_frequency",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.FREQUENCY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACPS,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_apparent_power",
        value_fn=lambda e: _get_prop(e, FIELD_ACPS),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_apparent_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACPW,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_power",
        value_fn=lambda e: _get_prop(e, FIELD_OACPW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OAC2,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_power_2",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_power_2",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACT,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_current",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACMODE,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_mode",
        value_fn=lambda e: _get_prop(e, FIELD_ACMODE),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODC_PORT,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_output_power",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODCC,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_output_current",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_output_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODCU,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_output_voltage",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_output_voltage",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.VOLTAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_USBA1,),
        # pyrefly: ignore [unexpected-keyword]
        key="usb_a1_power",
        value_fn=lambda e: _get_prop(e, FIELD_USBA1),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="usb_a1_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_USBA2,),
        # pyrefly: ignore [unexpected-keyword]
        key="usb_a2_power",
        value_fn=lambda e: _get_prop(e, FIELD_USBA2),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="usb_a2_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_USBC1,),
        # pyrefly: ignore [unexpected-keyword]
        key="usb_c1_power",
        value_fn=lambda e: _get_prop(e, FIELD_USBC1),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="usb_c1_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_USBC2,),
        # pyrefly: ignore [unexpected-keyword]
        key="usb_c2_power",
        value_fn=lambda e: _get_prop(e, FIELD_USBC2),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="usb_c2_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_USBA3,),
        # pyrefly: ignore [unexpected-keyword]
        key="usb_a3_power",
        value_fn=lambda e: _get_prop(e, FIELD_USBA3),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="usb_a3_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_USBC3,),
        # pyrefly: ignore [unexpected-keyword]
        key="usb_c3_power",
        value_fn=lambda e: _get_prop(e, FIELD_USBC3),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="usb_c3_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACL1,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_line1_current",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_line1_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACL1_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_line1_power",
        value_fn=lambda e: _get_prop(e, FIELD_OACL1_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_line1_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACL2,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_line2_current",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_line2_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACL2_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_line2_power",
        value_fn=lambda e: _get_prop(e, FIELD_OACL2_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_line2_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACT1,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_current_1",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_current_1",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OACT2,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_current_2",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_current_2",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CIP,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_input_power_portable",
        value_fn=lambda e: _get_prop(e, FIELD_CIP),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_input_power_portable",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CS,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_status",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_status",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CSC,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_status_code",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_status_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CSL,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_status_limit",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_status_limit",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CST,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_status_type",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_status_type",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PC,),
        # pyrefly: ignore [unexpected-keyword]
        key="power_count",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="power_count",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PM,),
        # pyrefly: ignore [unexpected-keyword]
        key="power_mode_portable",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="power_mode_portable",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PMB,),
        # pyrefly: ignore [unexpected-keyword]
        key="power_mode_battery",
        value_fn=lambda e: _get_prop(e, FIELD_PMB),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="power_mode_battery",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_DHG_RECALL,),
        # pyrefly: ignore [unexpected-keyword]
        key="dhg_recall",
        value_fn=lambda e: _get_prop(e, FIELD_DHG_RECALL),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dhg_recall",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IT,),
        # pyrefly: ignore [unexpected-keyword]
        key="input_temperature",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="input_temperature",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TEMPERATURE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OT,),
        # pyrefly: ignore [unexpected-keyword]
        key="output_temperature",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="output_temperature",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TEMPERATURE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BT,),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_temperature",
        value_fn=lambda e: _div(10)(_get_prop(e, FIELD_BT)),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_temperature",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TEMPERATURE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IP, FIELD_BLE_PORTABLE_INPUT_POWER),
        # pyrefly: ignore [unexpected-keyword]
        key="input_power_portable",
        value_fn=lambda e: _get_fresh_ble_or_app_power(
            e, FIELD_BLE_PORTABLE_INPUT_POWER, FIELD_IP
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="input_power_portable",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OP, FIELD_BLE_PORTABLE_OUTPUT_POWER),
        # pyrefly: ignore [unexpected-keyword]
        key="output_power_portable",
        value_fn=lambda e: _get_fresh_ble_or_app_power(
            e, FIELD_BLE_PORTABLE_OUTPUT_POWER, FIELD_OP
        ),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="output_power_portable",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_EC,),
        # pyrefly: ignore [unexpected-keyword]
        key="error_code",
        value_fn=lambda e: _get_prop(e, FIELD_EC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="error_code",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_RB,),
        # pyrefly: ignore [unexpected-keyword]
        key="portable_battery_soc",
        value_fn=lambda e: _get_prop(e, FIELD_RB),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="portable_battery_soc",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.BATTERY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BC,),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_count",
        value_fn=_battery_count_for_family,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_count",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BLS,),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_low_state",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_low_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_CL,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_limit",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_limit",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_DL,),
        # pyrefly: ignore [unexpected-keyword]
        key="discharge_limit",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="discharge_limit",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PM,),
        # pyrefly: ignore [unexpected-keyword]
        key="power_mode",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="power_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PSS,),
        # pyrefly: ignore [unexpected-keyword]
        key="power_source_selector",
        value_fn=lambda e: _get_prop(e, FIELD_PSS),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="power_source_selector",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_UPS,),
        # pyrefly: ignore [unexpected-keyword]
        key="ups_mode",
        value_fn=lambda e: _get_prop(e, FIELD_UPS),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ups_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WSS,),
        # pyrefly: ignore [unexpected-keyword]
        key="wifi_switch_status",
        value_fn=lambda e: _get_prop(e, FIELD_WSS),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="wifi_switch_status",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_AST,),
        # pyrefly: ignore [unexpected-keyword]
        key="auto_standby_timer",
        value_fn=lambda e: _get_prop(e, FIELD_AST),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="auto_standby_timer",
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTime.MINUTES,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IS_PACK_CONNECT,),
        # pyrefly: ignore [unexpected-keyword]
        key="external_pack_connected",
        value_fn=lambda e: _get_prop(e, FIELD_IS_PACK_CONNECT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="external_pack_connected",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WSIG,),
        # pyrefly: ignore [unexpected-keyword]
        key="wifi_signal_portable",
        value_fn=lambda e: _get_prop(e, FIELD_WSIG),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="wifi_signal",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WNAME,),
        # pyrefly: ignore [unexpected-keyword]
        key="wifi_ssid",
        value_fn=lambda e: _get_prop(e, FIELD_WNAME),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="wifi_ssid",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_WIP,),
        # pyrefly: ignore [unexpected-keyword]
        key="wifi_ip",
        value_fn=lambda e: _get_prop(e, FIELD_WIP),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="wifi_ip",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_MAC,),
        # pyrefly: ignore [unexpected-keyword]
        key="mac_address",
        value_fn=lambda e: _get_prop(e, FIELD_MAC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="mac_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OAC1_NAME,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac1_name",
        value_fn=lambda e: _get_prop(e, FIELD_OAC1_NAME),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac1_name",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OAC2_NAME,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac2_name",
        value_fn=lambda e: _get_prop(e, FIELD_OAC2_NAME),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac2_name",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODCC,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_output_config",
        value_fn=lambda e: _get_prop(e, FIELD_ODCC),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_output_config",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODCCT,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_type",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_type",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODCT,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_output_type",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_output_type",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODCU,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_usb_connected",
        value_fn=lambda e: _get_prop(e, FIELD_ODCU),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_usb_connected",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ODCUT,),
        # pyrefly: ignore [unexpected-keyword]
        key="dc_usb_type",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="dc_usb_type",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BPC,),
        # pyrefly: ignore [unexpected-keyword]
        key="battery_pack_count",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_count",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_BOX,),
        # pyrefly: ignore [unexpected-keyword]
        key="box_mode",
        value_fn=lambda e: _get_prop(e, FIELD_BOX),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="box_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_PAL,),
        # pyrefly: ignore [unexpected-keyword]
        key="light_sensor",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="light_sensor",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SFC,),
        # pyrefly: ignore [unexpected-keyword]
        key="sleep_mode_flag",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="sleep_mode_flag",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SLTB,),
        # pyrefly: ignore [unexpected-keyword]
        key="sltb_value",
        value_fn=lambda e: _get_prop(e, FIELD_SLTB),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="sltb_value",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_TA,),
        # pyrefly: ignore [unexpected-keyword]
        key="ambient_temperature",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ambient_temperature",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TEMPERATURE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_TP,),
        # pyrefly: ignore [unexpected-keyword]
        key="panel_temperature",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="panel_temperature",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TEMPERATURE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Keep legacy statistic identities without writing incorrectly typed values.
    JackerySensorDescription(
        app_fields=(FIELD_ACCD,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_discharge_current",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_discharge_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACDT,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_discharge_time",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_discharge_time",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.DURATION,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTime.MINUTES,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACCD,),
        # pyrefly: ignore [unexpected-keyword]
        key="portable_ac_delay_remaining",
        value_fn=lambda e: _get_prop(e, FIELD_ACCD),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="portable_ac_delay_remaining",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.DURATION,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTime.SECONDS,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACDT,),
        # pyrefly: ignore [unexpected-keyword]
        key="portable_ac_delay_setting",
        value_fn=lambda e: _get_prop(e, FIELD_ACDT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="portable_ac_delay_setting",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.DURATION,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTime.SECONDS,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACIP,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_input_power_alt",
        value_fn=lambda e: _get_prop(e, FIELD_ACIP),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_input_power_alt",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACPSP,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_apparent_power_parallel",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_apparent_power_parallel",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACPSS,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_apparent_power_sum",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_apparent_power_sum",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_COP,),
        # pyrefly: ignore [unexpected-keyword]
        key="charge_output_power",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="charge_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_DT,),
        # pyrefly: ignore [unexpected-keyword]
        key="discharge_time",
        value_fn=lambda e: _get_prop(e, FIELD_DT),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="discharge_time",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.DURATION,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTime.MINUTES,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_LM,),
        # pyrefly: ignore [unexpected-keyword]
        key="load_mode",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="load_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_IPAL_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="input_power_allocation",
        value_fn=lambda e: _get_prop(e, FIELD_IPAL_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="input_power_allocation",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_OPAL_PW,),
        # pyrefly: ignore [unexpected-keyword]
        key="output_power_allocation",
        value_fn=lambda e: _get_prop(e, FIELD_OPAL_PW),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="output_power_allocation",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_SS,),
        # pyrefly: ignore [unexpected-keyword]
        key="system_status_switch",
        value_fn=lambda e: _get_prop(e, FIELD_SS),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="system_status_switch",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_ACOV1,),
        # pyrefly: ignore [unexpected-keyword]
        key="ac_output_voltage_2",
        value_fn=lambda e: _div(10)(_get_prop(e, FIELD_ACOV1)),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="ac_output_voltage_2",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.VOLTAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    JackerySensorDescription(
        app_fields=(FIELD_TT,),
        # pyrefly: ignore [unexpected-keyword]
        key="total_time",
        value_fn=lambda _e: None,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="total_time",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

SAVINGS_DETAIL_SENSOR_DESCRIPTIONS: tuple[
    JackerySavingsDetailSensorDescription, ...
] = (
    JackerySavingsDetailSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="savings_calculated_total",
        path=("calculated_total",),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="savings_calculated_total",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.MONETARY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=CURRENCY_EURO,
        value_fn=lambda e: safe_float(e.get_savings_value("calculated_total")),
    ),
    JackerySavingsDetailSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="savings_energy",
        path=("energy_kwh",),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="savings_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda e: safe_float(e.get_savings_value("energy_kwh")),
    ),
    # Restored verbatim from diff/1406/sensor.py:2264-2275.
    JackerySavingsDetailSensorDescription(
        key="savings_price",
        translation_key="savings_price",
        path=("price",),
        transform=lambda v: (
            None if (f := safe_float(v)) is None else round(f, SAVINGS_PRICE_PRECISION)
        ),
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=f"{CURRENCY_EURO}/kWh",
        icon="mdi:currency-eur",
    ),
    JackerySavingsDetailSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="savings_battery_loss_year_energy",
        path=("source_energy", "battery_charge_discharge_balance_year_kwh"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="savings_battery_balance_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda e: safe_float(
            e.get_savings_value((
                "source_energy",
                "battery_charge_discharge_balance_year_kwh",
            ))
        ),
    ),
    JackerySavingsDetailSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="savings_conversion_loss_year_energy",
        path=("source_energy", "conversion_loss_year_kwh"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="savings_conversion_loss_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda e: safe_float(
            e.get_savings_value(("source_energy", "conversion_loss_year_kwh"))
        ),
    ),
    JackerySavingsDetailSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="savings_pv_residual_year_energy",
        path=("source_energy", "pv_residual_after_self_consumption_year_kwh"),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="savings_pv_residual_year_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda e: safe_float(
            e.get_savings_value((
                "source_energy",
                "pv_residual_after_self_consumption_year_kwh",
            ))
        ),
    ),
)

BATTERY_PACK_SENSOR_DESCRIPTIONS: tuple[JackeryBatteryPackSensorDescription, ...] = (
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="soc",
        field=FIELD_BAT_SOC,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_soc",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.BATTERY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda e: safe_float(_get_prop(e, FIELD_BAT_SOC)),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="cell_temperature",
        field=FIELD_CELL_TEMP,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_cell_temperature",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.TEMPERATURE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        # Pack measurements must stay bound to this pack's own payload.  A
        # fallback to main-device properties can silently show the head
        # battery's temperature as an add-on pack measurement.
        value_fn=lambda e: _div(10)(
            safe_float(getattr(e, "_pack", {}).get(FIELD_CELL_TEMP)),
        ),
        transform=_div(10),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="charge_power",
        field=FIELD_IN_PW,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_charge_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: safe_float(getattr(e, "_pack", {}).get(FIELD_IN_PW)),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="discharge_power",
        field=FIELD_OUT_PW,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_discharge_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: safe_float(getattr(e, "_pack", {}).get(FIELD_OUT_PW)),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="firmware_version",
        field=FIELD_VERSION,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_firmware_version",
        value_fn=lambda e: _get_prop(e, FIELD_VERSION),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="serial_number",
        field=FIELD_DEVICE_SN,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_serial_number",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: _get_prop(e, FIELD_DEVICE_SN),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="communication_state",
        field=FIELD_COMM_STATE,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_communication_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_COMM_STATE)),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="update_status",
        field=FIELD_UPDATE_STATUS,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_update_status",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_UPDATE_STATUS)),
    ),
    JackeryBatteryPackSensorDescription(
        key="firmware_update_available",
        field=FIELD_IS_FIRMWARE_UPGRADE,
        transform=_firmware_update_availability,
        translation_key="battery_pack_firmware_update_available",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=["available", "not_available"],
        value_fn=lambda e: _firmware_update_availability(
            getattr(e, "_pack", {}).get(FIELD_IS_FIRMWARE_UPGRADE)
            if hasattr(e, "_pack")
            else _get_prop(e, FIELD_IS_FIRMWARE_UPGRADE)
        ),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="lifetime_charge_energy",
        field=FIELD_IN_EGY,
        # Physical BatteryPackSub counter. The currently validated protocol
        # uses 0.01 kWh, not the older 1406 comment's Wh-based /1000 scale.
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_lifetime_charge_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        # Never fall back to head properties or another pack's counter.
        value_fn=lambda e: _div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH)(
            safe_float(getattr(e, "_pack", {}).get(FIELD_IN_EGY))
        ),
    ),
    JackeryBatteryPackSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="lifetime_discharge_energy",
        field=FIELD_OUT_EGY,
        transform=_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="battery_pack_lifetime_discharge_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        # Retain the precise pack identity of the lifetime field.
        value_fn=lambda e: _div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH)(
            safe_float(getattr(e, "_pack", {}).get(FIELD_OUT_EGY))
        ),
    ),
)

SMART_PLUG_SENSOR_DESCRIPTIONS: tuple[JackerySmartPlugSensorDescription, ...] = (
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="input_power",
        field=FIELD_IN_PW,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_input_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_IN_PW)),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="output_power",
        field=FIELD_OUT_PW,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_OUT_PW)),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="communication_state",
        field=FIELD_COMM_STATE,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_communication_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_COMM_STATE)),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="priority",
        field=FIELD_SOCKET_PRIORITY,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_priority",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_SOCKET_PRIORITY)),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="firmware_version",
        field=FIELD_VERSION,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_firmware_version",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: _get_prop(e, FIELD_VERSION),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="today_energy",
        field=FIELD_TODAY_ENERGY,
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_today_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        reset_period=DATE_TYPE_DAY,
        value_fn=lambda e: safe_float(_get_prop(e, FIELD_TODAY_ENERGY)),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="total_energy",
        field=FIELD_TOTAL_ENERGY,
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_total_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda e: safe_float(_get_prop(e, FIELD_TOTAL_ENERGY)),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="communication_mode",
        field=FIELD_COMM_MODE,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_communication_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_COMM_MODE),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ip_address",
        field=FIELD_IP,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_ip_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_IP),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="mac_address",
        field=FIELD_MAC,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_mac_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_MAC),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="switch_cycle",
        field=FIELD_SOCKET_SWITCH_CYCLE,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_switch_cycle",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_SOCKET_SWITCH_CYCLE)),
    ),
    JackerySmartPlugSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="last_update_ts",
        field=FIELD_SOCKET_LAST_UPDATE_TS,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_plug_last_update_ts",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_SOCKET_LAST_UPDATE_TS)),
    ),
)

BREAKER_SENSOR_DESCRIPTIONS: tuple[JackeryBreakerSensorDescription, ...] = (
    JackeryBreakerSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pc",
        field=FIELD_PC,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="breaker_pc",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_PC)),
    ),
    JackeryBreakerSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="pr",
        field=FIELD_PR,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="breaker_pr",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_PR)),
    ),
    JackeryBreakerSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="sph",
        field=FIELD_SPH,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="breaker_sph",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_SPH)),
    ),
    JackeryBreakerSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="sph_pc",
        field=FIELD_SPH_PC,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="breaker_sph_pc",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_SPH_PC)),
    ),
)

SUBDEVICE_ALARM_SENSOR_DESCRIPTIONS: tuple[
    JackerySubdeviceAlarmSensorDescription, ...
] = (
    JackerySubdeviceAlarmSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="alert_count",
        field=FIELD_ALERT_COUNT,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="subdevice_alert_count",
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_ALERT_COUNT)),
    ),
)

METER_HEAD_SENSOR_DESCRIPTIONS: tuple[JackeryMeterHeadSensorDescription, ...] = (
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="input_power",
        field=FIELD_IN_PW,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_input_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_IN_PW)),
    ),
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="output_power",
        field=FIELD_OUT_PW,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_output_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_OUT_PW)),
    ),
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="communication_state",
        field=FIELD_COMM_STATE,
        transform=safe_int,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_communication_state",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_int(_get_prop(e, FIELD_COMM_STATE)),
    ),
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="charging_energy",
        field=FIELD_CHARGING_ENERGY,
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_charging_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_float(_get_prop(e, FIELD_CHARGING_ENERGY)),
    ),
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="discharging_energy",
        field=FIELD_DISCHARGING_ENERGY,
        transform=safe_float,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_discharging_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda e: safe_float(_get_prop(e, FIELD_DISCHARGING_ENERGY)),
    ),
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="communication_mode",
        field=FIELD_COMM_MODE,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_communication_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_COMM_MODE),
    ),
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ip_address",
        field=FIELD_IP,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_ip_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_IP),
    ),
    JackeryMeterHeadSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="mac_address",
        field=FIELD_MAC,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="meter_head_mac_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_MAC),
    ),
)

SMART_METER_SENSOR_DESCRIPTIONS: tuple[JackerySmartMeterSensorDescription, ...] = (
    JackerySmartMeterSensorDescription(
        key="device_temperature",
        field=FIELD_CT_TEMPERATURE_C,
        transform=safe_float,
        translation_key="smart_meter_device_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda entity: _smart_meter_value_fn(
            entity, entity.entity_description
        ),
    ),
    *(
        JackerySmartMeterSensorDescription(
            key=key,
            field=field,
            transform=safe_float,
            translation_key=f"smart_meter_{key}",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
            value_fn=lambda entity: _smart_meter_value_fn(
                entity, entity.entity_description
            ),
        )
        for key, field in (
            ("acc_l2_power", "l2power"),
            ("acc_l2_power_1", "l2power1"),
            ("acc_l2_power_2", "l2power2"),
            ("acc_l2_power_3", "l2power3"),
        )
    ),
    *(
        JackerySmartMeterSensorDescription(
            key=f"acc_{field}_raw",
            field=field,
            transform=safe_float,
            translation_key=f"smart_meter_acc_{field}_raw",
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            value_fn=lambda entity: _smart_meter_value_fn(
                entity, entity.entity_description
            ),
        )
        for field in (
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
        )
    ),
    *(
        JackerySmartMeterSensorDescription(
            key=key,
            field=positive,
            aliases=(positive,),
            negative_aliases=(negative,),
            transform=safe_float,
            translation_key=f"smart_meter_{key}",
            # pyrefly: ignore [unexpected-keyword]
            device_class=SensorDeviceClass.POWER,
            # pyrefly: ignore [unexpected-keyword]
            state_class=SensorStateClass.MEASUREMENT,
            # pyrefly: ignore [unexpected-keyword]
            native_unit_of_measurement=UnitOfPower.WATT,
            value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
        )
        for key, (positive, negative) in zip(
            (
                "additional_pv_net_power",
                "additional_pv_phase_1_power",
                "additional_pv_phase_2_power",
                "additional_pv_phase_3_power",
            ),
            CT_THIRD_PV_POWER_PAIRS,
            strict=True,
        )
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="power",
        field=FIELD_CT_POWER,
        aliases=(CT_TOTAL_POWER_PAIR[0],),
        negative_aliases=(CT_TOTAL_POWER_PAIR[1],),
        sum_fields=CT_POSITIVE_PHASE_POWER_FIELDS,
        negative_sum_fields=CT_NEGATIVE_PHASE_POWER_FIELDS,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="net_import_power",
        field=FIELD_CT_POWER,
        calculation="net_import",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_net_import_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="net_export_power",
        field=FIELD_CT_POWER,
        calculation="net_export",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_net_export_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="gross_phase_import_power",
        field=FIELD_CT_POWER,
        calculation="gross_import",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_gross_phase_import_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="gross_phase_export_power",
        field=FIELD_CT_POWER,
        calculation="gross_export",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_gross_phase_export_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="gross_phase_flow_power",
        field=FIELD_CT_POWER,
        calculation="gross_flow",
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_gross_phase_flow_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_power",
        field=FIELD_CT_POWER1,
        aliases=(CT_POSITIVE_PHASE_POWER_FIELDS[0],),
        negative_aliases=(CT_NEGATIVE_PHASE_POWER_FIELDS[0],),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_power",
        field=FIELD_CT_POWER2,
        aliases=(CT_POSITIVE_PHASE_POWER_FIELDS[1],),
        negative_aliases=(CT_NEGATIVE_PHASE_POWER_FIELDS[1],),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_power",
        field=FIELD_CT_POWER3,
        aliases=(CT_POSITIVE_PHASE_POWER_FIELDS[2],),
        negative_aliases=(CT_NEGATIVE_PHASE_POWER_FIELDS[2],),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="lifetime_import_energy",
        field=FIELD_CT_TOTAL_PHASE_ENERGY,
        aliases=(FIELD_CT_TOTAL_PHASE_ENERGY,),
        sum_fields=(
            FIELD_CT_A_PHASE_ENERGY,
            FIELD_CT_B_PHASE_ENERGY,
            FIELD_CT_C_PHASE_ENERGY,
        ),
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_lifetime_import_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="lifetime_export_energy",
        field=FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
        aliases=(FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,),
        sum_fields=(
            FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
            FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
            FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
        ),
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_lifetime_export_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_lifetime_import_energy",
        field=FIELD_CT_A_PHASE_ENERGY,
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_lifetime_import_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_lifetime_import_energy",
        field=FIELD_CT_B_PHASE_ENERGY,
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_lifetime_import_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_lifetime_import_energy",
        field=FIELD_CT_C_PHASE_ENERGY,
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_lifetime_import_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_lifetime_export_energy",
        field=FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_lifetime_export_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_lifetime_export_energy",
        field=FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_lifetime_export_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_lifetime_export_energy",
        field=FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
        transform=_div(1000),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_lifetime_export_energy",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.ENERGY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.TOTAL_INCREASING,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="voltage",
        field=FIELD_CT_VOLT,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_voltage",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.VOLTAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_voltage",
        field=FIELD_CT_VOLT1,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_voltage",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.VOLTAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_voltage",
        field=FIELD_CT_VOLT2,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_voltage",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.VOLTAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_voltage",
        field=FIELD_CT_VOLT3,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_voltage",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.VOLTAGE,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_current",
        field=FIELD_CT_CURRENT1,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_current",
        field=FIELD_CT_CURRENT2,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_current",
        field=FIELD_CT_CURRENT3,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_current",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.CURRENT,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="frequency",
        field=FIELD_CT_FREQUENCY,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_frequency",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.FREQUENCY,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="power_factor",
        field=FIELD_CT_POWER_FACTOR,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_power_factor",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER_FACTOR,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_power_factor",
        field=FIELD_CT_POWER_FACTOR1,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_power_factor",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER_FACTOR,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_power_factor",
        field=FIELD_CT_POWER_FACTOR2,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_power_factor",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER_FACTOR,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_power_factor",
        field=FIELD_CT_POWER_FACTOR3,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_power_factor",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.POWER_FACTOR,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="apparent_power",
        field=FIELD_CT_APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_apparent_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_apparent_power",
        field=FIELD_CT_APPARENT_POWER1,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_apparent_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_apparent_power",
        field=FIELD_CT_APPARENT_POWER2,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_apparent_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_apparent_power",
        field=FIELD_CT_APPARENT_POWER3,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_apparent_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.APPARENT_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="reactive_power",
        field=FIELD_CT_REACTIVE_POWER,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_reactive_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.REACTIVE_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfReactivePower.VOLT_AMPERE_REACTIVE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_1_reactive_power",
        field=FIELD_CT_REACTIVE_POWER1,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_1_reactive_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.REACTIVE_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfReactivePower.VOLT_AMPERE_REACTIVE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_2_reactive_power",
        field=FIELD_CT_REACTIVE_POWER2,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_2_reactive_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.REACTIVE_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfReactivePower.VOLT_AMPERE_REACTIVE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="phase_3_reactive_power",
        field=FIELD_CT_REACTIVE_POWER3,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_phase_3_reactive_power",
        # pyrefly: ignore [unexpected-keyword]
        device_class=SensorDeviceClass.REACTIVE_POWER,
        # pyrefly: ignore [unexpected-keyword]
        state_class=SensorStateClass.MEASUREMENT,
        # pyrefly: ignore [unexpected-keyword]
        native_unit_of_measurement=UnitOfReactivePower.VOLT_AMPERE_REACTIVE,
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="communication_mode",
        field=FIELD_COMM_MODE,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_communication_mode",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_COMM_MODE),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="ip_address",
        field=FIELD_IP,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_ip_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop(e, FIELD_IP),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="mac_address",
        field=FIELD_MAC,
        fallback_fields=(FIELD_DEVICE_SN, FIELD_DEVICE_ID),
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_mac_address",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _get_prop_any(
            e, FIELD_MAC, FIELD_DEVICE_SN, FIELD_DEVICE_ID
        ),
    ),
    JackerySmartMeterSensorDescription(
        # pyrefly: ignore [unexpected-keyword]
        key="fun_form",
        field=FIELD_CT_FUN_FORM,
        # pyrefly: ignore [unexpected-keyword]
        translation_key="smart_meter_fun_form",
        # pyrefly: ignore [unexpected-keyword]
        entity_category=EntityCategory.DIAGNOSTIC,
        # pyrefly: ignore [unexpected-keyword]
        entity_registry_enabled_default=False,
        value_fn=lambda e: _smart_meter_value_fn(e, e.entity_description),
    ),
)
