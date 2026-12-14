"""DataUpdateCoordinator for Jackery SolarVault.

Transport Layer Architecture (MANDATORY):
  Layer 3 = HTTP / Cloud API  -> PRIMARY login, cache, crypto, setters, data
  Layer 5 = MQTT/BLE/local MQTT -> local live data + command transports

Button command flow:
  _async_publish_command_ble_first() -> independent concurrent BLE/MQTT writes
  HTTP-backed setters stay on self.api.async_*(); app transport commands stay
  coordinator-owned and never gate the HTTP polling path.
"""

import asyncio
import base64
import binascii
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine, Hashable, Mapping, Sequence
import contextlib
import copy
from dataclasses import dataclass, field as dataclass_field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from email.utils import parsedate_to_datetime
from enum import StrEnum
from functools import partial, wraps
import hashlib
import importlib
import inspect
import json
from json import JSONDecodeError
import logging
import math
import operator
import random
import re
import sys
import time
from typing import (
    Any,
    ClassVar,
    Final,
    Literal,
    NoReturn,
    TypeVar,
    TypedDict,
    Unpack,
    cast,
)

from homeassistant.components.recorder.db_schema import Statistics, StatisticsMeta
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.recorder import get_instance, session_scope
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter, PowerConverter

from .client import DevicePeriodQuery, JackeryAuthError, JackeryError
from .client.api import JackeryApi, MqttSessionSnapshot
from .client.ble import BleFrameObservation, decrypt_binary_notify
from .client.daily_energy import (
    async_load_daily_cache,
    async_save_daily_cache,
    daily_delta,
    local_daily_signature,
    refresh_snapshot,
)
from .client.discovery_store import (
    async_load_discovery_cache,
    async_save_discovery_cache,
)
from .client.local_mqtt import JackeryLocalMqttClient
from .client.mqtt_push import JackeryMqttPushClient, MqttPublishOutcomeUnknownError
from .client.mqtt_session_store import async_save_mqtt_session
from .client.third_party_mqtt_codec import (
    decode_third_party_mqtt_config_body,
    encode_third_party_mqtt_field,
    stable_third_party_mqtt_token,
    third_party_mqtt_config_plaintext,
)
from .const import (
    ACTION_ID_AUTO_STANDBY,
    ACTION_ID_BIND_SMART_PART,
    ACTION_ID_CONTROL_SOCKET_PRIORITY,
    ACTION_ID_CONTROL_SOCKET_SWITCH,
    ACTION_ID_CT_PHASE,
    ACTION_ID_DEFAULT_PW,
    ACTION_ID_DELETE_STORM_ALERT,
    ACTION_ID_DEVICE_GET_OTA_PAGE_DATA,
    ACTION_ID_EPS_ENABLED,
    ACTION_ID_FOLLOW_METER_PW,
    ACTION_ID_GET_DEVICE_OTA_VERSION,
    ACTION_ID_GET_TIME_ZONE,
    ACTION_ID_MAX_FEED_GRID,
    ACTION_ID_MAX_OUT_PW,
    ACTION_ID_NOTIFY_DEVICE_CAN_OTA,
    ACTION_ID_NOTIFY_DEVICE_OTA_TOTAL_PAGE,
    ACTION_ID_OFF_GRID_DOWN,
    ACTION_ID_OFF_GRID_TIME,
    ACTION_ID_PORTABLE_ADD_CHARGE_PLAN,
    ACTION_ID_PORTABLE_CUSTOM_USE_BATTERY,
    ACTION_ID_PORTABLE_DELETE_CHARGE_PLAN,
    ACTION_ID_PORTABLE_GET_CHARGE_PLAN,
    ACTION_ID_PORTABLE_GET_WIFI_CONFIG,
    ACTION_ID_PORTABLE_NOTIFY_CAN_OTA,
    ACTION_ID_PORTABLE_NOTIFY_OTA_TOTAL_PAGE,
    ACTION_ID_PORTABLE_OTA_PAGE_DATA,
    ACTION_ID_PORTABLE_OTA_VERSION,
    ACTION_ID_PORTABLE_SEND_TIME_ZONE,
    ACTION_ID_PORTABLE_UPDATE_CHARGE_PLAN,
    ACTION_ID_QUERY_COMBINE_DATA,
    ACTION_ID_QUERY_DEVICE_PROPERTY,
    ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
    ACTION_ID_QUERY_WEATHER_PLAN,
    ACTION_ID_QUERY_WIFI_CONFIG,
    ACTION_ID_READ_WIFI_LIST,
    ACTION_ID_REBOOT_DEVICE,
    ACTION_ID_SEND_TIME_ZONE,
    ACTION_ID_SET_THIRD_PARTY_MQTT_CONFIG,
    ACTION_ID_SOC_LIMITS,
    ACTION_ID_STANDBY,
    ACTION_ID_STORM_MINUTES,
    ACTION_ID_STORM_WARNING,
    ACTION_ID_SUBDEVICE_3014,
    ACTION_ID_SUBDEVICE_3031,
    ACTION_ID_SUBDEVICE_3032,
    ACTION_ID_SUBDEVICE_3033,
    ACTION_ID_SUBDEVICE_3037,
    ACTION_ID_SYNC_GRID_STANDARD,
    ACTION_ID_SYNC_MQTT_CONNECT_INFO,
    ACTION_ID_TEMP_UNIT,
    ACTION_ID_TIMER_TASK_ADD,
    ACTION_ID_TIMER_TASK_DELETE,
    ACTION_ID_TIMER_TASK_READ,
    ACTION_ID_TIMER_TASK_UPDATE,
    ACTION_ID_UNBIND_SMART_PART,
    ACTION_ID_WORK_MODEL,
    APP_CHART_LABELS,
    APP_CHART_SERIES_Y,
    APP_CHART_SERIES_Y1,
    APP_CHART_SERIES_Y2,
    APP_CHART_STAT_METRICS,
    APP_DAY_CHART_BUCKET_LABEL,
    APP_DEVICE_STAT_BATTERY_CHARGE,
    APP_DEVICE_STAT_BATTERY_DISCHARGE,
    APP_DEVICE_STAT_BATTERY_TO_AC,
    APP_DEVICE_STAT_BATTERY_TO_GRID,
    APP_DEVICE_STAT_EPS_INPUT,
    APP_DEVICE_STAT_EPS_OUTPUT,
    APP_DEVICE_STAT_ONGRID_INPUT,
    APP_DEVICE_STAT_ONGRID_OUTPUT,
    APP_DEVICE_STAT_ONGRID_TO_BATTERY,
    APP_DEVICE_STAT_PV_ENERGY,
    APP_DEVICE_STAT_PV_TO_BATTERY,
    APP_DEVICE_STAT_PV_TO_ONGRID,
    APP_PERIOD_DATE_TYPES,
    APP_REQUEST_BEGIN_DATE,
    APP_REQUEST_DATE_TYPE,
    APP_REQUEST_END_DATE,
    APP_REQUEST_META,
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
    APP_STAT_TODAY_BATTERY_DISCHARGE,
    APP_STAT_TODAY_BATTERY_ENERGY,
    APP_STAT_TODAY_GENERATION,
    APP_STAT_TODAY_GRID_IMPORT_ENERGY,
    APP_STAT_TODAY_HOME_LOAD_ENERGY,
    APP_STAT_TODAY_SOLAR_ENERGY,
    APP_STAT_TOTAL_CHARGE,
    APP_STAT_TOTAL_CT_INPUT_ENERGY,
    APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
    APP_STAT_TOTAL_DISCHARGE,
    APP_STAT_TOTAL_HOME_ENERGY,
    APP_STAT_TOTAL_IN_EPS_ENERGY,
    APP_STAT_TOTAL_IN_GRID_ENERGY,
    APP_STAT_TOTAL_OUT_EPS_ENERGY,
    APP_STAT_TOTAL_OUT_GRID_ENERGY,
    APP_STAT_TOTAL_SOLAR_ENERGY,
    APP_STAT_TOTAL_TREND_CHARGE_ENERGY,
    APP_STAT_TOTAL_TREND_DISCHARGE_ENERGY,
    APP_STAT_UNIT,
    APP_TODAY_ENERGY_SOURCE_META,
    BATTERY_PACK_HINT_KEYS,
    BLE_AES_KEY_LENGTHS,
    BLE_COMMAND_CONNECT_TIMEOUT_SEC,
    BLE_CONNECT_BACKOFF_INITIAL_SEC,
    BLE_CONNECT_BACKOFF_MAX_SEC,
    CONF_ENABLE_BLE_TRANSPORT,
    CONF_ENABLE_DERIVED_HOME_ENERGY_FALLBACK,
    CONF_ENABLE_MONTH_STATISTICS,
    CONF_ENABLE_PAYLOAD_DEBUG_LOG,
    CONF_ENABLE_UNREDACTED_DEBUG,
    CONF_ENABLE_WEEK_STATISTICS,
    CONF_ENABLE_YEAR_STATISTICS,
    CONF_THIRD_PARTY_MQTT_IP,
    CONF_THIRD_PARTY_MQTT_PASSWORD,
    CONF_THIRD_PARTY_MQTT_PORT,
    CONF_THIRD_PARTY_MQTT_TOKEN,
    CONF_THIRD_PARTY_MQTT_USERNAME,
    COORDINATOR_UPDATE_TIMEOUT_SEC,
    CT_LIVE_ENERGY_UNITS_PER_KWH,
    CT_METER_KEYS,
    CT_STAT_TYPE_L1,
    CT_STAT_TYPE_L2,
    CUSTOM_USE_BATTERY_BC_OFFSET,
    DATE_TYPE_DAY,
    DATE_TYPE_HOUR,
    DATE_TYPE_MONTH,
    DATE_TYPE_WEEK,
    DATE_TYPE_YEAR,
    DEFAULT_BLE_ACK_TIMEOUT_SEC,
    DEFAULT_ENABLE_BLE_TRANSPORT,
    DEFAULT_ENABLE_DERIVED_HOME_ENERGY_FALLBACK,
    DEFAULT_ENABLE_MONTH_STATISTICS,
    DEFAULT_ENABLE_WEEK_STATISTICS,
    DEFAULT_ENABLE_YEAR_STATISTICS,
    DEFAULT_THIRD_PARTY_MQTT_PORT,
    DEFAULT_THIRD_PARTY_MQTT_TOKEN,
    DIAGNOSTICS_SCHEMA_VERSION,
    DISCOVERY_SOURCE_LEGACY_BIND_LIST,
    DISCOVERY_SOURCE_SYSTEM_LIST,
    DOMAIN,
    FIELD_ACCESSORIES,
    FIELD_ACC_CT_BODY,
    FIELD_ACTION_ID,
    FIELD_ACTION_TYPE,
    FIELD_ALARM_ID,
    FIELD_ALERT_ID,
    FIELD_AUTO_STANDBY,
    FIELD_BATTERIES,
    FIELD_BATTERY_PACK,
    FIELD_BATTERY_PACKS,
    FIELD_BATTERY_PACKS_UNDERSCORE,
    FIELD_BATTERY_PACK_LIST,
    FIELD_BAT_IN_PW,
    FIELD_BAT_NUM,
    FIELD_BAT_OUT_PW,
    FIELD_BAT_SOC,
    FIELD_BIND_ID,
    FIELD_BIND_KEY,
    FIELD_BLUETOOTH_KEY,
    FIELD_BODY,
    FIELD_CELL_TEMP,
    FIELD_CHARGE_PLAN_PW,
    FIELD_CHARGING_ENERGY,
    FIELD_CID,
    FIELD_CIR,
    FIELD_CMD,
    FIELD_COLLECTORS,
    FIELD_COMPANY_NAME,
    FIELD_CONTROL_ALLOWED,
    FIELD_COUNTRY,
    FIELD_COUNTRY_CODE,
    FIELD_CT_APPARENT_POWER,
    FIELD_CT_APPARENT_POWER1,
    FIELD_CT_APPARENT_POWER2,
    FIELD_CT_APPARENT_POWER3,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_A_NEGATIVE_PHASE_POWER,
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_A_PHASE_POWER,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_POWER,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_B_PHASE_POWER,
    FIELD_CT_CURRENT,
    FIELD_CT_CURRENT1,
    FIELD_CT_CURRENT2,
    FIELD_CT_CURRENT3,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_NEGATIVE_PHASE_POWER,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_C_PHASE_POWER,
    FIELD_CT_FREQUENCY,
    FIELD_CT_POWER,
    FIELD_CT_POWER1,
    FIELD_CT_POWER2,
    FIELD_CT_POWER3,
    FIELD_CT_POWER_FACTOR,
    FIELD_CT_POWER_FACTOR1,
    FIELD_CT_POWER_FACTOR2,
    FIELD_CT_POWER_FACTOR3,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_POWER,
    FIELD_CT_VOLT,
    FIELD_CT_VOLT1,
    FIELD_CT_VOLT2,
    FIELD_CT_VOLT3,
    FIELD_CURRENCY,
    FIELD_CURRENCY_CODE,
    FIELD_CURRENT_VERSION,
    FIELD_DATA,
    FIELD_DEFAULT_PW,
    FIELD_DEVICES,
    FIELD_DEVICE_CODE,
    FIELD_DEVICE_ID,
    FIELD_DEVICE_NAME,
    FIELD_DEVICE_SN,
    FIELD_DEVICE_TYPE,
    FIELD_DEV_ID,
    FIELD_DEV_MODEL,
    FIELD_DEV_SN,
    FIELD_DEV_TYPE,
    FIELD_DISCHARGING_ENERGY,
    FIELD_DYNAMIC_OR_SINGLE,
    FIELD_ENERGY_PLAN_PW,
    FIELD_GRID_IN_PW,
    FIELD_GRID_OUT_PW,
    FIELD_GRID_STANDARD,
    FIELD_HOST,
    FIELD_ICON,
    FIELD_ICON_PATH,
    FIELD_ID,
    FIELD_IDX,
    FIELD_INTEGRATOR_ENABLED,
    FIELD_IN_GRID_SIDE_PW,
    FIELD_IN_ONGRID_PW,
    FIELD_IN_PW,
    FIELD_IP,
    FIELD_IS_AUTO_STANDBY,
    FIELD_IS_CLOUD,
    FIELD_IS_FIRMWARE_UPGRADE,
    FIELD_IS_FOLLOW_METER_PW,
    FIELD_LATITUDE,
    FIELD_LOGIN_ALLOWED,
    FIELD_LONGITUDE,
    FIELD_MAX_FEED_GRID,
    FIELD_MAX_GRID_STD_PW,
    FIELD_MAX_OUT_PW,
    FIELD_MESSAGE_TYPE,
    FIELD_MINS_INTERVAL,
    FIELD_MODEL_CODE,
    FIELD_NAME,
    FIELD_OFF_GRID_DOWN,
    FIELD_OFF_GRID_TIME,
    FIELD_ONLINE,
    FIELD_ONLINE_STATUS,
    FIELD_OP,
    FIELD_OTHER_LOAD_PW,
    FIELD_OUT_GRID_SIDE_PW,
    FIELD_OUT_ONGRID_PW,
    FIELD_OUT_PW,
    FIELD_PACK_LIST,
    FIELD_PLATFORM_COMPANY_ID,
    FIELD_PLUGS,
    FIELD_POWER_BODY,
    FIELD_POWER_PRICE_RESOURCE,
    FIELD_PRODUCT_MODEL,
    FIELD_PV1,
    FIELD_PV2,
    FIELD_PV3,
    FIELD_PV4,
    FIELD_PV_NAME,
    FIELD_PV_PW,
    FIELD_RB,
    FIELD_REBOOT,
    FIELD_SAFETY,
    FIELD_SCAN_NAME,
    FIELD_SCHE_PHASE,
    FIELD_SINGLE_CURRENCY,
    FIELD_SINGLE_CURRENCY_CODE,
    FIELD_SINGLE_PRICE,
    FIELD_SN,
    FIELD_SOC,
    FIELD_SOCKET_PRIORITY,
    FIELD_SOC_CHARGE_LIMIT,
    FIELD_SOC_CHG_LIMIT,
    FIELD_SOC_DISCHARGE_LIMIT,
    FIELD_SOC_DISCHG_LIMIT,
    FIELD_SOC_FORCE_CHG,
    FIELD_STACK_IN_PW,
    FIELD_STACK_OUT_PW,
    FIELD_STORM,
    FIELD_SUB_DEVICE,
    FIELD_SUB_DEVICES,
    FIELD_SUB_TYPE,
    FIELD_SW,
    FIELD_SWITCH,
    FIELD_SWITCH_STATE,
    FIELD_SW_EPS,
    FIELD_SW_EPS_IN_PW,
    FIELD_SW_EPS_OUT_PW,
    FIELD_SW_EPS_STATE,
    FIELD_SYSTEM_ID,
    FIELD_SYSTEM_NAME,
    FIELD_SYSTEM_REGION,
    FIELD_SYS_ALERT_COUNT,
    FIELD_SYS_SWITCH,
    FIELD_TARGET_MODULE_VERSION,
    FIELD_TARGET_VERSION,
    FIELD_TASK_TYPE,
    FIELD_TEMP_UNIT,
    FIELD_THIRD_PARTY_MQTT_ENABLE,
    FIELD_THIRD_PARTY_MQTT_IP,
    FIELD_THIRD_PARTY_MQTT_PASSWORD,
    FIELD_THIRD_PARTY_MQTT_PORT,
    FIELD_THIRD_PARTY_MQTT_TOKEN,
    FIELD_THIRD_PARTY_MQTT_USERNAME,
    FIELD_TIMESTAMP,
    FIELD_TIMEZONE,
    FIELD_TODAY_ENERGY,
    FIELD_TOTAL_ENERGY,
    FIELD_TS,
    FIELD_TYPE_NAME,
    FIELD_UNBIND,
    FIELD_UO,
    FIELD_UPDATES,
    FIELD_UPDATE_CONTENT,
    FIELD_UPDATE_STATUS,
    FIELD_UPGRADE_TYPE,
    FIELD_VERSION,
    FIELD_WNAME,
    FIELD_WORK_MODEL,
    FIELD_WPC,
    FIELD_WPS,
    JACKERY_LIVE_ENERGY_UNITS_PER_KWH,
    LOCAL_DAILY_LIFETIME_METRICS,
    MAIN_PROPERTY_ALIAS_PAIRS,
    MQTT_ACTION_IDS_ALARM,
    MQTT_ACTION_IDS_COMBINE,
    MQTT_ACTION_IDS_DEVICE_PROPERTY,
    MQTT_ACTION_IDS_SCHEDULE,
    MQTT_ACTION_IDS_SUBDEVICE,
    MQTT_APP_CONFLICT_PAUSE_SEC,
    MQTT_AUTH_FAILURE_RCS,
    MQTT_CMD_BIND_SMART_PART,
    MQTT_CMD_CONTROL_COMBINE,
    MQTT_CMD_CONTROL_SUB_DEVICE,
    MQTT_CMD_DEVICE_GET_OTA_PAGE_DATA,
    MQTT_CMD_DEVICE_PROPERTY_CHANGE,
    MQTT_CMD_DOWNLOAD_DEVICE_SCHEDULE,
    MQTT_CMD_GET_DEVICE_OTA_VERSION,
    MQTT_CMD_GET_TIME_ZONE,
    MQTT_CMD_NONE,
    MQTT_CMD_NOTIFY_DEVICE_CAN_OTA,
    MQTT_CMD_NOTIFY_DEVICE_OTA_TOTAL_PAGE,
    MQTT_CMD_QUERY_COMBINE_DATA,
    MQTT_CMD_QUERY_DEVICE_PROPERTY,
    MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
    MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG,
    MQTT_CMD_QUERY_WEATHER_PLAN,
    MQTT_CMD_QUERY_WIFI_CONFIG,
    MQTT_CMD_READ_WIFI_LIST,
    MQTT_CMD_SEND_TIME_ZONE,
    MQTT_CMD_SYNC_GRID_STANDARD,
    MQTT_CMD_SYNC_MQTT_CONNECT_INFO,
    MQTT_CMD_THIRD_PARTY_MQTT_CONFIG,
    MQTT_CMD_UNBIND_SMART_PART,
    MQTT_CMD_UPLOAD_DEVICE_ALERT,
    MQTT_CONNECT_BACKOFF_STEPS_SEC,
    MQTT_CREDENTIAL_CLIENT_ID,
    MQTT_CREDENTIAL_PASSWORD,
    MQTT_CREDENTIAL_USERNAME,
    MQTT_CREDENTIAL_USER_ID,
    MQTT_HOST,
    MQTT_LIVE_THRESHOLD_SEC,
    MQTT_MESSAGE_BIND_SMART_ACCESSORY,
    MQTT_MESSAGE_CANCEL_WEATHER_ALERT,
    MQTT_MESSAGE_CONTROL_COMBINE,
    MQTT_MESSAGE_CONTROL_SUB_DEVICE,
    MQTT_MESSAGE_DELETE_ELECTRICITY_STRATEGY,
    MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
    MQTT_MESSAGE_DOWNLOAD_DEVICE_SCHEDULE,
    MQTT_MESSAGE_INSERT_ELECTRICITY_STRATEGY,
    MQTT_MESSAGE_QUERY_CIRCUIT_PROPERTY,
    MQTT_MESSAGE_QUERY_COMBINE_DATA,
    MQTT_MESSAGE_QUERY_CURRENT_ELECTRICITY_STRATEGY,
    MQTT_MESSAGE_QUERY_DEVICE_PROPERTY,
    MQTT_MESSAGE_QUERY_ELECTRICITY_STRATEGY,
    MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
    MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG,
    MQTT_MESSAGE_QUERY_TOU_SCHEDULE,
    MQTT_MESSAGE_QUERY_WEATHER_PLAN,
    MQTT_MESSAGE_QUERY_WIFI_CONFIG,
    MQTT_MESSAGE_REMOVE_SMART_ACCESSORY,
    MQTT_MESSAGE_SEND_WEATHER_ALERT,
    MQTT_MESSAGE_SET_BATTERY_BOUNDARY,
    MQTT_MESSAGE_THIRD_PARTY_MQTT_CONFIG,
    MQTT_MESSAGE_TOU_SCHEDULE,
    MQTT_MESSAGE_UPDATE_ELECTRICITY_STRATEGY,
    MQTT_MESSAGE_UPLOAD_COMBINE_DATA,
    MQTT_MESSAGE_UPLOAD_DEVICE_ALERT,
    MQTT_MESSAGE_UPLOAD_INCREMENTAL_COMBINE_DATA,
    MQTT_MESSAGE_UPLOAD_SUBDEVICE_INCREMENTAL_PROPERTY,
    MQTT_MESSAGE_UPLOAD_WEATHER_PLAN,
    MQTT_PORT,
    MQTT_RECONNECT_THROTTLE_SEC,
    MQTT_SESSION_MAC_ID,
    MQTT_TOPIC_COMMAND,
    MQTT_TOPIC_PREFIX,
    MQTT_TRANSIENT_BACKOFF_STEPS_SEC,
    NON_BATTERY_SUBDEVICE_TYPES,
    PACK_FIELD_LAST_SEEN_AT,
    PAYLOAD_AIEMS_ENERGY_PREDICTION,
    PAYLOAD_ALARM,
    PAYLOAD_BATTERY_BOUNDARY,
    PAYLOAD_BATTERY_PACKS,
    PAYLOAD_BATTERY_TRENDS,
    PAYLOAD_CIRCUIT_PROPERTY,
    PAYLOAD_CT_METER,
    PAYLOAD_DEBUG_LOGGER_NAME,
    PAYLOAD_DEBUG_LOG_FILENAME,
    PAYLOAD_DEVICE,
    PAYLOAD_DEVICE_ALERT,
    PAYLOAD_DEVICE_META,
    PAYLOAD_DEVICE_STATISTIC,
    PAYLOAD_DISCOVERY,
    PAYLOAD_DISCOVERY_SOURCE,
    PAYLOAD_DYNAMIC_PRICE,
    PAYLOAD_ELECTRICITY_STRATEGY,
    PAYLOAD_HOME_TRENDS,
    PAYLOAD_HTTP_PROPERTIES,
    PAYLOAD_LOCAL_DAILY_ENERGY,
    PAYLOAD_LOCATION,
    PAYLOAD_METER_HEADS,
    PAYLOAD_MQTT_CONNECT_INFO,
    PAYLOAD_MQTT_LAST,
    PAYLOAD_NOTICE,
    PAYLOAD_OTA,
    PAYLOAD_PRICE,
    PAYLOAD_PRICE_HISTORY_CONFIG,
    PAYLOAD_PRICE_SOURCES,
    PAYLOAD_PROPERTIES,
    PAYLOAD_PV_TRENDS,
    PAYLOAD_SMART_MODE,
    PAYLOAD_SMART_PLUGS,
    PAYLOAD_SMART_SCHEDULE,
    PAYLOAD_STATISTIC,
    PAYLOAD_SUBDEVICES,
    PAYLOAD_SYSTEM,
    PAYLOAD_SYSTEM_META,
    PAYLOAD_TASK_PLAN,
    PAYLOAD_THIRD_PARTY_MQTT_CONFIG,
    PAYLOAD_TIMEZONE_CONFIG,
    PAYLOAD_TOU_SCHEDULE,
    PAYLOAD_VERIFIED_DAY_STATISTICS,
    PAYLOAD_WEATHER_PLAN,
    PAYLOAD_WIFI_CONFIG,
    PAYLOAD_WIFI_LIST,
    POLL_WATCHDOG_CHECK_INTERVAL_SEC,
    POLL_WATCHDOG_MIN_STALL_SEC,
    POLL_WATCHDOG_STALL_FACTOR,
    PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID,
    PRESERVED_FAST_PAYLOAD_KEYS,
    PRICE_CONFIG_INTERVAL_SEC,
    REPAIR_ISSUE_DEVICE_NOT_ACTIVATED,
    REPAIR_TRANSLATION_DEVICE_NOT_ACTIVATED,
    SHELLY_CONTROL_ACTION_OFF,
    SHELLY_CONTROL_ACTION_ON,
    SHELLY_CONTROL_FUNCTION_SWITCH,
    SLOW_METRICS_INTERVAL_SEC,
    SMART_METER_SUBTYPE,
    SOLAR_VAULT_HEAD_UNIT_MODEL_CODE,
    SUBDEVICE_DEV_TYPE_BATTERY_PACK,
    SUBDEVICE_DEV_TYPE_BREAKER,
    SUBDEVICE_DEV_TYPE_COMBO,
    SUBDEVICE_DEV_TYPE_CT,
    SUBDEVICE_DEV_TYPE_METER,
    SUBDEVICE_DEV_TYPE_METER_HEAD,
    SUBDEVICE_DEV_TYPE_SOCKET,
    SUBDEVICE_FIELD_LAST_SEEN_AT,
    SUBDEVICE_HINT_KEYS,
    SUBDEVICE_MAIN_MIRROR_KEYS,
    SUBDEVICE_ONLY_PROPERTY_KEYS,
    SUBDEVICE_SCAN_NAME_DEV_TYPES,
    SUBDEVICE_TYPE_SMART_METER,
    SUBDEVICE_TYPE_SMOKE,
    SUBDEVICE_TYPE_TEMP_HUMIDITY,
    SUBDEVICE_TYPE_WATER_LEAK,
    SYSTEM_INFO_CACHE_MAX_AGE_SEC,
    SYSTEM_INFO_KEYS,
    TIMER_TASK_ACTION_READ,
    TIMER_TASK_TYPE_CUSTOM_MODE,
    TIMER_TASK_TYPE_SMART_PLUG,
    TIMER_TASK_TYPE_TIME_ELEC,
    _STATISTICS_BACKFILL_STORE_KEY,
    _STATISTICS_BACKFILL_STORE_VERSION,
    _THIRD_PARTY_MQTT_CONFIG_KEYS,
)
from .filters import (
    LIVE_PROPERTY_ALIAS_PAIRS,
    sanitize_main_properties,
    sync_property_aliases,
)
from .guards import guard_lifetime_totals
from .ingest import (
    TransportSource,
    ingest_observation,
    is_blank,
    is_periodic_section,
    local_period_total_supersedes_cloud,
    merge_live_properties,
)
from .models import BleProcessDisposition, FieldProvenance, Observation, ProvenanceKey
from .util import (
    WHOLE_INT_TEXT_RE,
    StatisticRow,
    app_chart_period_meta,
    app_month_request_kwargs,
    app_period_request_kwargs,
    app_year_request_kwargs,
    append_payload_debug_lines,
    apply_year_month_backfill,
    attach_calculated_savings_metadata,
    chart_series_debug,
    chart_value_for_day,
    circuit_id,
    config_entry_bool_option,
    config_entry_str_option,
    day_power_energy_points,
    day_power_series_key,
    effective_period_total_value,
    first_nonblank_int,
    historical_day_payload_from_sources,
    iter_calendar_months,
    iter_calendar_weeks,
    iter_calendar_years,
    jackery_dev_mode_enabled,
    local_mqtt_opt_in,
    parse_utc_datetime,
    plan_statistic_day_reconcile,
    safe_bool,
    safe_float,
    safe_int,
    smart_plug_identity_aliases,
    smart_plug_serial,
    smart_plug_serial_aliases,
    sorted_smart_plugs,
    stable_subdevice_key,
    statistics_http_backfill_dates,
    sub_device_serial,
    supplement_pv_day_curve,
    trend_series_points,
    utc_now,
    year_payload_appears_current_month_only,
    year_payload_omits_earlier_months,
)

# Python 3.14 evaluates these concrete types when inspect.signature, annotationlib
# or unittest.mock reads coordinator annotations. Keep their imports at runtime;
# the lightweight BLE observation type does not load the optional BLE transport.
_LOGGER = logging.getLogger(__name__)
_MQTT_V5_REASON_CODE_MIN = 128
_LAYER5_STOP_RECORD_FIELDS = 2
_MIN_CORROBORATING_OBSERVATIONS = 2
_SOC_PERCENT_MAX = 100
_POLL_OVERRUN_WARNING_SEC = 10.0
_EPOCH_MILLISECONDS_THRESHOLD = 10_000
_LOCAL_MQTT_SIGNATURE_FIELDS = 6
_HttpCallKey = TypeVar("_HttpCallKey", bound=Hashable)
type _HttpPayload = Any
type _CachePayload = Any
#: Dedicated payload-debug channel. Capture is an explicit entry option or follows
#: the logger's effective DEBUG level, including an inherited parent level. The
#: emitted JSONL remains bounded and mandatorily redacted.
_PAYLOAD_DEBUG_LOGGER = logging.getLogger(PAYLOAD_DEBUG_LOGGER_NAME)
_BACKGROUND_TASK_STOP_TIMEOUT_SEC = 2.0


def _payload_debug_capture_enabled(entry: object | None = None) -> bool:
    """Return whether payload JSONL capture is explicitly active."""
    return _PAYLOAD_DEBUG_LOGGER.isEnabledFor(logging.DEBUG) or (
        entry is not None
        and (
            config_entry_bool_option(entry, CONF_ENABLE_PAYLOAD_DEBUG_LOG, False)
            or config_entry_bool_option(entry, CONF_ENABLE_UNREDACTED_DEBUG, False)
        )
    )


#: PV channel property blocks addressed by 0-based index for per-input renames.
_PV_CHANNEL_FIELDS: tuple[str, ...] = (FIELD_PV1, FIELD_PV2, FIELD_PV3, FIELD_PV4)

# Home Assistant schedules DataUpdateCoordinator intervals after a refresh
# returns and adds up to roughly half a second of stagger. Reserve 1.5 seconds
# from the configured 15-second start-to-start budget: 0.5 s for HA's stagger
# plus 1 s for cancellation and ordinary event-loop scheduling latency. Spend
# only the remaining time in the follow-up timer. A strictly positive minimum
# is required because DataUpdateCoordinator treats timedelta(0) as "disabled".

# HomeCmdAction msgId/bleMsgType pairs from
# docs/source-of-truth/jackery_command_catalog_v2.csv. Portable commands use a
# different frame family and therefore never match this Home-only set.
_HOME_BLE_COMMAND_PAIRS: Final[frozenset[tuple[int, int]]] = frozenset({
    (3001, 1),
    (3002, 2),
    (3003, 3),
    (3004, 22),
    (3005, 99),
    (3006, 100),
    (3007, 101),
    (3008, 102),
    (3009, 103),
    (3010, 105),
    (3011, 106),
    (3012, 108),
    (3013, 109),
    (3014, 110),
    (3015, 112),
    (3016, 112),
    (3017, 112),
    (3018, 112),
    (3019, 120),
    (3020, 23),
    (3021, 121),
    (3022, 0),
    (3023, 0),
    (3024, 111),
    (3025, 111),
    (3026, 111),
    (3027, 121),
    (3028, 0),
    (3029, 121),
    (3030, 0),
    (3031, 110),
    (3032, 110),
    (3033, 110),
    (3034, 0),
    (3035, 0),
    (3036, 0),
    (3037, 110),
    (3038, 0),
    (3039, 121),
    (3040, 121),
    (3041, 121),
    (3042, 122),
    (3043, 121),
    (3044, 121),
    (3045, 124),
    (3046, 113),
    (3047, 114),
})

# Read queries answer with data frames instead of command ACKs. Their BLE
# writes must not wait for an ACK; the independent receive path ingests the
# answer when it arrives.
_BLE_DATA_RESPONSE_MSG_TYPES: Final[frozenset[int]] = frozenset({
    MQTT_CMD_QUERY_DEVICE_PROPERTY,
    MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
    MQTT_CMD_QUERY_COMBINE_DATA,
})
# These commands have no supported BLE delivery contract here. Third-Party
# MQTT configuration belongs to the MQTT layer.
_BLE_UNSUPPORTED_MSG_TYPES: Final[frozenset[int]] = frozenset({
    0,
    MQTT_CMD_QUERY_WEATHER_PLAN,
    MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG,
    MQTT_CMD_THIRD_PARTY_MQTT_CONFIG,
})
_BLE_DELIVERY_RESULT_CACHE_SIZE: Final = 4096


#: Section prefixes whose chart ``y``/``y1``..``y6`` series are PV *generation*
#: curves (solar produced energy). Only PV stat/trends qualify: per the
#: source-of-truth chart glossary the battery/onGrid/eps/ct ``y`` series are
#: directional charge/discharge / in/out-grid magnitudes (out of scope), and the
#: symmetry section carries a documented negative ``n`` branch.
GENERATION_SECTION_PREFIXES: frozenset[str] = frozenset({
    APP_SECTION_PV_STAT,
    APP_SECTION_PV_TRENDS,
})

_DAY_TREND_SOURCE_BY_METRIC_KEY: Final[dict[str, tuple[str, str]]] = {
    # Home energy exists only as a system trend. PV and battery day curves
    # must use their device-stat endpoints: the system trend variants are
    # optional/sparser and previously won merely because they were non-empty,
    # producing tiny Recorder buckets while the full device curve was ignored.
    "home_energy": (PAYLOAD_HOME_TRENDS, APP_STAT_TOTAL_HOME_ENERGY),
}
# Days the device endpoint no longer serves (``data: null`` beyond ~90 days in
# the payload logs) are read from the system curve, which carries the identical
# 5-minute samples (same labels and values on overlapping days, 2026-08-26/27).
# Only as a fallback: the device curve (with PV1-4) always wins when present.
# Maps section -> (api method, series keys, (system total -> device total)).
_SYSTEM_DAY_CURVE_FALLBACK: Final[
    dict[str, tuple[str, tuple[str, ...], tuple[tuple[str, str], ...]]]
] = {
    APP_SECTION_PV_STAT: (
        "async_get_pv_trends",
        (APP_CHART_SERIES_Y,),
        ((APP_STAT_TOTAL_SOLAR_ENERGY, APP_STAT_TOTAL_SOLAR_ENERGY),),
    ),
    APP_SECTION_BATTERY_STAT: (
        "async_get_battery_trends",
        (APP_CHART_SERIES_Y1, APP_CHART_SERIES_Y2),
        (
            (APP_STAT_TOTAL_TREND_CHARGE_ENERGY, APP_STAT_TOTAL_CHARGE),
            (APP_STAT_TOTAL_TREND_DISCHARGE_ENERGY, APP_STAT_TOTAL_DISCHARGE),
        ),
    ),
}


def exception_debug_message(err: BaseException) -> str:
    """Return a useful debug message for exceptions with empty ``str(err)``."""
    return f"{type(err).__name__}: {err or "(no message)"}"


def _stable_payload_debug_signature(event: dict[str, Any]) -> str:
    """Return a content-only signature for payload-debug dedup.

    Per-message identifiers (``id``, ``timestamp``, ``messageId``) and
    the optional ``entry_id`` annotation change for every record but
    do not represent new information about the device. They are
    excluded from the signature so a stream of identical telemetry
    payloads collapses into one log line per actually-changed value.
    """
    payload = event.get("payload") or {}
    body = payload.get("body") if isinstance(payload, dict) else None
    if isinstance(body, dict):
        body_sig: Any = {k: v for k, v in body.items() if k != "messageId"}
    else:
        body_sig = body
    response = (
        event.get("response") if isinstance(event.get("response"), dict) else None
    )
    response_data = (
        response.get("data")
        if response is not None and isinstance(response.get("data"), dict)
        else response.get("data")
        if response is not None
        else None
    )
    return json.dumps(
        [
            event.get("kind"),
            event.get("topic") or event.get("path"),
            payload.get("messageType") if isinstance(payload, dict) else None,
            body_sig,
            event.get("body_type"),
            event.get("data_type"),
            event.get("response_data_type"),
            event.get("status"),
            response_data,
        ],
        sort_keys=True,
        default=str,
    )


def _slow_fetch_failure_log_level(
    err: JackeryError,
    *,
    suppressed: bool,
) -> int:
    """Return the HA log level for one cached slow-endpoint failure.

    Shelly Cloud realtime is a third-party (L5-class) enrichment. Its
    failures must stay at WARNING even when suppressed/backed-off so
    the user can see third-party connectivity issues in default logs.
    """
    # Check for a Shelly realtime fetch error. The cache key is not passed here,
    # The caller doesn't pass cache_key, so we infer from the error message.
    err_text = str(err).lower()
    is_shelly_realtime = "shelly_realtime" in err_text or "realtime-power" in err_text
    if is_shelly_realtime:
        return logging.WARNING
    if suppressed or isinstance(err.__cause__, TimeoutError):
        return logging.DEBUG
    return logging.WARNING


def _load_mqtt_push_client() -> type[Any]:
    """Import the optional MQTT client module outside the event loop."""
    module = importlib.import_module(".client.mqtt_push", __package__)
    return cast("type[Any]", module.JackeryMqttPushClient)


_STATISTICS_BACKFILL_STORE_DEVICES = "devices"
_MONTHS_PER_YEAR = 12


class BackfillStatus(StrEnum):
    """Serializable lifecycle states for one statistics backfill bucket."""

    PENDING = "pending"
    RETRYABLE = "retryable"
    IMPORTED = "imported"


def _backfill_period_is_closed(
    date_type: str,
    period_start: date,
    *,
    today: date,
) -> bool:
    """Return whether a calendar bucket can no longer receive source data."""
    if date_type == DATE_TYPE_WEEK:
        period_end = period_start + timedelta(days=6)
    elif date_type == DATE_TYPE_MONTH:
        next_period = (
            period_start.replace(year=period_start.year + 1, month=1, day=1)
            if period_start.month == _MONTHS_PER_YEAR
            else period_start.replace(month=period_start.month + 1, day=1)
        )
        period_end = next_period - timedelta(days=1)
    elif date_type == DATE_TYPE_YEAR:
        period_end = date(period_start.year, 12, 31)
    else:
        return False
    return period_end < today


def _normalize_backfill_status(
    value: object,
    *,
    closed: bool,
) -> BackfillStatus:
    """Map legacy/transient cache values onto the durable state contract."""
    try:
        status = BackfillStatus(str(value))
    except (TypeError, ValueError):  # fmt: skip
        if value in {
            "auth_error",
            "deferred",
            "empty_ambiguous",
            "fetched",
            "recorder_error",
            "transport_error",
            "unavailable",
        }:
            status = BackfillStatus.RETRYABLE
        else:
            status = BackfillStatus.PENDING
    if not closed and status is BackfillStatus.IMPORTED:
        return BackfillStatus.RETRYABLE
    return status


# 10422/10432: persistent parameter/bind failures. 10600: endpoint/feature not
# supported or not configured for this device (e.g. device/stat/symmetry and
# device/dynamic/v2/dynamicPrice for units without ATS / dynamic-price
# contracts).
# These are structurally persistent — the correct method is being called, the
# device simply does not serve that data — so re-issuing the request every cycle
# only spams the debug log with identical failures. Back them off on the long
# diagnostic ladder. Do not back off transient timeouts or generic "no data"
# responses: HTTP/API is the primary path and must retry on its normal cadence
# rather than being throttled by auxiliary endpoint noise.
_SYSTEM_BUSY_API_CODE = 10426
_ENDPOINT_BACKOFF_CODES = frozenset({10422, 10432, 10600})
_ENDPOINT_BACKOFF_DELAYS_SEC: tuple[int, ...] = (300, 900, 3600, 21600)
# 10600 is a *verdict*, not a failure: the cloud is telling us this device or
# contract does not serve the endpoint at all. Walking the escalating ladder
# (300 -> 900 -> 3600 -> 21600) means four probes before the rate settles, and
# because ``_endpoint_backoff`` lives only in memory that walk restarts on every
# Home Assistant restart / entry reload. Saturate immediately instead: one probe
# per long window from the very first 10600, so a restart costs a single
# request per unsupported endpoint rather than four. Still not permanent — a
# firmware update or a new contract can start serving the endpoint, and the
# next window picks that up.
_ENDPOINT_UNSUPPORTED_API_CODE = 10600
_ENDPOINT_BACKOFF_UNSUPPORTED_DELAYS_SEC: tuple[int, ...] = (21600,)


def _is_system_busy_error(err: BaseException) -> bool:
    """Return whether Jackery rejected a request with its transient busy code."""
    return f"code={_SYSTEM_BUSY_API_CODE}" in str(err)


def _rate_limit_retry_after_seconds(err: BaseException) -> float:
    """Return a bounded Retry-After delay exposed by common HTTP clients."""
    value: object = getattr(err, "retry_after", None)
    response = getattr(err, "response", None)
    headers = getattr(response, "headers", None) or getattr(err, "headers", None)
    if value is None and isinstance(headers, Mapping):
        value = headers.get("Retry-After") or headers.get("retry-after")
    seconds: float | None
    if isinstance(value, timedelta):
        seconds = value.total_seconds()
    else:
        seconds = (
            safe_float(value)
            if isinstance(value, (float, str))
            else float(value)
            if isinstance(value, int) and not isinstance(value, bool)
            else None
        )
    if seconds is None and isinstance(value, str):
        with contextlib.suppress(ValueError, TypeError, OverflowError):
            retry_at = parsedate_to_datetime(value)
            seconds = (retry_at.astimezone(UTC) - datetime.now(UTC)).total_seconds()
    delay = _STATISTICS_HTTP_TRANSIENT_RETRY_SEC if seconds is None else seconds
    return max(1.0, delay)


# Timeouts carry no cloud error ``code=`` token, so the code-based backoff above
# never records them. A supplementary (Layer-5) endpoint that repeatedly TIMES
# OUT — e.g. Shelly Cloud realtime power for an unreachable device — would
# otherwise be re-fetched every cycle forever: the failed fetch never advances
# its cache timestamp, so the cache is "stale" again next cycle and the
# background refresh re-issues the request, hammering the third-party device.
# Give repeated timeouts their own escalating window, scoped strictly to the
# Shelly realtime key (``_SHELLY_REALTIME_BACKOFF_PREFIX``) so the primary HTTP
# path and every other enrichment cache keep their normal retry cadence. The
# sentinel code is negative so it never collides with a real cloud code.
_ENDPOINT_BACKOFF_TIMEOUT_CODE = -1
_ENDPOINT_BACKOFF_TIMEOUT_DELAYS_SEC: tuple[int, ...] = (60, 300, 900, 3600)

# DNS resolution failures are transient network issues that should not be
# retried every cycle. Use a moderate backoff ladder.
_ENDPOINT_BACKOFF_DNS_DELAYS_SEC: tuple[int, ...] = (60, 300, 900, 3600)

_SHELLY_REALTIME_BACKOFF_PREFIX = "shelly_realtime:"
# kWh/period endpoints feed the recorder and must keep flowing. Their backoff
# ladder is capped at two minutes so a transient cloud failure never escalates
# to the multi-hour window used for static diagnostics. The short window is
# enforced per endpoint: it prevents a failed stat request from immediately
# re-entering Jackery's rate-limit window while unrelated HTTP/live transports
# continue independently.
_ENDPOINT_BACKOFF_ENERGY_DELAYS_SEC: tuple[int, ...] = (30, 60, 120)
# kWh/period endpoints feed the recorder and must keep flowing. They may return
# cache/default data during their bounded retry window; a successful fetch
# clears that window immediately.
# NOTE: ``symmetry_stat`` is intentionally NOT listed here. The ATS/symmetry
# endpoint does not feed a kWh recorder sensor for the shipped hardware and
# returns code=10600 (unsupported) every cycle, so it must be eligible for
# real backoff suppression rather than being re-fetched forever like the true
# energy/recorder endpoints below.
_ENDPOINT_BACKOFF_ENERGY_KEY_PARTS = (
    "battery_stat",
    "ct_stat",
    "eps_stat",
    "home_stat",
    "pv_stat",
    "today_energy",
)


def _raise_config_entry_auth_failed(message: str, err: JackeryAuthError) -> NoReturn:
    """Raise HA reauth trigger for rejected Jackery credentials."""
    msg = f"{message}. Re-authentication is required."
    raise ConfigEntryAuthFailed(msg) from err


@dataclass(slots=True)
class BleConnectBackoff:
    """Exponential per-device spacing between BLE connect attempts with jitter.

    Jitter (±25%) prevents synchronized reconnect storms across multiple
    ESPHome BT-proxies when a peripheral or broker outage affects several
    devices simultaneously (Owner live observation: 8+ esp32.crash reports
    2026-07-03 from thundering-herd reconnects).
    """

    initial_sec: float = BLE_CONNECT_BACKOFF_INITIAL_SEC
    max_sec: float = BLE_CONNECT_BACKOFF_MAX_SEC
    _delay_sec: float = dataclass_field(default=0.0, init=False)
    _not_before: float = dataclass_field(default=0.0, init=False)

    def seconds_until_allowed(self, now: float) -> float:
        """Return how long the caller must still wait before connecting."""
        return max(0.0, self._not_before - now)

    def record_failure(self, now: float) -> float:
        """Register a failed connect and open a new retry window with jitter."""
        if self._delay_sec <= 0:
            self._delay_sec = self.initial_sec
        else:
            self._delay_sec = min(self._delay_sec * 2, self.max_sec)
        # Apply ±25% jitter to desynchronize concurrent backoff ladders
        jittered_delay = self._delay_sec * (0.75 + 0.5 * random.random())
        self._not_before = now + jittered_delay
        return self._delay_sec

    def record_success(self) -> None:
        """Reset the ladder after a successful connect."""
        self._delay_sec = 0.0
        self._not_before = 0.0


def is_mqtt_auth_failure(message: object) -> bool:
    """Determine whether the message indicates a broker-side MQTT credential.

    rejection.

    Parameters:
        message (object): An object convertible to text (e.g., an exception or log
        string) to be inspected for known broker rejection patterns.

    Returns:
        True if the text of `message` matches known broker credential-rejection
        indicators, False otherwise.
    """
    text = str(message or "").lower()
    if any(f"connect rc={rc}" in text for rc in MQTT_AUTH_FAILURE_RCS):
        return True
    # aiomqtt/paho surface CONNACK rejections as "[code:<rc>] ...". Only the
    # MQTT v5 class (128-135) is unambiguous there — low numbers collide with
    # paho client-side error codes (e.g. code 4 = MQTT_ERR_NO_CONN).
    if any(
        f"code:{rc}" in text or f"code {rc}" in text
        for rc in MQTT_AUTH_FAILURE_RCS
        if rc >= _MQTT_V5_REASON_CODE_MIN
    ):
        return True
    return "bad user name or password" in text or "not authorized" in text


def is_transient_connect_failure(message: object) -> bool:
    """Detect whether an MQTT connection failure indicates a transient network.

    or server issue.

    Checks the message text for known transient indicators such as
    "server unavailable",
    "connection refused", "connection timed out", or the word "unknown".
    Auth/ban rejections (including MQTT v5 rc=133) are never transient —
    they are classified by :func:`is_mqtt_auth_failure` first.

    Returns:
        `true` if the message indicates a transient connect failure, `false` otherwise.
    """
    if is_mqtt_auth_failure(message):
        return False
    text = str(message or "").lower()
    return (
        "server unavailable" in text
        or "connection refused" in text
        or "connection timed out" in text
        or "unknown" in text
    )


def mqtt_connect_failure_signature(message: object) -> str:
    """Create a short, stable signature from an MQTT/setup error message for.

    backoff deduplication.

    Parameters:
        message (object): Error text or object convertible to string describing the
        connect/setup failure.

    Returns:
        signature (str): A normalized signature:
            - "tls_missing_authority_key_identifier" for messages containing "Missing
            Authority Key Identifier".
            - "tls_certificate_verify_failed" for messages containing
            "CERTIFICATE_VERIFY_FAILED".
            - The first 160 characters of the message for messages starting with "MQTT
            not connected yet" or any other message.
            - "unknown" if the message is empty or falsy.
    """
    text = str(message or "").strip() or "unknown"
    if "Missing Authority Key Identifier" in text:
        return "tls_missing_authority_key_identifier"
    if "CERTIFICATE_VERIFY_FAILED" in text:
        return "tls_certificate_verify_failed"
    if text.startswith("MQTT not connected yet"):
        return text[:160]
    return text[:160]


class MqttConnectionManager:
    """Cloud MQTT connection state: backoff, pause, throttle, auth.

    The coordinator creates one instance and delegates all MQTT
    connection lifecycle decisions here.  The manager never owns the
    MQTT client itself — it only tracks state and answers *"should we
    try to connect / reconnect?"* questions.
    """

    def __init__(self) -> None:
        """Initialize MQTT connection state tracker.

        Tracks connection fingerprint, reconnect/backoff timers and steps, auth-failure
        state, pause windows for app-conflict handling, and a flag for whether a
        generated MAC warning was logged.

        Attributes:
            fingerprint (tuple[str|None, str|None, str|None] | None): Last known
            connection fingerprint (client_id, host, session or similar).
            generated_mac_warning_logged (bool): Whether a generated MAC warning has
            been logged.
            last_connect_attempt (float): Monotonic timestamp of the last connect
            attempt.
            paused_until_monotonic (float): Monotonic timestamp until which reconnects
            are paused due to auth/app-conflict.
            app_conflict_pause_cycles (int): Number of auth-triggered pause cycles
            applied.
            backoff_until_monotonic (float): Monotonic timestamp until which reconnect
            attempts are backed off.
            backoff_step (int): Current index in the backoff sequence (-1 means
            cleared).
            backoff_signature (str | None): Normalized signature of the last failure
            used to deduplicate/backoff progression.
        """
        self.fingerprint: str | None = None
        self.generated_mac_warning_logged = False
        self.last_connect_attempt: float = 0.0
        self.paused_until_monotonic: float = 0.0
        self.app_conflict_pause_cycles: int = 0
        self.auth_failure_message: str | None = None
        self.backoff_until_monotonic: float = 0.0
        self.backoff_step: int = -1
        self.backoff_signature: str | None = None

    # ------------------------------------------------------------------
    # Backoff helpers
    # ------------------------------------------------------------------

    def backoff_remaining(self) -> int:
        """Return the seconds remaining in the Cloud-MQTT reconnect backoff.

        window.

        Returns:
            int: Seconds remaining until backoff expires, or 0 if no backoff is active.
        """
        return max(0, int(self.backoff_until_monotonic - time.monotonic()))

    def retry_delay(self) -> float:
        """Return the exact delay before this Cloud-MQTT client may retry."""
        now = time.monotonic()
        return max(
            0.0,
            self.paused_until_monotonic - now,
            self.backoff_until_monotonic - now,
            self.last_connect_attempt + MQTT_RECONNECT_THROTTLE_SEC - now,
        )

    def note_connect_failure(self, message: object) -> None:
        """Enter or extend Cloud-MQTT reconnect backoff after a setup or.

        connect failure.

        Selects a transient or permanent backoff sequence based on the provided error
        message, advances the backoff step when the failure signature repeats (or
        resets it when the signature changes), sets the next backoff expiry (monotonic
        timestamp), and logs the resulting pause duration and failure signature.

        Parameters:
            message (object): Error or diagnostic text/object used to derive a
            normalized failure signature and to classify the failure as transient or
            permanent.
        """
        signature = mqtt_connect_failure_signature(message)
        transient = is_transient_connect_failure(message)
        backoff_steps = (
            MQTT_TRANSIENT_BACKOFF_STEPS_SEC
            if transient
            else MQTT_CONNECT_BACKOFF_STEPS_SEC
        )
        repeated = signature == self.backoff_signature
        if repeated:
            self.backoff_step = min(
                self.backoff_step + 1,
                len(backoff_steps) - 1,
            )
        else:
            self.backoff_signature = signature
            self.backoff_step = 0
        delay = backoff_steps[self.backoff_step]
        self.backoff_until_monotonic = time.monotonic() + delay
        # Announce a new failure signature once at INFO; repeats of the
        # same signature only grow the backoff and stay at DEBUG so a
        # broker outage cannot flood the HA log.
        _LOGGER.log(
            logging.DEBUG if repeated else logging.INFO,
            "Jackery MQTT paused for %ds after %s connect failure (%s); "
            "HTTP, BLE and local MQTT remain active",
            delay,
            "transient" if transient else "permanent",
            signature,
        )

    def clear_connect_backoff(self) -> None:
        """Clear Cloud-MQTT connect backoff after a successful broker session."""
        if self.backoff_signature is not None:
            _LOGGER.debug(
                "Jackery MQTT connect backoff recovered after %s",
                self.backoff_signature,
            )
        self.backoff_until_monotonic = 0.0
        self.backoff_step = -1
        self.backoff_signature = None

    def pause_after_auth_failure(
        self,
        message: object,
        *,
        streak: int | None = None,
    ) -> None:
        """Pause MQTT reconnects for a fixed app-conflict window after the.

        broker rejects credentials.

        This sets a pause window during which reconnect attempts are suppressed (HTTP
        polling is expected to remain active) and increments the internal app-conflict
        pause cycle counter. If a pause is already active, this call does nothing.

        Parameters:
            message (object): The broker rejection message or diagnostic text used for
            logging.
            streak (int | None): Consecutive authentication failure count, if known;
            used only for logging.
        """
        now = time.monotonic()
        if self.paused_until_monotonic > now:
            return
        self.auth_failure_message = str(message or "unknown")
        self.app_conflict_pause_cycles += 1
        self.paused_until_monotonic = now + MQTT_APP_CONFLICT_PAUSE_SEC
        # First pause cycle of an incident is actionable (shared account /
        # ban) and logged at INFO; follow-up cycles of the same incident
        # are demoted to DEBUG to keep the reconnect loop quiet. The cycle
        # counter resets once a connection succeeds.
        _LOGGER.log(
            logging.INFO if self.app_conflict_pause_cycles == 1 else logging.DEBUG,
            "Jackery MQTT paused for %ds after broker credential rejection "
            "(streak %s, pause cycle %d: %s); HTTP polling remains active",
            MQTT_APP_CONFLICT_PAUSE_SEC,
            streak if streak is not None else "unknown",
            self.app_conflict_pause_cycles,
            message,
        )

    # ------------------------------------------------------------------
    # Reconnect decision helpers
    # ------------------------------------------------------------------

    def should_skip_reconnect(
        self,
        mqtt: JackeryMqttPushClient | None,
        current_fingerprint: str | None,
        *,
        force: bool = False,
    ) -> bool:
        """Decides whether a reconnect attempt should be skipped.

        Performs checks for a matching connection fingerprint, an app-conflict pause
        window, active backoff, and a short reconnect throttle; a matching
        started-and-connected client or any active pause/backoff/throttle causes the
        reconnect to be skipped unless overridden.

        Parameters:
            mqtt: The MQTT client instance (or None) used to determine
            started/connected state.
            current_fingerprint: The fingerprint tuple for the currently available
            connection; compared to the manager's stored fingerprint to detect changes.
            force: If True, bypasses the fast-path fingerprint match and the throttle
            check.

        Returns:
            True if the coordinator should not attempt a reconnect now, False otherwise.
        """
        if mqtt is None:
            return True

        now = time.monotonic()

        # A manager fingerprint can lag behind a healthy client when the async
        # on-connect callback loses a race with lifecycle cleanup. Do not adopt
        # the API fingerprint from connectivity alone: the cached credentials
        # may already have rotated. Let ``mqtt.async_start()`` verify the actual
        # client session first, bypassing retry state only for this unknown case.
        verify_connected_session = (
            mqtt.is_started and mqtt.is_connected and self.fingerprint is None
        )

        # A healthy connection whose session fingerprint is already known can
        # safely clear stale retry state and short-circuit the reconnect path.
        if (
            mqtt.is_started
            and mqtt.is_connected
            and self.fingerprint == current_fingerprint
        ):
            self.record_connect_success(mqtt, current_fingerprint)
            if self.app_conflict_pause_cycles or self.paused_until_monotonic:
                self.app_conflict_pause_cycles = 0
                self.paused_until_monotonic = 0.0
            if not force:
                return True

        # App-conflict pause
        if (
            not force
            and not verify_connected_session
            and self.paused_until_monotonic > now
        ):
            return True

        # Backoff
        backoff = 0.0 if force or verify_connected_session else self.backoff_remaining()
        if backoff > 0:
            return True

        # Throttle
        fingerprint_changed = (
            self.fingerprint is not None and self.fingerprint != current_fingerprint
        )
        reconnect_needed = fingerprint_changed or not mqtt.is_connected
        return bool(
            not verify_connected_session
            and not force
            and reconnect_needed
            and now - self.last_connect_attempt < MQTT_RECONNECT_THROTTLE_SEC
        )

    def record_connect_attempt(self) -> None:
        """Record the monotonic timestamp of the most recent MQTT connection attempt.

        Updates the manager's last_connect_attempt to the current monotonic time.
        """
        self.last_connect_attempt = time.monotonic()

    def record_connect_success(
        self,
        mqtt: JackeryMqttPushClient | None,
        current_fingerprint: str | None,
    ) -> None:
        """Record a successful MQTT connection, update its fingerprint, and.

        clearing any connect backoff.

        Parameters:
            mqtt (JackeryMqttPushClient | None): The MQTT client that succeeded; if
            None, no state is changed.
            current_fingerprint (str | None):
            Fingerprint tuple to store as the last successful connection.
        """
        if mqtt is not None:
            self.fingerprint = current_fingerprint
            self.clear_connect_backoff()
            self.paused_until_monotonic = 0.0
            self.app_conflict_pause_cycles = 0
            self.auth_failure_message = None

    def handle_connect_error(
        self,
        mqtt: JackeryMqttPushClient | None,
        error: object,
    ) -> None:
        """Classify a connection error and trigger an auth pause or a.

        connect backoff.

        If the provided MQTT client exposes a stored "last_error" in its diagnostics,
        that value is preferred for classification. If the error (or last_error)
        indicates broker-side credential rejection, schedule an app-conflict pause via
        pause_after_auth_failure and pass the client's consecutive_auth_failures as the
        streak. Otherwise, record the failure for backoff using note_connect_failure.
        If `mqtt` is None, no action is taken.

        Parameters:
            mqtt: MQTT client whose diagnostics and consecutive_auth_failures are
            consulted; may be None.
            error: The error object or message to classify (used when diagnostics do
            not provide a last_error).
        """
        if mqtt is None:
            return
        last_error = mqtt.diagnostics.get("last_error")
        if is_mqtt_auth_failure(error) or is_mqtt_auth_failure(last_error):
            streak = mqtt.consecutive_auth_failures
            self.pause_after_auth_failure(last_error or error, streak=streak)
        else:
            self.note_connect_failure(last_error or error)

    def defer_background_auth_failure(
        self,
        mqtt: JackeryMqttPushClient | None,
        message: str,
    ) -> None:
        """Handle a background MQTT authentication failure without reauth.

        If the message indicates broker-side credential rejection, start an
        app-conflict pause window (using the client's consecutive auth-failure streak
        when available). Other background auth-looking failures are logged and ignored
        for reauth purposes: MQTT is supplemental and must not drive HA reauth.

        Parameters:
            mqtt (JackeryMqttPushClient | None): The MQTT client instance, or None if
            unavailable.
            message (str): The authentication failure message text to inspect and store.
        """
        if "MQTT broker rejected credentials" in message or is_mqtt_auth_failure(
            message,
        ):
            streak = mqtt.consecutive_auth_failures if mqtt else None
            self.pause_after_auth_failure(message, streak=streak)
            return
        _LOGGER.debug(
            "Jackery MQTT background auth notice ignored for reauth; "
            "HTTP/API polling remains the auth authority: %s",
            message,
        )


try:  # pragma: no cover - SQLAlchemy ships with recorder; guard minimal envs.
    from sqlalchemy.exc import SQLAlchemyError

    _SQLALCHEMY_IMPORT_ERRORS: tuple[type[BaseException], ...] = (SQLAlchemyError,)
except ImportError:  # pragma: no cover
    _SQLALCHEMY_IMPORT_ERRORS = ()

ACTION_WRITE_ERRORS = (
    JackeryError,
    HomeAssistantError,
    TimeoutError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
)
BACKGROUND_TASK_ERRORS = ACTION_WRITE_ERRORS
_RECORDER_BASE_ERRORS: tuple[type[BaseException], ...] = (
    HomeAssistantError,
    ValueError,
    TypeError,
    KeyError,
    LookupError,
    OSError,
    RuntimeError,
)
RECORDER_IMPORT_ERRORS: tuple[type[BaseException], ...] = (
    *_RECORDER_BASE_ERRORS,
    *_SQLALCHEMY_IMPORT_ERRORS,
)
RECORDER_BACKGROUND_TASK_ERRORS: tuple[type[BaseException], ...] = (
    *BACKGROUND_TASK_ERRORS,
    *RECORDER_IMPORT_ERRORS,
)
PAYLOAD_PARSE_ERRORS = (
    UnicodeDecodeError,
    JSONDecodeError,
    ValueError,
    TypeError,
    KeyError,
)
STORAGE_ERRORS = (
    HomeAssistantError,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    RuntimeError,
)
AUTH_ERRORS = (ConfigEntryAuthFailed, JackeryAuthError)


class JackeryMqttCredentialsPendingError(HomeAssistantError):
    """Raised while the HTTP login session has not been cached yet.

    This is an expected start-up warm-up state, not an operational failure.
    HTTP is the only auth path and Layer 5 only ever uses cached credentials,
    so every transport necessarily fails until the first login lands. The
    bounded retry resolves it on its own; callers use this type to keep the
    warm-up out of the error log.
    """


class JackeryStatisticHistoryPendingError(HomeAssistantError):
    """Defer one native statistic until its hourly history is available."""


_DICT_LIST_ID_KEYS = frozenset({"devId", "deviceId", "id", "idx"})
_DICT_LIST_SERIAL_KEYS = frozenset({"devSn", "deviceSn", "sn"})


def merge_dict_values(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge nested dictionaries while preserving old keys."""
    merged = dict(base)
    for key, value in updates.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = merge_dict_values(current, value)
        else:
            merged[key] = value
    return merged


def changed_dict_values(
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """Return only values added or changed in ``after``.

    Nested dictionaries are diffed recursively. Lists and scalar values are
    treated atomically because live transport list payloads already carry their
    own identity-aware merge semantics.
    """
    changed: dict[str, Any] = {}
    for key, value in after.items():
        if key not in before:
            changed[key] = copy.deepcopy(value)
            continue
        previous = before[key]
        if isinstance(previous, dict) and isinstance(value, dict):
            nested = changed_dict_values(previous, value)
            if nested:
                changed[key] = nested
        elif previous != value:
            changed[key] = copy.deepcopy(value)
    return changed


def _has_non_freshness_change(delta: Mapping[str, Any]) -> bool:
    """Return whether a nested delta contains a publishable state value."""
    observation_only_fields = {
        PACK_FIELD_LAST_SEEN_AT,
        SUBDEVICE_FIELD_LAST_SEEN_AT,
    }
    for key, value in delta.items():
        if key in observation_only_fields:
            continue
        if isinstance(value, Mapping):
            if _has_non_freshness_change(value):
                return True
            continue
        return True
    return False


def _dict_list_identity_values(item: dict[str, Any]) -> frozenset[str]:
    """Return stable identity tokens for an incremental dict-list item."""
    identities: set[str] = set()
    for key in _DICT_LIST_SERIAL_KEYS:
        value = item.get(key)
        if not is_blank(value):
            identities.add(f"serial:{value}")
    for key in _DICT_LIST_ID_KEYS:
        value = item.get(key)
        if not is_blank(value):
            identities.add(f"{key}:{value}")
    return frozenset(identities)


def _clean_dict_list_update(update: dict[str, Any]) -> dict[str, Any]:
    """Drop blank values before appending a new sparse list item."""
    return {key: value for key, value in update.items() if not is_blank(value)}


def _merge_identified_dict_lists(
    current: list[Any],
    updates: list[Any],
) -> list[dict[str, Any]] | None:
    """Merge sparse dict-list updates when every update carries stable identity."""
    if not all(isinstance(item, dict) for item in current):
        return None
    if not all(isinstance(item, dict) for item in updates):
        return None
    typed_updates = [item for item in updates if isinstance(item, dict)]
    update_identities = [_dict_list_identity_values(item) for item in typed_updates]
    if not update_identities or any(not identities for identities in update_identities):
        return None

    merged = [dict(item) for item in current if isinstance(item, dict)]
    for raw_update, identities in zip(typed_updates, update_identities, strict=True):
        target_idx = next(
            (
                idx
                for idx, item in enumerate(merged)
                if identities & _dict_list_identity_values(item)
            ),
            None,
        )
        if target_idx is None:
            cleaned = _clean_dict_list_update(raw_update)
            if cleaned:
                merged.append(cleaned)
            continue
        merged[target_idx] = merge_present_dict_values(
            merged[target_idx],
            raw_update,
        )
    return merged


def merge_present_dict_values(
    base: dict[str, Any],
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Merge sparse live payloads without blanking populated existing values."""
    merged = dict(base)
    for key, value in updates.items():
        current = merged.get(key)
        if is_blank(value) and not is_blank(current):
            continue
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = merge_present_dict_values(current, value)
        elif isinstance(current, list) and isinstance(value, list):
            identified = _merge_identified_dict_lists(current, value)
            merged[key] = value if identified is None else identified
        else:
            merged[key] = value
    return merged


def merge_missing_dict_values(
    base: dict[str, Any],
    updates: Mapping[str, Any],
) -> dict[str, Any]:
    """Fill blank or absent fields without replacing populated live values."""
    merged = dict(base)
    for key, value in updates.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, Mapping):
            merged[key] = merge_missing_dict_values(current, value)
        elif (key not in merged or is_blank(current)) and not is_blank(
            value,
        ):
            merged[key] = copy.deepcopy(value)
    return merged


def find_dict_with_any_key(obj: object, keys: frozenset[str]) -> dict[str, Any] | None:
    """Return the first nested dict containing any key from ``keys``."""
    if isinstance(obj, dict):
        if any(key in obj for key in keys):
            return obj
        for value in obj.values():
            found = find_dict_with_any_key(value, keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = find_dict_with_any_key(value, keys)
            if found is not None:
                return found
    return None


def find_list_for_key(obj: object, key: str) -> list[Any] | None:
    """Find a nested list of dicts under a key such as batteryPacks."""
    if isinstance(obj, dict):
        value = obj.get(key)
        if isinstance(value, list):
            return value
        for nested in obj.values():
            found = find_list_for_key(nested, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for nested in obj:
            found = find_list_for_key(nested, key)
            if found is not None:
                return found
    return None


def normalize_live_property_payload(
    source: dict[str, Any],
    *,
    combine_data: bool = False,
) -> dict[str, Any]:
    """Normalize source-specific live fields into their canonical App scope.

    DeviceProperty (cmd=106 and /v1/device/property) uses batInPw and batOutPw
    for the main battery and exposes the complete stack separately as
    stackInPw/stackOutPw. SystemBody/CombineData (cmd=120) reuses the two bat*
    names for that complete stack. Keeping those packet-local names unchanged
    makes the main-battery sensors alternate between main and stack power every
    time the two message families arrive.

    Lifetime energy counters otherwise remain untouched and continue through
    the normal source-aware ingest guard.
    """
    normalized = dict(source)
    if not combine_data:
        return normalized

    for packet_field, stack_field in (
        (FIELD_BAT_IN_PW, FIELD_STACK_IN_PW),
        (FIELD_BAT_OUT_PW, FIELD_STACK_OUT_PW),
    ):
        if packet_field not in normalized:
            continue
        packet_value = normalized.pop(packet_field)
        normalized.setdefault(stack_field, packet_value)
    return normalized


async def call(
    coordinator: JackerySolarVaultCoordinator,
    method: str,
    *args: object,
    **kwargs: object,
) -> object:
    """Call a characterized coordinator setter by name."""
    return await getattr(coordinator, method)(*args, **kwargs)


def normalized_company_id(value: object) -> int | None:
    """Return a provider ID when the app payload encodes a whole number."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text or not WHOLE_INT_TEXT_RE.fullmatch(text):
        return None
    try:
        return int(float(text))
    except ValueError as err:
        _LOGGER.debug("Discarding non-numeric provider ID %r: %s", text, err)
        return None


def normalized_region(value: object) -> str | None:
    """Return a normalized electricity-price region token."""
    if value is None:
        return None
    text = str(value).strip().upper()
    return text or None


def source_regions(source: dict[str, Any]) -> list[str]:
    """Extract and normalize region tokens from a price source."""
    raw = source.get(FIELD_SYSTEM_REGION) or source.get(FIELD_COUNTRY)
    if raw in {None, ""}:
        return []
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def normalized_source_regions(source: dict[str, Any]) -> list[str]:
    """Return normalized region tokens for a price provider source."""
    regions: list[str] = []
    for region in source_regions(source):
        normalized = normalized_region(region)
        if normalized is not None and normalized not in regions:
            regions.append(normalized)
    return regions


def first_nonblank_source_name(source: dict[str, Any], *keys: str) -> str | None:
    """Return the first non-empty provider display-name field."""
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def valid_price_sources(sources: object) -> list[dict[str, Any]]:
    """Return price provider dictionaries with a company id and region."""
    if not isinstance(sources, list):
        return []
    valid: list[dict[str, Any]] = []
    for item in sources:
        if not isinstance(item, dict):
            continue
        company_id = normalized_company_id(item.get(FIELD_PLATFORM_COMPANY_ID))
        if company_id is None or not normalized_source_regions(item):
            continue
        valid.append(item)
    return valid


def is_alarm_message(
    msg_type: str | None,
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Determine whether an MQTT message represents an alarm or alert.

    Checks the message type, action ID, and the command field in `body` for known
    alarm/alert indicators.

    Returns:
        `true` if the message is an alarm or alert, `false` otherwise.
    """
    return (
        msg_type == MQTT_MESSAGE_UPLOAD_DEVICE_ALERT
        or action_id in MQTT_ACTION_IDS_ALARM
        or body.get(FIELD_CMD) == MQTT_CMD_UPLOAD_DEVICE_ALERT
    )


def is_third_party_mqtt_config_message(
    msg_type: str | None,
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Determine whether an MQTT message is a third-party MQTT configuration.

    operation.

    Parameters:
        msg_type (str | None): The message type to check.
        action_id (int | None): The numeric action identifier to check.
        body (dict[str, Any]): The message payload; the function checks
        `body.get(FIELD_CMD)` for command matching.

    Returns:
        True if the message type, action id, or `body[FIELD_CMD]` indicates a
        third-party MQTT config request or query, False otherwise.
    """
    return (
        msg_type
        in {
            MQTT_MESSAGE_THIRD_PARTY_MQTT_CONFIG,
            MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG,
        }
        or action_id
        in {
            ACTION_ID_SET_THIRD_PARTY_MQTT_CONFIG,
            ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
        }
        or body.get(FIELD_CMD)
        in {
            MQTT_CMD_THIRD_PARTY_MQTT_CONFIG,
            MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG,
        }
    )


def is_wifi_config_message(
    msg_type: str | None,
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Determine whether the MQTT message represents a WiFi configuration query.

    Returns:
        `true` if the message is a WiFi config query, `false` otherwise.
    """
    return (
        action_id in {ACTION_ID_QUERY_WIFI_CONFIG, ACTION_ID_PORTABLE_GET_WIFI_CONFIG}
        or msg_type == MQTT_MESSAGE_QUERY_WIFI_CONFIG
        or body.get(FIELD_CMD) == MQTT_CMD_QUERY_WIFI_CONFIG
    )


def is_wifi_list_message(
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Determine whether the MQTT message requests the WiFi list.

    Parameters:
        action_id (int | None): Action identifier from the message header; may match
        ACTION_ID_READ_WIFI_LIST.
        body (dict[str, Any]): Message payload; may contain a command under FIELD_CMD.

    Returns:
        true if the message requests a WiFi list, false otherwise.
    """
    return (
        action_id == ACTION_ID_READ_WIFI_LIST
        or body.get(FIELD_CMD) == MQTT_CMD_READ_WIFI_LIST
    )


def is_time_zone_config_message(
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Identify MQTT messages that request or provide the device time zone.

    Parameters:
        action_id (int | None): Message action identifier that may indicate a time zone
        get/send.
        body (dict[str, Any]): Message payload; `FIELD_CMD` may contain the command key.

    Returns:
        True if the message is a time zone get or send command, False otherwise.
    """
    return action_id in {
        ACTION_ID_GET_TIME_ZONE,
        ACTION_ID_SEND_TIME_ZONE,
    } or body.get(FIELD_CMD) in {MQTT_CMD_GET_TIME_ZONE, MQTT_CMD_SEND_TIME_ZONE}


def is_grid_standard_sync_message(
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Determine whether the MQTT message represents a grid standard synchronization.

    @returns
        `true` if the message represents a grid standard sync, `false` otherwise.
    """
    return (
        action_id == ACTION_ID_SYNC_GRID_STANDARD
        or body.get(FIELD_CMD) == MQTT_CMD_SYNC_GRID_STANDARD
    )


def is_mqtt_connect_info_message(
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Determine whether a message requests or synchronizes MQTT connection information.

    Parameters:
        action_id (int | None): Numeric action identifier from the message metadata;
        may be None.
        body (dict[str, Any]): Message body; the function checks the value under
        `FIELD_CMD`.

    Returns:
        bool: `True` if `action_id` equals `ACTION_ID_SYNC_MQTT_CONNECT_INFO` or
        `body.get(FIELD_CMD)` equals `MQTT_CMD_SYNC_MQTT_CONNECT_INFO`, `False`
        otherwise.
    """
    return (
        action_id == ACTION_ID_SYNC_MQTT_CONNECT_INFO
        or body.get(FIELD_CMD) == MQTT_CMD_SYNC_MQTT_CONNECT_INFO
    )


def is_device_ota_version_message(
    action_id: int | None,
    body: dict[str, Any],
) -> bool:
    """Determine whether the MQTT message requests the device OTA version.

    Parameters:
        action_id (int | None): Numeric action identifier from the MQTT message.
        body (dict[str, Any]): Message payload; may contain a command under FIELD_CMD.

    Returns:
        bool: `true` if the message is a device OTA version query, `false` otherwise.
    """
    return (
        action_id == ACTION_ID_GET_DEVICE_OTA_VERSION
        or body.get(FIELD_CMD) == MQTT_CMD_GET_DEVICE_OTA_VERSION
    )


def is_subdevice_payload(
    payload: dict[str, Any],
    body: dict[str, Any],
    subdevice_hint_keys: frozenset[str],
    battery_pack_hint_keys: frozenset[str],
    subdevice_dev_type_strings: frozenset[str],
) -> bool:
    """Identify MQTT accessory payloads mixed into the app device topic."""
    msg_type = str(payload.get(FIELD_MESSAGE_TYPE) or "")
    if "SubDevice" in msg_type:
        return True
    action_id = first_nonblank_int(payload.get(FIELD_ACTION_ID))
    if action_id is not None and action_id in MQTT_ACTION_IDS_SUBDEVICE:
        return True
    updates = body.get(FIELD_UPDATES)
    if isinstance(updates, dict) and any(
        key in updates for key in subdevice_hint_keys | battery_pack_hint_keys
    ):
        return True
    dev_type = body.get(FIELD_DEV_TYPE) or body.get(FIELD_DEVICE_TYPE)
    if dev_type is not None and str(dev_type) in subdevice_dev_type_strings:
        return True
    return any(key in body for key in subdevice_hint_keys)


def _flatten_battery_pack_wrappers(item: dict[str, Any]) -> dict[str, Any]:
    """Flatten known pack wrappers recursively, preserving their raw contents."""
    normalized = dict(item)
    for nested_key in (FIELD_UPDATES, FIELD_BODY, PAYLOAD_PROPERTIES):
        nested = normalized.get(nested_key)
        if isinstance(nested, dict):
            normalized = merge_dict_values(
                normalized, _flatten_battery_pack_wrappers(nested)
            )
    return normalized


def normalize_battery_pack_payload(item: object) -> dict[str, Any]:
    """Flatten Jackery battery-pack payloads to BatteryPackSub fields.

    The Android app parses add-on battery updates from BatteryPackSub. In
    live MQTT frames the actual values can sit below an `updates` object,
    while the top level only carries deviceSn/inPw/outPw metadata. Flatten
    those shapes before merging so partial packets do not hide SOC/temp.
    """
    if not isinstance(item, dict):
        return {}
    normalized = _flatten_battery_pack_wrappers(item)
    aliases = {
        FIELD_RB: FIELD_BAT_SOC,
        FIELD_IP: FIELD_IN_PW,
        FIELD_OP: FIELD_OUT_PW,
    }
    for source_key, target_key in aliases.items():
        if (
            normalized.get(target_key) is None
            and normalized.get(source_key) is not None
        ):
            normalized[target_key] = normalized[source_key]
    return normalized


def looks_like_battery_pack(
    item: object,
    ct_meter_keys: frozenset[str],
    battery_pack_hint_keys: frozenset[str],
) -> bool:
    """Return True for add-on battery pack dicts, not CT/smart meters or head unit."""
    if not isinstance(item, dict):
        return False
    device_type = str(item.get(FIELD_DEV_TYPE) or item.get(FIELD_DEVICE_TYPE) or "")
    scan_name = str(item.get(FIELD_SCAN_NAME) or "").lower()
    model_code = item.get(FIELD_MODEL_CODE)
    dev_model = item.get(FIELD_DEV_MODEL)
    excluded = any(
        key in item
        for key in (
            FIELD_BAT_IN_PW,
            FIELD_BAT_OUT_PW,
            FIELD_STACK_IN_PW,
            FIELD_STACK_OUT_PW,
        )
    ) or (
        model_code == SOLAR_VAULT_HEAD_UNIT_MODEL_CODE
        or (isinstance(dev_model, str) and dev_model.startswith("HTH"))
        or any(key in item for key in ct_meter_keys)
        or device_type in NON_BATTERY_SUBDEVICE_TYPES
        or "shelly" in scan_name
        or "3em" in scan_name
        or str(item.get(FIELD_SUB_TYPE) or "") == SMART_METER_SUBTYPE
    )
    if excluded:
        return False
    has_pack_telemetry = any(key in item for key in battery_pack_hint_keys)
    return has_pack_telemetry or (
        device_type == str(SUBDEVICE_DEV_TYPE_BATTERY_PACK)
        and battery_pack_serial(item) is not None
    )


def battery_pack_source_lists(source: object) -> list[tuple[str, list[Any]]]:
    """Collect the recognized, nonempty pack-list containers in one payload."""
    return [
        (key, packs)
        for key in (
            FIELD_BATTERY_PACKS,
            FIELD_BATTERY_PACK,
            FIELD_BATTERY_PACK_LIST,
            FIELD_BATTERY_PACKS_UNDERSCORE,
            FIELD_BATTERIES,
            FIELD_PACK_LIST,
            FIELD_SUB_DEVICES,
            FIELD_SUB_DEVICE,
        )
        if (packs := find_list_for_key(source, key))
    ]


def battery_packs_from_source(
    source: object,
    ct_meter_keys: frozenset[str],
    battery_pack_hint_keys: frozenset[str],
) -> list[dict[str, Any]] | None:
    """Extract add-on battery pack payloads from known shapes."""
    if (
        isinstance(source, dict)
        and first_nonblank_int(
            source.get(FIELD_DEV_TYPE), source.get(FIELD_DEVICE_TYPE)
        )
        == SUBDEVICE_DEV_TYPE_BATTERY_PACK
    ):
        for field in (FIELD_BODY, FIELD_DATA):
            if isinstance(rows := source.get(field), list):
                source = rows
                break
    extracted: list[dict[str, Any]] = []
    for key, packs in battery_pack_source_lists(source):
        if key == FIELD_SUB_DEVICE:
            continue
        normalized = [
            normalize_battery_pack_payload(item)
            for item in packs
            if isinstance(item, dict)
        ]
        if key != FIELD_BATTERY_PACKS:
            filtered = [
                item
                for item in normalized
                if looks_like_battery_pack(item, ct_meter_keys, battery_pack_hint_keys)
            ]
            normalized = filtered or normalized
        extracted = merge_battery_pack_lists(
            extracted, normalized, allow_positional_matching=False
        )
    if extracted:
        return extracted
    if isinstance(source, list):
        normalized = [normalize_battery_pack_payload(item) for item in source]
        packs = [
            item
            for item in normalized
            if looks_like_battery_pack(item, ct_meter_keys, battery_pack_hint_keys)
        ]
        return packs or None
    sub_devices = find_list_for_key(source, FIELD_SUB_DEVICE)
    if sub_devices:
        normalized = [normalize_battery_pack_payload(item) for item in sub_devices]
        packs = [
            item
            for item in normalized
            if looks_like_battery_pack(item, ct_meter_keys, battery_pack_hint_keys)
        ]
        if packs:
            return packs
    normalized_source = normalize_battery_pack_payload(source)
    if looks_like_battery_pack(
        normalized_source,
        ct_meter_keys,
        battery_pack_hint_keys,
    ):
        return [normalized_source]
    return None


def subdevice_serial(item: dict[str, Any]) -> str | None:
    """Return the stable serial field used by app subdevice payloads."""
    serial = item.get(FIELD_DEVICE_SN) or item.get(FIELD_DEV_SN) or item.get(FIELD_SN)
    if serial in {None, ""}:
        return None
    value = str(serial).strip()
    return value or None


def battery_pack_serial(item: Mapping[str, Any]) -> str | None:
    """Return a battery pack's own serial without using its parent device id."""
    for key in (FIELD_DEVICE_SN, FIELD_DEV_SN, FIELD_SN):
        identity = item.get(key)
        if identity is None:
            continue
        if not isinstance(identity, str):
            return None
        if not identity:
            continue
        value = identity.strip()
        return value if value and value.isprintable() else None
    return None


def sorted_battery_pack_payloads(items: object) -> list[dict[str, Any]]:
    """Keep the device's physical pack order for positional identities."""
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def valid_discovery_list_response(response: object) -> bool:
    """Return whether legacy discovery returned non-empty identified entries."""
    if not isinstance(response, Mapping):
        return False
    payload = response.get(FIELD_DATA)
    return (
        isinstance(payload, list)
        and bool(payload)
        and all(valid_discovery_device_identity(item) for item in payload)
    )


def valid_discovery_device_identity(item: object) -> bool:
    """Return whether a discovery item has an identity later indexing can use."""
    if not isinstance(item, dict):
        return False
    for key in (
        FIELD_DEVICE_ID,
        FIELD_ID,
        FIELD_DEV_ID,
        FIELD_DEVICE_SN,
        FIELD_DEV_SN,
        FIELD_SN,
    ):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, int) and not isinstance(value, bool) and value != 0:
            return True
    return False


def valid_system_parent_identity(item: object) -> bool:
    """Return whether a system-list parent has the ID fields indexing consumes."""
    if not isinstance(item, dict):
        return False
    for key in (FIELD_DEVICE_ID, FIELD_ID):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, int) and not isinstance(value, bool) and value != 0:
            return True
    return False


def valid_system_discovery_identity(item: object) -> bool:
    """Return whether a system entry has the identity used by discovery."""
    if not isinstance(item, dict):
        return False
    for key in (FIELD_ID, FIELD_SYSTEM_ID):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, int) and not isinstance(value, bool) and value != 0:
            return True
    return False


def valid_system_discovery_entries(entries: object) -> bool:
    """Return whether non-empty systems contain explicit valid device lists."""
    if not isinstance(entries, list):
        return False
    return bool(entries) and all(
        isinstance(system, dict)
        and valid_system_discovery_identity(system)
        and isinstance((devices := system.get(FIELD_DEVICES)), list)
        and all(valid_discovery_device_identity(device) for device in devices)
        for system in entries
    )


def valid_system_discovery_response(response: object) -> bool:
    """Return whether system discovery is non-empty and removal-authoritative."""
    return isinstance(response, Mapping) and valid_system_discovery_entries(
        response.get(FIELD_DATA)
    )


def subdevice_id(item: dict[str, Any]) -> str | None:
    """Return the cloud id field used by accessory HTTP statistic APIs."""
    dev_id = item.get(FIELD_DEVICE_ID) or item.get(FIELD_ID) or item.get(FIELD_DEV_ID)
    return str(dev_id) if dev_id else None


def subdevice_identity_values(item: Mapping[str, Any]) -> set[str]:
    """Return stable identity variants used across system-list and Shelly APIs."""
    values: set[str] = set()
    for key in (
        FIELD_DEVICE_ID,
        FIELD_ID,
        FIELD_DEV_ID,
        FIELD_DEVICE_SN,
        FIELD_DEV_SN,
        FIELD_SN,
        FIELD_BIND_ID,
        FIELD_DEVICE_CODE,
    ):
        value = item.get(key)
        if value not in {None, ""}:
            identity = str(value).strip()
            if not identity:
                continue
            values.add(identity)
            values.add(identity.casefold())
            compact_mac = identity.replace(":", "").replace("-", "")
            if re.fullmatch(r"[0-9a-fA-F]{12}", compact_mac):
                values.add(compact_mac.casefold())
    return values


def subdevice_dev_type(
    item: Mapping[str, Any],
    *,
    rejection_callback: Callable[[str], None] | None = None,
) -> int | None:
    """Return the documented subdevice devType, including Shelly scan names."""
    rejection_reason: str | None = None
    raw_dev_type = item.get(FIELD_DEV_TYPE)
    if not is_blank(raw_dev_type):
        try:
            return int(str(raw_dev_type))
        except TypeError:
            rejection_reason = "subdevice_dev_type_type_error"
        except ValueError:
            rejection_reason = "subdevice_dev_type_value_error"

    # Shelly Cloud uses ``deviceType`` for a textual product category such as
    # ``"relay"``.  Some Jackery payload variants also use that key for a
    # numeric devType, so accept numeric values without treating documented
    # textual categories as malformed numeric schema data.
    raw_device_type = item.get(FIELD_DEVICE_TYPE)
    if not is_blank(raw_device_type):
        try:
            return int(str(raw_device_type))
        except (TypeError, ValueError):  # fmt: skip
            _LOGGER.debug(
                "Jackery: %s=%r is not numeric; falling back to scan-name resolution",
                FIELD_DEVICE_TYPE,
                raw_device_type,
            )
    scan_name = str(item.get(FIELD_SCAN_NAME) or "").lower()
    resolved_type = SUBDEVICE_SCAN_NAME_DEV_TYPES.get(scan_name)
    if resolved_type is not None:
        return resolved_type
    if rejection_reason is not None and rejection_callback is not None:
        rejection_callback(rejection_reason)
    return None


def is_smart_meter_accessory(item: dict[str, Any]) -> bool:
    """Return True for the CT/Smart-Meter accessory entry used by the app."""
    if (
        str(item.get(FIELD_DEV_TYPE) or item.get(FIELD_DEVICE_TYPE) or "")
        == SUBDEVICE_TYPE_SMART_METER
    ):
        return True
    text = " ".join(
        str(item.get(key) or "")
        for key in (
            FIELD_SCAN_NAME,
            FIELD_TYPE_NAME,
            FIELD_DEVICE_NAME,
            FIELD_PRODUCT_MODEL,
        )
    ).lower()
    if "shelly" in text or "3em" in text or "meter" in text or "ct" in text:
        return True
    return str(item.get(FIELD_SUB_TYPE) or "") == SMART_METER_SUBTYPE


def smart_meter_accessories(source: dict[str, Any]) -> list[dict[str, Any]]:
    """Return Smart-Meter accessory metadata from coordinator payload or index."""
    accessories: Any = source.get(FIELD_ACCESSORIES)
    if not isinstance(accessories, list):
        system = source.get(PAYLOAD_SYSTEM) or source.get(PAYLOAD_SYSTEM_META) or {}
        accessories = system.get(FIELD_ACCESSORIES) if isinstance(system, dict) else []
    if not isinstance(accessories, list):
        return []
    return [
        item
        for item in accessories
        if isinstance(item, dict) and is_smart_meter_accessory(item)
    ]


def smart_meter_accessory_device_id(source: dict[str, Any]) -> str | None:
    """Return the app's subDeviceId for CT statistic endpoints."""
    for item in smart_meter_accessories(source):
        dev_id = (
            item.get(FIELD_DEVICE_ID) or item.get(FIELD_ID) or item.get(FIELD_DEV_ID)
        )
        if dev_id is not None:
            return str(dev_id)

    ct = source.get(PAYLOAD_CT_METER) or {}
    if isinstance(ct, dict):
        dev_id = ct.get(FIELD_DEVICE_ID) or ct.get(FIELD_ID) or ct.get(FIELD_DEV_ID)
        if dev_id is not None:
            return str(dev_id)
    return None


def has_smart_meter_accessory(payload: dict[str, Any]) -> bool:
    """Return True when discovery metadata contains a CT/smart meter accessory."""
    return bool(smart_meter_accessories(payload))


def has_subdevice_accessory_or_bucket(
    payload: dict[str, Any],
    *,
    dev_type: int,
    bucket: str,
) -> bool:
    """Return True when discovery or a cached bucket mentions a subdevice."""
    target_type = str(dev_type)
    system = payload.get(PAYLOAD_SYSTEM) or payload.get(PAYLOAD_SYSTEM_META) or {}
    accessories: Any = payload.get(FIELD_ACCESSORIES)
    if not isinstance(accessories, list) and isinstance(system, dict):
        accessories = system.get(FIELD_ACCESSORIES)
    if isinstance(accessories, list):
        for item in accessories:
            if not isinstance(item, dict):
                continue
            item_type = item.get(FIELD_DEV_TYPE) or item.get(FIELD_DEVICE_TYPE)
            if str(item_type) == target_type:
                return True
    items = payload.get(bucket)
    return isinstance(items, list) and any(isinstance(item, dict) for item in items)


def has_meter_head_accessory(payload: dict[str, Any]) -> bool:
    """Return True when discovery or a prior MQTT reply mentions a meter head."""
    if has_subdevice_accessory_or_bucket(
        payload,
        dev_type=SUBDEVICE_DEV_TYPE_METER_HEAD,
        bucket=PAYLOAD_METER_HEADS,
    ):
        return True
    return has_subdevice_accessory_or_bucket(
        payload,
        dev_type=SUBDEVICE_DEV_TYPE_METER,
        bucket=PAYLOAD_METER_HEADS,
    )


def has_smart_plug_accessory(payload: dict[str, Any]) -> bool:
    """Return True when discovery or a prior MQTT reply mentions a smart plug."""
    return has_subdevice_accessory_or_bucket(
        payload,
        dev_type=SUBDEVICE_DEV_TYPE_SOCKET,
        bucket=PAYLOAD_SMART_PLUGS,
    )


def has_breaker_accessory(payload: dict[str, Any]) -> bool:
    """Return True when discovery or a prior MQTT reply mentions a breaker."""
    return has_subdevice_accessory_or_bucket(
        payload,
        dev_type=SUBDEVICE_DEV_TYPE_BREAKER,
        bucket=PAYLOAD_CIRCUIT_PROPERTY,
    )


def has_sub_device_accessory(payload: dict[str, Any]) -> bool:
    """Return True when discovery or a prior MQTT reply mentions generic subdevices."""
    items = payload.get(PAYLOAD_SUBDEVICES)
    if isinstance(items, list) and any(isinstance(item, dict) for item in items):
        return True
    system = payload.get(PAYLOAD_SYSTEM) or payload.get(PAYLOAD_SYSTEM_META) or {}
    accessories: Any = payload.get(FIELD_ACCESSORIES)
    if not isinstance(accessories, list) and isinstance(system, dict):
        accessories = system.get(FIELD_ACCESSORIES)
    if isinstance(accessories, list):
        for item in accessories:
            if not isinstance(item, dict):
                continue
            item_type = str(
                item.get(FIELD_DEV_TYPE) or item.get(FIELD_DEVICE_TYPE) or ""
            )
            if item_type in {
                SUBDEVICE_TYPE_SMOKE,
                SUBDEVICE_TYPE_TEMP_HUMIDITY,
                SUBDEVICE_TYPE_WATER_LEAK,
            }:
                return True
    return False


def subdevice_accessories(
    payload: dict[str, Any],
    *,
    dev_type: int,
) -> list[dict[str, Any]]:
    """Return discovery accessories matching a HomeSubDeviceType value."""
    target_type = str(dev_type)
    system = payload.get(PAYLOAD_SYSTEM) or payload.get(PAYLOAD_SYSTEM_META) or {}
    accessories: Any = payload.get(FIELD_ACCESSORIES)
    if not isinstance(accessories, list) and isinstance(system, dict):
        accessories = system.get(FIELD_ACCESSORIES)
    if not isinstance(accessories, list):
        return []
    return [
        item
        for item in accessories
        if isinstance(item, dict)
        and str(item.get(FIELD_DEV_TYPE) or item.get(FIELD_DEVICE_TYPE) or "")
        == target_type
    ]


def _smart_plug_source_payload(plug: dict[str, Any]) -> dict[str, Any]:
    """Resolve equivalent fields within one source before applying priority."""
    normalized = dict(plug)
    for canonical, alias in (
        (FIELD_IN_PW, FIELD_IP),
        (FIELD_OUT_PW, FIELD_OP),
        (FIELD_SWITCH_STATE, FIELD_SYS_SWITCH),
    ):
        if not is_blank(normalized.get(canonical)):
            continue
        value = plug.get(alias)
        if canonical != FIELD_SWITCH_STATE:
            value = safe_float(value)
        if not is_blank(value):
            normalized[canonical] = value
    return normalized


def _smart_plug_cloud_aliases(plug: dict[str, Any]) -> frozenset[str]:
    """Retain cloud fields even when their text also appears in serial fields."""
    return smart_plug_identity_aliases({
        key: plug.get(key) for key in (FIELD_DEVICE_ID, FIELD_ID, FIELD_DEV_ID)
    })


def _smart_plug_alias_groups(
    records: list[dict[str, Any]], *, serial_only: bool
) -> dict[str, set[str]]:
    """Group identities linked within records without guessing from position."""
    groups: dict[str, set[str]] = {}
    for record in records:
        aliases = smart_plug_serial_aliases(record)
        if not serial_only:
            aliases = _smart_plug_cloud_aliases(record)
        linked = set(aliases)
        for alias in aliases:
            linked.update(groups.get(alias, ()))
        for alias in linked:
            groups[alias] = linked
    return groups


def smart_plug_payloads(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Resolve each identified socket from discovery and accepted telemetry.

    Discovery metadata fills gaps per plug, even when another plug already has
    telemetry. Present ``smart_plugs`` fields take precedence. Match only the
    explicit, unambiguous serial/cloud-id aliases; never infer identity from position.
    The returned dictionaries are copies and do not modify coordinator data.
    """
    records: list[dict[str, Any]] = []
    for section in (
        payload.get(PAYLOAD_SYSTEM_META),
        payload.get(PAYLOAD_SYSTEM),
        payload,
    ):
        if not isinstance(section, dict):
            continue
        accessories = subdevice_accessories(
            {FIELD_ACCESSORIES: section.get(FIELD_ACCESSORIES)},
            dev_type=SUBDEVICE_DEV_TYPE_SOCKET,
        )
        records.extend(sorted_smart_plugs(accessories))
    records.extend(sorted_smart_plugs(payload.get(PAYLOAD_SMART_PLUGS)))
    serial_groups = _smart_plug_alias_groups(records, serial_only=True)
    cloud_groups = _smart_plug_alias_groups(records, serial_only=False)
    alias_owners: dict[str, set[str]] = {}
    for plug in records:
        serials = smart_plug_serial_aliases(plug)
        if not serials:
            continue
        owner = min(serial_groups[next(iter(serials))])
        for alias in _smart_plug_cloud_aliases(plug):
            for linked in cloud_groups.get(alias, {alias}):
                alias_owners.setdefault(linked, set()).add(owner)
    by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    for plug in records:
        serials = smart_plug_serial_aliases(plug)
        if serials:
            identity = ("serial", min(serial_groups[next(iter(serials))]))
        else:
            aliases = _smart_plug_cloud_aliases(plug)
            owners = set().union(*(alias_owners.get(alias, set()) for alias in aliases))
            if len(owners) > 1:
                continue
            identity = (
                ("serial", next(iter(owners)))
                if owners
                else ("cloud", min(cloud_groups[next(iter(aliases))]))
            )
        by_identity[identity] = merge_present_dict_values(
            by_identity.get(identity, {}), _smart_plug_source_payload(plug)
        )
    return sorted_smart_plugs(list(by_identity.values()))


def smart_plug_payload(payload: dict[str, Any], serial: str) -> dict[str, Any]:
    """Return the current data for one captured plug identity, or no data."""
    matches = [
        plug
        for plug in smart_plug_payloads(payload)
        if serial in smart_plug_identity_aliases(plug)
    ]
    return matches[0] if len(matches) == 1 else {}


@dataclass
class _SmartPlugEntityAliases:
    """Explicit aliases retained for one entity identity during its lifetime."""

    aliases: set[str]
    serials: set[str]
    key: str
    clouds: set[str] = dataclass_field(default_factory=set)


def _smart_plug_entity_aliases_match(
    known: _SmartPlugEntityAliases, plug: dict[str, Any]
) -> bool:
    """Match retained proof within its namespace, or through an explicit dual link."""
    serials = smart_plug_serial_aliases(plug)
    if serials and known.serials:
        return bool(serials & known.serials)
    return bool(_smart_plug_cloud_aliases(plug) & known.clouds)


def _smart_plug_entity_alias_registry(
    coordinator: JackerySolarVaultCoordinator, device_id: str
) -> dict[str, _SmartPlugEntityAliases]:
    """Share captured socket identities between the entity platforms."""
    registry = getattr(coordinator, "_smart_plug_entity_aliases", None)
    if not isinstance(registry, dict):
        registry = {}
        coordinator._smart_plug_entity_aliases = registry  # ruff: ignore[private-member-access]  # Shared coordinator-owned runtime cache.
    return cast("dict[str, dict[str, _SmartPlugEntityAliases]]", registry).setdefault(
        device_id, {}
    )


def _unambiguous_smart_plug_aliases(
    plugs: list[dict[str, Any]], plug: dict[str, Any]
) -> set[str]:
    """Exclude aliases explicitly claimed by more than one resolved socket."""
    return {
        alias
        for alias in smart_plug_identity_aliases(plug)
        if sum(alias in smart_plug_identity_aliases(candidate) for candidate in plugs)
        == 1
    }


def _ambiguous_smart_plug_entity_aliases(
    coordinator: JackerySolarVaultCoordinator, device_id: str, aliases: set[str]
) -> set[str]:
    """Reject historical ownership conflicts in memory and the same HA entry."""
    registry = _smart_plug_entity_alias_registry(coordinator, device_id)
    ambiguous = {
        alias
        for alias in aliases
        if sum(alias in known.clouds for known in registry.values()) > 1
    }
    entry = getattr(coordinator, "config_entry", None)
    hass = getattr(coordinator, "hass", None)
    if entry is not None and isinstance(hass, HomeAssistant):
        devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        for alias in aliases:
            prefix = (
                f"{device_id}_smart_plug_ambiguous:{entry.entry_id}:"
                f"{json.dumps(alias)}:"
            )
            if any(
                domain == DOMAIN and identifier.startswith(prefix)
                for device in devices
                for domain, identifier in device.identifiers
            ):
                ambiguous.add(alias)
    return ambiguous


def _smart_plug_device_marker_values(device: dr.DeviceEntry, prefix: str) -> set[str]:
    """Read exact alias values from one device's parent-scoped registry markers."""
    return {
        value.removeprefix(prefix)
        for domain, value in device.identifiers
        if domain == DOMAIN and value.startswith(prefix)
    }


def _smart_plug_registry_markers(
    device: dr.DeviceEntry, device_id: str, kind: str
) -> set[str]:
    """Read one exact persisted socket proof in its serial or cloud namespace."""
    return _smart_plug_device_marker_values(device, f"{device_id}_smart_plug_{kind}:")


def _registered_smart_plug_identities(
    coordinator: JackerySolarVaultCoordinator,
    device_id: str,
    aliases: set[str],
    serials: frozenset[str],
    plug: dict[str, Any],
) -> dict[str, _SmartPlugEntityAliases]:
    """Recover exact captured identities from HA registries after a reload."""
    entry = getattr(coordinator, "config_entry", None)
    hass = getattr(coordinator, "hass", None)
    if entry is None or not isinstance(hass, HomeAssistant):
        return {}
    devices = dr.async_get(hass)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    identities: dict[str, _SmartPlugEntityAliases] = {}
    for alias in aliases:
        key = stable_subdevice_key("smart_plug", alias, 1)
        for identifier in (
            f"{device_id}_{key}",
            f"{device_id}_smart_plug_serial:{alias}",
            f"{device_id}_smart_plug_cloud:{alias}",
            f"{device_id}_smart_plug_identity:{alias}",
            f"{device_id}_smart_plug_alias:{entry.entry_id}:{alias}",
        ):
            device = devices.async_get_device_by_identifier(
                (DOMAIN, identifier), entry.entry_id
            )
            if device is None:
                continue
            persisted = _smart_plug_registry_markers(device, device_id, "identity")
            proven_serials = _smart_plug_registry_markers(device, device_id, "serial")
            proven_aliases = _smart_plug_device_marker_values(
                device, f"{device_id}_smart_plug_alias:{entry.entry_id}:"
            ) | _smart_plug_registry_markers(device, device_id, "cloud")
            if serials and proven_serials and not serials & proven_serials:
                continue
            # Serial markers and cloud alias markers retain distinct provenance.
            # A legacy captured cloud key remains proof when it differs from every
            # persisted physical serial; bare metadata requires a current dual link.
            proven_aliases.update(persisted - proven_serials)
            if serials and _smart_plug_cloud_aliases(plug):
                proven_aliases.update(
                    _smart_plug_cloud_aliases(plug).intersection({device.serial_number})
                )
                if not proven_serials and device.serial_number in serials:
                    proven_serials.update(serials)
            if (
                device.serial_number not in aliases
                and not persisted & aliases
                and not proven_serials & aliases
                and not proven_aliases & aliases
            ):
                continue
            captured = persisted or {alias}
            for identity in captured:
                keys = _smart_plug_registry_markers(device, device_id, "key") or {
                    stable_subdevice_key("smart_plug", identity, 1)
                }
                for captured_key in keys:
                    prefix = f"{device_id}_{captured_key}_"
                    if not any(
                        entity.device_id == device.id
                        and entity.unique_id.startswith(prefix)
                        for entity in entities
                    ):
                        continue
                    known = _SmartPlugEntityAliases(
                        captured | proven_serials | proven_aliases,
                        proven_serials,
                        captured_key,
                        proven_aliases,
                    )
                    if _smart_plug_entity_aliases_match(known, plug):
                        identities[identity] = known
    return identities


def _safe_smart_plug_cloud_markers(
    devices: dr.DeviceRegistry, device: dr.DeviceEntry, device_id: str, clouds: set[str]
) -> set[tuple[str, str]]:
    """Keep compatibility markers from joining distinct devices across entries."""
    markers: set[tuple[str, str]] = set()
    for cloud in clouds:
        marker = (DOMAIN, f"{device_id}_smart_plug_cloud:{cloud}")
        if not any(
            owner.id != device.id
            for owner in devices.async_get_devices(identifiers={marker})
        ):
            markers.add(marker)
    return markers


def _persist_smart_plug_serial_aliases(
    coordinator: JackerySolarVaultCoordinator,
    device_id: str,
    identity: str,
    known: _SmartPlugEntityAliases,
    plug: dict[str, Any],
) -> None:
    """Persist exact current aliases, and disable conflicting historical ownership."""
    entry = getattr(coordinator, "config_entry", None)
    hass = getattr(coordinator, "hass", None)
    if entry is None or not isinstance(hass, HomeAssistant):
        return
    devices = dr.async_get(hass)
    device = devices.async_get_device_by_identifier(
        (DOMAIN, f"{device_id}_{known.key}"), entry.entry_id
    )
    if device is None or device.serial_number not in known.aliases:
        return
    current_aliases = _unambiguous_smart_plug_aliases(
        smart_plug_payloads((coordinator.data or {}).get(device_id, {})), plug
    )
    raw_aliases = smart_plug_identity_aliases(plug)
    ambiguous = set(_smart_plug_cloud_aliases(plug)) - current_aliases
    ambiguous.update(
        _ambiguous_smart_plug_entity_aliases(coordinator, device_id, set(raw_aliases))
    )
    alias_marker = f"{device_id}_smart_plug_alias:{entry.entry_id}:"
    previous_aliases = _smart_plug_device_marker_values(
        device, alias_marker
    ) | _smart_plug_registry_markers(device, device_id, "cloud")
    for alias in (set(_smart_plug_cloud_aliases(plug)) & current_aliases) | ambiguous:
        markers = {
            (DOMAIN, f"{alias_marker}{alias}"),
            (DOMAIN, f"{device_id}_smart_plug_cloud:{alias}"),
        }
        for owner in devices.async_get_devices(
            identifiers=markers, config_entry_id=entry.entry_id
        ):
            if owner.id == device.id:
                continue
            ambiguous.add(alias)
            tombstone = (
                DOMAIN,
                (
                    f"{device_id}_smart_plug_ambiguous:{entry.entry_id}:"
                    f"{json.dumps(alias)}:{owner.id}"
                ),
            )
            devices.async_update_device(
                owner.id, new_identifiers=(owner.identifiers - markers) | {tombstone}
            )
    retained = set(_smart_plug_cloud_aliases(plug)) & current_aliases
    retained.update(previous_aliases)
    retained.difference_update(ambiguous)
    identifiers = {
        (domain, value)
        for domain, value in device.identifiers
        if (domain, value)
        not in {(DOMAIN, f"{alias_marker}{alias}") for alias in ambiguous}
        | {(DOMAIN, f"{device_id}_smart_plug_cloud:{alias}") for alias in ambiguous}
    } | {
        (DOMAIN, f"{device_id}_smart_plug_identity:{identity}"),
        (DOMAIN, f"{device_id}_smart_plug_key:{known.key}"),
        *((DOMAIN, f"{alias_marker}{alias}") for alias in retained),
        *_safe_smart_plug_cloud_markers(devices, device, device_id, retained),
        *(
            (
                DOMAIN,
                (
                    f"{device_id}_smart_plug_ambiguous:{entry.entry_id}:"
                    f"{json.dumps(alias)}:{device.id}"
                ),
            )
            for alias in ambiguous
        ),
        *(
            (DOMAIN, f"{device_id}_smart_plug_serial:{serial}")
            for serial in known.serials
        ),
    }
    if any(
        owner.id != device.id
        for owner in devices.async_get_devices(
            identifiers=identifiers, config_entry_id=entry.entry_id
        )
    ):
        return
    serial = (
        smart_plug_serial(plug)
        if smart_plug_serial_aliases(plug)
        else device.serial_number
    )
    if identifiers != device.identifiers or serial != device.serial_number:
        devices.async_update_device(
            device.id, new_identifiers=identifiers, serial_number=serial
        )


def _new_smart_plug_entity_key(
    coordinator: JackerySolarVaultCoordinator,
    device_id: str,
    identity: str,
    aliases: set[str],
    registry: dict[str, _SmartPlugEntityAliases],
) -> str:
    """Preserve existing keys and disambiguate a new exact identity's slug."""
    key = stable_subdevice_key("smart_plug", identity, 1)
    occupied = any(known.key == key for known in registry.values())
    entry = getattr(coordinator, "config_entry", None)
    hass = getattr(coordinator, "hass", None)
    if not occupied and entry is not None and isinstance(hass, HomeAssistant):
        device = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, f"{device_id}_{key}"), entry.entry_id
        )
        occupied = device is not None and device.serial_number not in aliases
    if occupied:
        key = f"{key}_{hashlib.sha256(identity.encode()).hexdigest()[:12]}"
    return key


def smart_plug_entity_identity(
    coordinator: JackerySolarVaultCoordinator,
    device_id: str,
    plug: dict[str, Any],
) -> str | None:
    """Retain the first registered identity when a proven alias arrives later."""
    registry = _smart_plug_entity_alias_registry(coordinator, device_id)
    plugs = smart_plug_payloads((coordinator.data or {}).get(device_id, {}))
    aliases = _unambiguous_smart_plug_aliases(plugs, plug)
    if not aliases:
        return None
    serials = smart_plug_serial_aliases(plug)
    if not serials and _ambiguous_smart_plug_entity_aliases(
        coordinator, device_id, aliases
    ):
        return None
    matches = [
        identity
        for identity, known in registry.items()
        if aliases & known.aliases and _smart_plug_entity_aliases_match(known, plug)
    ]
    registered = {}
    if not matches:
        registered = _registered_smart_plug_identities(
            coordinator, device_id, aliases, serials, plug
        )
        matches = sorted(registered)
    if len(matches) > 1:
        return None
    identity = matches[0] if matches else smart_plug_serial(plug)
    if identity is not None:
        known = registry.get(identity)
        if known is not None and not matches and not serials & known.serials:
            return None
        if known is None:
            known = registered.get(identity)
            if known is None:
                entry = getattr(coordinator, "config_entry", None)
                hass = getattr(coordinator, "hass", None)
                if entry is not None and isinstance(hass, HomeAssistant):
                    key = stable_subdevice_key("smart_plug", identity, 1)
                    device = dr.async_get(hass).async_get_device_by_identifier(
                        (DOMAIN, f"{device_id}_{key}"), entry.entry_id
                    )
                    if (
                        device is not None
                        and device.serial_number == identity
                        and any(
                            entity.device_id == device.id
                            and entity.unique_id.startswith(f"{device_id}_{key}_")
                            for entity in er.async_entries_for_config_entry(
                                er.async_get(hass), entry.entry_id
                            )
                        )
                    ):
                        return None
                key = _new_smart_plug_entity_key(
                    coordinator, device_id, identity, aliases, registry
                )
                known = _SmartPlugEntityAliases(set(), set(), key)
            registry[identity] = known
        known.aliases.update(aliases)
        if serials:
            known.aliases.update(smart_plug_identity_aliases(plug))
        known.serials.update(serials)
        known.clouds.update(_smart_plug_cloud_aliases(plug))
        _persist_smart_plug_serial_aliases(
            coordinator, device_id, identity, known, plug
        )
    return identity


def smart_plug_entity_key(
    coordinator: JackerySolarVaultCoordinator, device_id: str, identity: str
) -> str:
    """Return the captured collision-safe key shared by socket platforms."""
    return _smart_plug_entity_alias_registry(coordinator, device_id)[identity].key


def smart_plug_entity_payload(
    coordinator: JackerySolarVaultCoordinator, device_id: str, identity: str
) -> dict[str, Any]:
    """Follow retained exact aliases while refusing an ambiguous or replaced socket."""
    payload = (coordinator.data or {}).get(device_id, {})
    registry = _smart_plug_entity_alias_registry(coordinator, device_id)
    known = registry.get(identity)
    if known is None:
        plug = smart_plug_payload(payload, identity)
        if plug and smart_plug_entity_identity(coordinator, device_id, plug) is None:
            return {}
        return plug
    plugs = smart_plug_payloads(payload)
    matches = [
        plug
        for plug in plugs
        if known.aliases & _unambiguous_smart_plug_aliases(plugs, plug)
        and (
            smart_plug_serial_aliases(plug)
            or not _ambiguous_smart_plug_entity_aliases(
                coordinator, device_id, set(smart_plug_identity_aliases(plug))
            )
        )
        and _smart_plug_entity_aliases_match(known, plug)
    ]
    if len(matches) != 1:
        return {}
    plug = matches[0]
    known.aliases.update(_unambiguous_smart_plug_aliases(plugs, plug))
    known.serials.update(smart_plug_serial_aliases(plug))
    known.clouds.update(_smart_plug_cloud_aliases(plug))
    _persist_smart_plug_serial_aliases(coordinator, device_id, identity, known, plug)
    return plug


def _smart_plug_telemetry_patch(
    payload: dict[str, Any],
    plug: dict[str, Any],
    updates: dict[str, Any],
) -> list[Any]:
    """Patch accepted telemetry without copying a resolved discovery snapshot."""
    existing = payload.get(PAYLOAD_SMART_PLUGS)
    telemetry = list(existing) if isinstance(existing, list) else []
    touched = False
    for index, record in enumerate(telemetry):
        identity = smart_plug_serial(record)
        if identity is not None and smart_plug_payload(payload, identity) == plug:
            telemetry[index] = {**record, **updates}
            touched = True
    if not touched:
        identity_field = next(
            key
            for key in (
                FIELD_DEVICE_SN,
                FIELD_DEV_SN,
                FIELD_SN,
                FIELD_DEVICE_ID,
                FIELD_ID,
                FIELD_DEV_ID,
            )
            if not is_blank(plug.get(key))
        )
        # Keep one routing identity, not discovery's changing cloud binding.
        telemetry.append({identity_field: plug[identity_field], **updates})
    return telemetry


def subdevice_stat_id(
    payload: dict[str, Any],
    subdevice: dict[str, Any],
    *,
    dev_type: int,
) -> str | None:
    """Resolve the accessory id needed by app statistic endpoints."""
    direct_id = subdevice_id(subdevice)
    if direct_id:
        return direct_id
    serial = subdevice_serial(subdevice)
    candidates = subdevice_accessories(payload, dev_type=dev_type)
    if serial:
        for item in candidates:
            if subdevice_serial(item) == serial:
                return subdevice_id(item)
    if len(candidates) == 1:
        return subdevice_id(candidates[0])
    return None


def entry_subdevice_candidates(
    entry: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return known accessory dictionaries for one coordinator entry."""
    candidates: list[dict[str, Any]] = []
    system = entry.get(PAYLOAD_SYSTEM) or entry.get(PAYLOAD_SYSTEM_META) or {}
    accessories = system.get(FIELD_ACCESSORIES) if isinstance(system, dict) else []
    if isinstance(accessories, list):
        candidates.extend(item for item in accessories if isinstance(item, dict))
    ct = entry.get(PAYLOAD_CT_METER)
    if isinstance(ct, dict):
        candidates.append(ct)
    for bucket in (PAYLOAD_SMART_PLUGS, PAYLOAD_METER_HEADS):
        items = entry.get(bucket)
        if isinstance(items, list):
            candidates.extend(item for item in items if isinstance(item, dict))
    return candidates


def _expected_battery_pack_count(
    raw_expected: object,
    rejection_callback: Callable[[str], None] | None = None,
) -> int:
    """Parse ``batNum`` while reporting schema versus value failures."""
    if is_blank(raw_expected):
        return 0
    if isinstance(raw_expected, bool) or not isinstance(
        raw_expected, str | int | float
    ):
        if rejection_callback is not None:
            rejection_callback("battery_pack_bat_num_type_error")
        return 0
    try:
        return max(0, int(float(raw_expected)))
    except (ValueError, OverflowError):  # fmt: skip
        if rejection_callback is not None:
            rejection_callback("battery_pack_bat_num_value_error")
        return 0


def battery_packs_need_query(
    payload: dict[str, Any],
    *,
    rejection_callback: Callable[[str], None] | None = None,
) -> bool:
    """Return True when add-on packs exist or are expected."""
    raw_props = payload.get(PAYLOAD_PROPERTIES) or {}
    props = raw_props if isinstance(raw_props, dict) else {}
    raw_http_props = payload.get(PAYLOAD_HTTP_PROPERTIES) or {}
    if isinstance(raw_http_props, dict) and raw_http_props:
        props = merge_present_dict_values(props, raw_http_props)
    expected = _expected_battery_pack_count(
        props.get(FIELD_BAT_NUM),
        rejection_callback,
    )
    packs = payload.get(PAYLOAD_BATTERY_PACKS)
    if not isinstance(packs, list):
        return expected > 0
    if expected > 0:
        return True
    return bool(packs)


# ---------------------------------------------------------------------------
# MQTT envelope normalization
# ---------------------------------------------------------------------------


def normalize_local_mqtt_payload(
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Wrap a body-only LAN MQTT payload in the cloud-MQTT envelope when.

    necessary.

    A payload is already envelope-shaped only when ``body`` or ``data`` is a
    dictionary.  Some third-party bridges add ``messageType``/``actionId`` to an
    otherwise body-only payload; treating those scalar metadata fields as proof
    of an envelope drops every top-level live value.

    Returns:
        dict: The original payload (if already envelope-like) or a new envelope
        containing the payload under FIELD_BODY with copied device identifier keys when
        present.
    """
    local_timestamp = payload.get("ts")
    has_local_timestamp = (
        isinstance(local_timestamp, (int, float, str))
        and not isinstance(local_timestamp, bool)
        and not is_blank(local_timestamp)
    )
    if isinstance(payload.get(FIELD_BODY), dict) or isinstance(
        payload.get(FIELD_DATA),
        dict,
    ):
        normalized = dict(payload)
        if FIELD_TIMESTAMP not in normalized and has_local_timestamp:
            normalized[FIELD_TIMESTAMP] = local_timestamp
        return normalized
    envelope_keys = {
        FIELD_MESSAGE_TYPE,
        FIELD_ACTION_ID,
        FIELD_TIMESTAMP,
        FIELD_DEVICE_ID,
        FIELD_DEV_ID,
        FIELD_DEVICE_SN,
        FIELD_DEV_SN,
        FIELD_SN,
    }
    if (
        first_nonblank_int(payload.get(FIELD_DEV_TYPE), payload.get(FIELD_DEVICE_TYPE))
        == SUBDEVICE_DEV_TYPE_BATTERY_PACK
    ):
        # HomeSubModel uses the body serial to identify a pack increment.
        # Its parent is identified separately by deviceId or the device topic.
        envelope_keys -= {FIELD_DEVICE_SN, FIELD_DEV_SN, FIELD_SN}
    body = {
        key: value
        for key, value in payload.items()
        if key not in envelope_keys and key != "ts"
    }
    envelope: dict[str, Any] = {
        key: value
        for key, value in payload.items()
        if key in envelope_keys and value is not None
    }
    if FIELD_TIMESTAMP not in envelope and has_local_timestamp:
        envelope[FIELD_TIMESTAMP] = local_timestamp
    envelope[FIELD_BODY] = body
    return envelope


_SHELLY_RPC_STATUS_METHOD: Final = "NotifyStatus"
_SHELLY_RPC_EM_COMPONENT: Final = "em:0"
_SHELLY_RPC_EMDATA_COMPONENT: Final = "emdata:0"
_SHELLY_RPC_MAC_RE: Final = re.compile(r"([0-9a-fA-F]{12})$")


def _shelly_rpc_float_fields(
    source: Mapping[str, Any],
    target_by_source: Mapping[str, str],
) -> dict[str, float]:
    """Return numeric Shelly fields under their Jackery CT wire keys."""
    result: dict[str, float] = {}
    for source_key, target_key in target_by_source.items():
        value = safe_float(source.get(source_key))
        if value is not None:
            result[target_key] = value
    return result


def _set_shelly_directional_power(
    update: dict[str, Any],
    value: float,
    *,
    signed_key: str,
    import_key: str,
    export_key: str,
) -> None:
    """Map one signed Shelly watt value to signed and directional CT fields."""
    update[signed_key] = value
    update[import_key] = max(value, 0.0)
    update[export_key] = max(-value, 0.0)


def _apply_shelly_rpc_power(
    update: dict[str, Any],
    em: Mapping[str, Any],
) -> None:
    """Merge one Shelly ``em:0`` status object into a CT update."""
    phase_specs = (
        (
            "a_act_power",
            FIELD_CT_POWER1,
            FIELD_CT_A_PHASE_POWER,
            FIELD_CT_A_NEGATIVE_PHASE_POWER,
        ),
        (
            "b_act_power",
            FIELD_CT_POWER2,
            FIELD_CT_B_PHASE_POWER,
            FIELD_CT_B_NEGATIVE_PHASE_POWER,
        ),
        (
            "c_act_power",
            FIELD_CT_POWER3,
            FIELD_CT_C_PHASE_POWER,
            FIELD_CT_C_NEGATIVE_PHASE_POWER,
        ),
    )
    signed_phases: list[float] = []
    for source_key, signed_key, import_key, export_key in phase_specs:
        value = safe_float(em.get(source_key))
        if value is None:
            continue
        signed_phases.append(value)
        _set_shelly_directional_power(
            update,
            value,
            signed_key=signed_key,
            import_key=import_key,
            export_key=export_key,
        )
    total_power = safe_float(em.get("total_act_power"))
    if total_power is None and signed_phases:
        total_power = sum(signed_phases)
    if total_power is not None:
        _set_shelly_directional_power(
            update,
            total_power,
            signed_key=FIELD_CT_POWER,
            import_key=FIELD_CT_TOTAL_PHASE_POWER,
            export_key=FIELD_CT_TOTAL_NEGATIVE_PHASE_POWER,
        )

    update.update(
        _shelly_rpc_float_fields(
            em,
            {
                "a_voltage": FIELD_CT_VOLT1,
                "b_voltage": FIELD_CT_VOLT2,
                "c_voltage": FIELD_CT_VOLT3,
                "a_current": FIELD_CT_CURRENT1,
                "b_current": FIELD_CT_CURRENT2,
                "c_current": FIELD_CT_CURRENT3,
                "total_current": FIELD_CT_CURRENT,
                "a_pf": FIELD_CT_POWER_FACTOR1,
                "b_pf": FIELD_CT_POWER_FACTOR2,
                "c_pf": FIELD_CT_POWER_FACTOR3,
                "a_aprt_power": FIELD_CT_APPARENT_POWER1,
                "b_aprt_power": FIELD_CT_APPARENT_POWER2,
                "c_aprt_power": FIELD_CT_APPARENT_POWER3,
                "total_aprt_power": FIELD_CT_APPARENT_POWER,
            },
        )
    )
    for source_keys, target_key in (
        (("a_voltage", "b_voltage", "c_voltage"), FIELD_CT_VOLT),
        (("a_freq", "b_freq", "c_freq"), FIELD_CT_FREQUENCY),
        (("a_pf", "b_pf", "c_pf"), FIELD_CT_POWER_FACTOR),
    ):
        values = [
            value
            for key in source_keys
            if (value := safe_float(em.get(key))) is not None
        ]
        if values:
            update[target_key] = sum(values) / len(values)


def _apply_shelly_rpc_energy(
    update: dict[str, Any],
    emdata: Mapping[str, Any],
) -> None:
    """Merge one Shelly ``emdata:0`` lifetime-counter object into CT fields."""
    update.update(
        _shelly_rpc_float_fields(
            emdata,
            {
                "a_total_act_energy": FIELD_CT_A_PHASE_ENERGY,
                "a_total_act_ret_energy": FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
                "b_total_act_energy": FIELD_CT_B_PHASE_ENERGY,
                "b_total_act_ret_energy": FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
                "c_total_act_energy": FIELD_CT_C_PHASE_ENERGY,
                "c_total_act_ret_energy": FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
                "total_act": FIELD_CT_TOTAL_PHASE_ENERGY,
                "total_act_ret": FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
            },
        )
    )


def shelly_rpc_ct_update(
    payload: Mapping[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    """Translate one pushed Shelly RPC status frame into Jackery CT fields."""
    nested_body = payload.get(FIELD_BODY)
    body = nested_body if isinstance(nested_body, Mapping) else payload
    if body.get("method") != _SHELLY_RPC_STATUS_METHOD:
        return None
    source_id = str(body.get("src") or "").strip()
    mac_match = _SHELLY_RPC_MAC_RE.search(source_id)
    if mac_match is None or "shelly" not in source_id.lower():
        return None
    params = body.get("params")
    if not isinstance(params, Mapping):
        return None

    update: dict[str, Any] = {
        FIELD_DEVICE_SN: mac_match.group(1).lower(),
        FIELD_SCAN_NAME: source_id.rsplit("-", 1)[0].lower(),
        FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_CT,
        FIELD_ONLINE_STATUS: 1,
    }
    em = params.get(_SHELLY_RPC_EM_COMPONENT)
    if isinstance(em, Mapping):
        _apply_shelly_rpc_power(update, em)
    emdata = params.get(_SHELLY_RPC_EMDATA_COMPONENT)
    if isinstance(emdata, Mapping):
        _apply_shelly_rpc_energy(update, emdata)
    identity_keys = {
        FIELD_DEVICE_SN,
        FIELD_SCAN_NAME,
        FIELD_DEV_TYPE,
        FIELD_ONLINE_STATUS,
    }
    if not any(key not in identity_keys for key in update):
        return None
    return str(update[FIELD_DEVICE_SN]), update


_LOCAL_MQTT_TOPIC_RE: Final = re.compile(
    r"(?:hb/app/[^/]+/device|hb/device/[^/]+/(?:event|status))"
)


def local_mqtt_topic_device_serial(topic: str) -> str | None:
    """Extract the host serial only from an exact device status/event topic."""
    match = re.fullmatch(r"hb/device/([^/]+)/(?:event|status)", topic)
    return match.group(1) if match else None


def mqtt_payload_observed_at(
    payload: Mapping[str, Any],
    skew_callback: Callable[[str], None] | None = None,
) -> datetime | None:
    """Return the trustworthy device timestamp carried by an MQTT envelope.

    Jackery cloud and third-party MQTT envelopes use ``timestamp`` as Unix
    seconds (milliseconds are accepted by :func:`parse_utc_datetime`). Invalid
    and future wall-clock values are ignored so a bad device clock cannot freeze
    later live updates. The caller still retains arrival-order semantics when no
    trustworthy protocol timestamp exists.

    ``skew_callback`` receives a reason whenever a timestamp is discarded, so
    ``rejection_metrics`` shows how often a device clock is out of tolerance
    instead of the drift silently disappearing.
    """
    raw_timestamp = payload.get(FIELD_TIMESTAMP)
    if is_blank(raw_timestamp):
        return None
    if not isinstance(raw_timestamp, datetime | int | float | str) or isinstance(
        raw_timestamp, bool
    ):
        if skew_callback is not None:
            skew_callback(f"unusable_timestamp_type_{type(raw_timestamp).__name__}")
        return None
    try:
        observed_at = parse_utc_datetime(raw_timestamp)
    except (TypeError, ValueError):  # fmt: skip
        if skew_callback is not None:
            skew_callback("unparsable_timestamp")
        return None
    if observed_at > utc_now():
        if skew_callback is not None:
            skew_callback("timestamp_in_future")
        return None
    return observed_at


# ---------------------------------------------------------------------------
# Property sanitization and normalization
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Battery-pack list merging
# ---------------------------------------------------------------------------


def _dict_list(value: object, *, limit: int | None = None) -> list[dict[str, Any]]:
    """Copy dictionary entries from a list-like payload boundary."""
    if not isinstance(value, list | tuple):
        return []
    items = [dict(item) for item in value if isinstance(item, dict)]
    return items if limit is None else items[:limit]


def merge_battery_pack_lists(
    current: object,
    updates: list[dict[str, Any]],
    *,
    allow_positional_matching: bool = True,
) -> list[dict[str, Any]]:
    """Merge incremental battery-pack telemetry into an existing pack list while.

    Overlay non-null update fields onto existing dict items, matching by device SN
    (FIELD_DEVICE_SN / FIELD_DEV_SN / FIELD_SN). Position is used only when an update
    has no serial identity; an unknown serial is appended instead of overwriting a
    different identified pack. Non-dict and None entries from the prior list are
    ignored. Values already learned from any transport remain available when a
    later partial frame omits them.

    Separate list containers do not prove matching physical positions and must
    disable positional matching; their anonymous rows remain independent.

    Every dict entry from the prior list is retained. The battery-pack *shape*
    predicate (``looks_like_battery_pack``) is intentionally NOT applied here: it is
    the discovery-time filter, not a merge-time filter. A pack that carries only
    ``batNum``/``batSoc``/``batTemp`` (no ``deviceSn``) is still a real pack and must
    survive a later MQTT frame that adds serial-numbered packs — otherwise the
    serial-numbered frame silently replaces the serial-less packs and the lifetime
    statistic gets reassigned to the wrong physical pack (2026-09-22).

    Returns:
        Merged list of battery pack dictionaries.
    """
    merged = [item for item in _dict_list(current) if isinstance(item, dict)]
    identity_keys = (FIELD_DEVICE_SN, FIELD_DEV_SN, FIELD_SN)
    index_by_sn: dict[str, int] = {}
    for idx, item in enumerate(merged):
        if (sn := battery_pack_serial(item)) is not None:
            index_by_sn[sn] = idx

    for update_idx, raw_update in enumerate(updates):
        update = {key: value for key, value in raw_update.items() if value is not None}
        for identity_key in identity_keys:
            identity = update.get(identity_key)
            if identity is None or (isinstance(identity, str) and not identity.strip()):
                update.pop(identity_key, None)
        sn = battery_pack_serial(update)
        target_idx = index_by_sn.get(sn) if sn is not None else None
        has_identity = any(key in update for key in identity_keys)
        if sn is None and has_identity:
            # Retain malformed identity evidence without assigning its telemetry
            # to an unrelated pack through the anonymous positional fallback.
            target_idx = next(
                (
                    idx
                    for idx, item in enumerate(merged)
                    if all(item.get(key) == update.get(key) for key in identity_keys)
                ),
                None,
            )
        elif allow_positional_matching and sn is None and update_idx < len(merged):
            target_idx = update_idx
        # If update has a serial, try to match by SN first.
        # If no match, check if there's a devType-only entry at the same position
        # (a devType-only entry has no serial but has FIELD_DEV_TYPE).
        positional_target_available = allow_positional_matching and target_idx is None
        if (
            positional_target_available
            and sn is not None
            and update_idx < len(merged)
            and battery_pack_serial(merged[update_idx]) is None
            and not any(merged[update_idx].get(key) for key in identity_keys)
        ):
            target_idx = update_idx

        if target_idx is None:
            merged.append(dict(update))
            target_idx = len(merged) - 1
            if sn is not None:
                index_by_sn[sn] = target_idx
        else:
            merged[target_idx] = merge_dict_values(merged[target_idx], update)
            if sn is not None:
                index_by_sn[sn] = target_idx

    # Prune devType-only "request selectors" (devType=1, no serial, no
    # telemetry) shadowed by an adjacent serial-bearing pack with telemetry.
    return [
        item
        for idx, item in enumerate(merged)
        if not _is_shadowed_pack_selector(merged, idx)
    ]


def _is_shadowed_pack_selector(merged: list[dict[str, Any]], idx: int) -> bool:
    """Return whether a serial-less selector entry has a real adjacent pack."""
    item = merged[idx]
    if battery_pack_serial(item) is not None:
        return False
    if str(item.get(FIELD_DEV_TYPE)) != str(
        SUBDEVICE_DEV_TYPE_BATTERY_PACK
    ) or looks_like_battery_pack(item, CT_METER_KEYS, BATTERY_PACK_HINT_KEYS):
        return False
    return any(
        battery_pack_serial(merged[adj_idx]) is not None
        and merged[adj_idx].get(FIELD_DEV_TYPE) == item.get(FIELD_DEV_TYPE)
        and looks_like_battery_pack(
            merged[adj_idx], CT_METER_KEYS, BATTERY_PACK_HINT_KEYS
        )
        for adj_idx in (idx - 1, idx + 1)
        if 0 <= adj_idx < len(merged)
    )


# ---------------------------------------------------------------------------
# Subdevice list merging
# ---------------------------------------------------------------------------


def merge_subdevice_lists_by_sn(
    current: object,
    updates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge a list of subdevice telemetry entries with incoming updates, matching by.

    device serial number when available.

    This returns a new list of subdevice dicts produced by:
    - copying dict items from `current` (non-dict entries are ignored),
    - removing keys with `None` values from each update before applying,
    - attempting to match each update to an existing item by serial number (checked in
    order: `deviceSn`, `devSn`, `sn`),
    - using the update's positional index only when it has no serial identity,
    - appending the update as a new item when neither a serial match nor a positional
    fallback is available,
    - overlaying update keys onto the matched item (existing keys are preserved when
    not present in the update).

    Parameters:
        current: Prior list-like state (may be None); only dict items are considered
        and copied.
        updates: Sequence of update dicts to merge; update keys with value `None` are
        ignored.

    Returns:
        list[dict[str, Any]]: The merged list of subdevice dictionaries.
    """
    merged = _dict_list(current)
    index_by_sn: dict[str, int] = {}
    for idx, item in enumerate(merged):
        if (sn := subdevice_serial(item)) is not None:
            index_by_sn[sn] = idx

    for update_idx, raw_update in enumerate(updates):
        update = {key: value for key, value in raw_update.items() if value is not None}
        sn = subdevice_serial(update)
        target_idx = index_by_sn.get(sn) if sn is not None else None
        if target_idx is None and sn is None and update_idx < len(merged):
            target_idx = update_idx

        if target_idx is None:
            merged.append(dict(update))
            if sn is not None:
                index_by_sn[sn] = len(merged) - 1
        else:
            merged[target_idx] = merge_dict_values(merged[target_idx], update)
            if sn is not None:
                index_by_sn[sn] = target_idx
    return merged


def merge_subdevice_list_by_identity(
    current: object,
    update: dict[str, Any],
) -> list[dict[str, Any]]:
    """Merge Shelly Cloud accessory data by stable identity values and return an.

    updated list.

    Builds a working copy of `current` (ignoring non-dict entries), removes keys with
    `None` from `update`, and computes identity values via `subdevice_identity_values`.
    If any existing item's identity set intersects the update's identity set, overlays
    the update onto that first matching item (using `merge_dict_values`) and returns
    the merged list. If no match is found and the cleaned update has identity values,
    appends the cleaned update. Non-dict entries in `current` are ignored in the
    resulting list.

    Parameters:
        current (Any): Prior list-like state; dict items are copied and non-dict
        entries are ignored.
        update (dict[str, Any]): Incoming accessory data; keys with `None` are
        discarded before matching.

    Returns:
        list[dict[str, Any]]: New list of subdevice dicts with the update merged into a
        matching identity entry or appended when no match exists.
    """
    cleaned = {key: value for key, value in update.items() if value is not None}
    merged = _dict_list(current)
    update_ids = subdevice_identity_values(cleaned)
    for idx, item in enumerate(merged):
        if update_ids and update_ids & subdevice_identity_values(item):
            merged[idx] = merge_dict_values(item, cleaned)
            return merged
    if cleaned and update_ids:
        merged.append(cleaned)
    return merged


def merge_smart_plug_lists(
    current: object,
    updates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge incremental smart-plug telemetry entries using device serial numbers to.

    align updates with existing entries.

    Parameters:
        current (Any): Prior list-like smart-plug state; may be None and may contain
        non-dict items — only dictionary items are considered when merging.
        updates (list[dict[str, Any]]): List of update dictionaries; update entries
        have `None` values removed before being merged.

    Returns:
        list[dict[str, Any]]: Merged list of smart-plug dictionaries where updates are
        overlaid onto existing entries matched by device serial number
        (`deviceSn`/`devSn`/`sn`), or by position only when the update has no serial.
    """
    return merge_subdevice_lists_by_sn(current, updates)


def merge_circuits(
    current: object,
    updates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge incremental circuit breaker telemetry using idx to align updates."""
    return _merge_subdevice_lists_by_fn(current, updates, circuit_id)


def merge_sub_devices(
    current: object,
    updates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge generic sub-device telemetry using serial numbers to align updates."""
    return _merge_subdevice_lists_by_fn(current, updates, sub_device_serial)


def _merge_subdevice_lists_by_fn(
    current: object,
    updates: list[dict[str, Any]],
    serial_fn: Callable[[object], str | None],
) -> list[dict[str, Any]]:
    """Merge a list of subdevice telemetry entries with incoming updates, matching by.

    identity extracted via serial_fn.
    """
    merged = _dict_list(current)
    index_by_sn: dict[str, int] = {}
    for idx, item in enumerate(merged):
        sn = serial_fn(item)
        if sn:
            index_by_sn[str(sn)] = idx

    for update_idx, raw_update in enumerate(updates):
        update = {key: value for key, value in raw_update.items() if value is not None}
        sn = serial_fn(update)
        target_idx = index_by_sn.get(str(sn)) if sn else None
        if target_idx is None and sn is None and update_idx < len(merged):
            target_idx = update_idx

        if target_idx is None:
            merged.append(dict(update))
            if sn:
                index_by_sn[str(sn)] = len(merged) - 1
        else:
            merged[target_idx] = merge_dict_values(merged[target_idx], update)
            if sn:
                index_by_sn[str(sn)] = target_idx
    return merged


def resolve_device_id_from_payload(payload: dict[str, Any]) -> str | None:
    """Extract the parent device identifier from a payload slice.

    Searches top-level keys in order: "deviceId", "device_id", then "id". If none are
    present or valid, and the payload contains a "properties" dict, searches "deviceId"
    and "device_id" there. Accepts string or integer values and returns the value as a
    stripped string.

    Returns:
        device_id (str | None): The extracted device identifier as a stripped string if
        found, `None` otherwise.
    """
    for key in ("deviceId", "device_id", "id"):
        value = payload.get(key)
        if (
            isinstance(value, str | int)
            and not isinstance(value, bool)
            and str(value).strip()
        ):
            return str(value).strip()
    props = payload.get("properties")
    if isinstance(props, dict):
        for key in ("deviceId", "device_id"):
            value = props.get(key)
            if (
                isinstance(value, str | int)
                and not isinstance(value, bool)
                and str(value).strip()
            ):
                return str(value).strip()
    return None


# ---------------------------------------------------------------------------
# OTA metadata merging
# ---------------------------------------------------------------------------


def merge_pack_ota(pack: dict[str, Any], ota: dict[str, Any]) -> None:
    """Merge OTA metadata into a battery pack dictionary in place.

    Copies the OTA version (from `currentVersion` or `version`) into both `version` and
    `currentVersion` on the pack. For each OTA key (isFirmwareUpgrade, targetVersion,
    targetModuleVersion, updateStatus, updateContent, upgradeType), if the key exists
    in `ota` and its value is not None, writes that key/value into `pack`.

    Parameters:
        pack (dict[str, Any]): Battery pack object to update in-place.
        ota (dict[str, Any]): OTA metadata source whose fields will be merged into
        `pack`.
    """
    current_version = ota.get(FIELD_CURRENT_VERSION) or ota.get(FIELD_VERSION)
    if current_version is not None:
        pack[FIELD_VERSION] = current_version
        pack[FIELD_CURRENT_VERSION] = current_version
    for key in (
        FIELD_IS_FIRMWARE_UPGRADE,
        FIELD_TARGET_VERSION,
        FIELD_TARGET_MODULE_VERSION,
        FIELD_UPDATE_STATUS,
        FIELD_UPDATE_CONTENT,
        FIELD_UPGRADE_TYPE,
    ):
        if key in ota and ota.get(key) is not None:
            pack[key] = ota.get(key)


def merge_battery_pack_ota_lists(
    current: object,
    ota_updates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge OTA metadata into a battery-pack list by matching serial numbers.

    and return an updated list capped to five entries.

    The function copies up to the first five dict items from `current`, then overlays
    OTA-related fields from `ota_updates` onto matching packs. Matching prefers
    serial-number keys (`deviceSn`, `devSn`, `sn`) and uses position only when the
    update has no serial. Only OTA keys that are present in an update and
    not `None` are applied. The function does not modify last-seen timestamps and
    always returns at most five pack dicts.

    Parameters:
        current (Any): Prior pack list (may be None or a heterogeneous sequence); only
        dict items are considered.
        ota_updates (list[dict[str, Any]]): Sequence of OTA update dicts; each may
        include serial-number keys and OTA fields.

    Returns:
        list[dict[str, Any]]: Updated list of battery pack dicts (maximum length 5)
        with OTA fields merged where applicable.
    """
    merged = _dict_list(current, limit=5)
    index_by_sn: dict[str, int] = {}
    for idx, item in enumerate(merged):
        if (sn := battery_pack_serial(item)) is not None:
            index_by_sn[sn] = idx

    ota_keys = (
        FIELD_VERSION,
        FIELD_CURRENT_VERSION,
        FIELD_IS_FIRMWARE_UPGRADE,
        FIELD_TARGET_VERSION,
        FIELD_TARGET_MODULE_VERSION,
        FIELD_UPDATE_STATUS,
        FIELD_UPDATE_CONTENT,
        FIELD_UPGRADE_TYPE,
    )
    for update_idx, raw_update in enumerate(ota_updates[:5]):
        sn = battery_pack_serial(raw_update)
        target_idx = index_by_sn.get(sn) if sn is not None else None
        if target_idx is None and sn is None and update_idx < len(merged):
            target_idx = update_idx
        if target_idx is None:
            continue
        for key in ota_keys:
            if key in raw_update and raw_update.get(key) is not None:
                merged[target_idx][key] = raw_update.get(key)
    return merged[:5]


# ---------------------------------------------------------------------------
# Misc pure helpers
# ---------------------------------------------------------------------------


def app_period_section(prefix: str, date_type: str) -> str:
    """Build the normalized ``<prefix>_<date_type>`` app-period key."""
    return f"{prefix}_{date_type}"


def shelly_cloud_api_device_id(item: dict[str, Any]) -> str | None:
    """Determine the native Shelly Cloud device identifier for a device payload.

    Returns the Shelly-native device id used by Shelly Cloud realtime/control APIs when
    the provided item represents a Shelly Cloud-related payload (e.g., identified as
    Shelly, marked as cloud, or containing host/device code). Selection preference:
    - a non-empty, non-numeric deviceId when present,
    - otherwise a subdevice serial-based id if available,
    - otherwise a generic subdevice id.

    Returns:
        str: Device id suitable for Shelly Cloud APIs, or `None` if the item does not
        indicate a Shelly Cloud payload.
    """
    scan_name = str(item.get(FIELD_SCAN_NAME) or "").lower()
    is_shelly = scan_name.startswith("shelly")
    if not (
        is_shelly
        or str(item.get(FIELD_IS_CLOUD)).lower() in {"1", "true"}
        or item.get(FIELD_HOST) is not None
        or item.get(FIELD_DEVICE_CODE) is not None
    ):
        return None

    direct_id = item.get("deviceId")
    if is_shelly:
        # System-list accessories use a numeric Jackery accessory id in
        # deviceId, while Shelly Cloud realtime/control expects the native
        # Shelly device id (`5c...`). The app-linked boundDevices payload
        # exposes that id either as deviceId or, in system-list, deviceSn.
        if direct_id not in {None, ""} and not str(direct_id).isdecimal():
            return str(direct_id)
        serial = subdevice_serial(item)
        if serial:
            return serial

    return subdevice_id(item)


def normalize_shelly_cloud_payload(
    source: Mapping[str, Any],
) -> dict[str, Any]:
    """Normalize and flatten a Shelly Cloud DeviceItem or RealData payload into.

    subdevice fields.

    Creates a shallow copy of all keys from `source` whose values are not None, merges
    any dictionary found under FIELD_POWER_BODY into the top-level result, and sets
    several fallback fields when their canonical counterparts are present:
    - copies FIELD_SWITCH into FIELD_SWITCH_STATE and FIELD_SYS_SWITCH if those keys
    are missing,
    - copies FIELD_OP -> FIELD_OUT_PW, FIELD_IP -> FIELD_IN_PW, and FIELD_ONLINE ->
    FIELD_ONLINE_STATUS when missing.
    If FIELD_SCAN_NAME is present and (lowercased) matches an entry in
    SUBDEVICE_SCAN_NAME_DEV_TYPES, rewrites FIELD_SCAN_NAME to the lowercased value and
    sets FIELD_DEV_TYPE from the mapping when missing.

    Parameters:
        source (Mapping[str, Any]): Original Shelly Cloud payload (DeviceItem or
        RealData).

    Returns:
        dict[str, Any]: A normalized, flattened dictionary suitable for subdevice
        merging.
    """
    normalized = {key: value for key, value in source.items() if value is not None}
    power_body = normalized.get(FIELD_POWER_BODY)
    if isinstance(power_body, dict):
        normalized = merge_dict_values(normalized, power_body)
    if FIELD_SWITCH in normalized:
        switch_state = normalized[FIELD_SWITCH]
        normalized.setdefault(FIELD_SWITCH_STATE, switch_state)
        normalized.setdefault(FIELD_SYS_SWITCH, switch_state)
    if FIELD_OP in normalized:
        normalized.setdefault(FIELD_OUT_PW, normalized[FIELD_OP])
    # ``ip`` is overloaded by Jackery's portable PowerBody (input power) and
    # Shelly Cloud device metadata (IPv4/IPv6 address).  Never copy an address
    # string into ``inPw`` — that produced states such as
    # ``inPw: "192.168.2.76"`` in the CT payload.
    if FIELD_IP in normalized and safe_float(normalized[FIELD_IP]) is not None:
        normalized.setdefault(FIELD_IN_PW, normalized[FIELD_IP])
    if FIELD_ONLINE in normalized:
        normalized.setdefault(FIELD_ONLINE_STATUS, normalized[FIELD_ONLINE])
    scan_name = str(normalized.get(FIELD_SCAN_NAME) or "").lower()
    if scan_name and scan_name in SUBDEVICE_SCAN_NAME_DEV_TYPES:
        normalized[FIELD_SCAN_NAME] = scan_name
        normalized.setdefault(
            FIELD_DEV_TYPE,
            SUBDEVICE_SCAN_NAME_DEV_TYPES[scan_name],
        )
    return normalized


def shelly_cloud_device_matches_entry(
    entry: dict[str, Any],
    shelly_device: Mapping[str, Any],
) -> bool:
    """Determine whether the given Shelly Cloud device belongs to the provided entry.

    Checks for any overlap between the set of subdevice identity values derived from
    `shelly_device` and the identity sets of the entry's subdevice candidates.

    Returns:
        `True` if any subdevice identity intersects, `False` otherwise.
    """
    shelly_ids = subdevice_identity_values(shelly_device)
    if not shelly_ids:
        return False
    return any(
        shelly_ids & subdevice_identity_values(candidate)
        for candidate in entry_subdevice_candidates(entry)
    )


_BLE_CT_ENERGY_DECWH_FIELDS: Final = (
    FIELD_CT_A_PHASE_ENERGY,
    FIELD_CT_B_PHASE_ENERGY,
    FIELD_CT_C_PHASE_ENERGY,
    FIELD_CT_TOTAL_PHASE_ENERGY,
    FIELD_CT_A_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_B_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_C_NEGATIVE_PHASE_ENERGY,
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
)


def normalize_jackery_ct_energy_units(ct: Mapping[str, Any]) -> dict[str, Any]:
    """Convert Jackery CT lifetime-energy counters from deci-Wh to Wh."""
    normalized = dict(ct)
    for field in _BLE_CT_ENERGY_DECWH_FIELDS:
        value = safe_float(normalized.get(field))
        if value is not None:
            normalized[field] = value * 10
    return normalized


def _store_changed_bucket(
    entry: dict[str, Any],
    bucket: str,
    current: object,
    merged: object,
) -> bool:
    """Store a merged accessory bucket only when its value changed."""
    if merged == current:
        return False
    entry[bucket] = merged
    return True


def merge_shelly_cloud_item(
    entry: dict[str, Any],
    source: Mapping[str, Any],
    *,
    rejection_callback: Callable[[str], None] | None = None,
    fill_only: bool = False,
) -> bool:
    """Merge a normalized Shelly Cloud device/realtime payload into the appropriate.

    buckets of an entry.

    Normalizes the provided payload, marks it as a cloud-sourced item when relevant
    keys are present, and attempts to merge the normalized subdevice into one of the
    entry's buckets (CT meter, smart plugs, or meter heads). If a specific device type
    is determined, the payload is merged into the corresponding bucket; otherwise an
    identity-based fallback attempts to merge into any matching bucket. The function
    mutates `entry` in place.

    Parameters:
        entry (dict[str, Any]): The entry to update; updated in place when a merge
        occurs.
        source (Mapping[str, Any]): The raw Shelly Cloud device or realtime payload to
        normalize and merge.

    Returns:
        bool: `True` if `entry` was modified by the merge, `False` otherwise.
    """
    normalized = normalize_shelly_cloud_payload(source)
    if any(
        key in source
        for key in (
            FIELD_CONTROL_ALLOWED,
            FIELD_DEVICE_CODE,
            FIELD_HOST,
            FIELD_ICON,
            FIELD_ICON_PATH,
            FIELD_INTEGRATOR_ENABLED,
            FIELD_POWER_BODY,
        )
    ):
        normalized.setdefault(FIELD_IS_CLOUD, True)
    item_ids = subdevice_identity_values(normalized)
    dev_type = subdevice_dev_type(
        normalized,
        rejection_callback=rejection_callback,
    )
    if dev_type == SUBDEVICE_DEV_TYPE_CT:
        current = entry.get(PAYLOAD_CT_METER)
        current_dict = current if isinstance(current, dict) else {}
        merged = (
            merge_missing_dict_values(current_dict, normalized)
            if fill_only
            else merge_present_dict_values(current_dict, normalized)
        )
        return _store_changed_bucket(
            entry,
            PAYLOAD_CT_METER,
            current_dict,
            merged,
        )
    bucket = (
        {
            SUBDEVICE_DEV_TYPE_SOCKET: PAYLOAD_SMART_PLUGS,
            SUBDEVICE_DEV_TYPE_METER_HEAD: PAYLOAD_METER_HEADS,
        }.get(dev_type)
        if dev_type is not None
        else None
    )
    if bucket is not None:
        current = entry.get(bucket)
        merged_items = merge_subdevice_list_by_identity(current, normalized)
        return _store_changed_bucket(entry, bucket, current, merged_items)

    if not item_ids:
        return False
    ct = entry.get(PAYLOAD_CT_METER)
    if isinstance(ct, dict) and item_ids & subdevice_identity_values(ct):
        merged = (
            merge_missing_dict_values(ct, normalized)
            if fill_only
            else merge_present_dict_values(ct, normalized)
        )
        return _store_changed_bucket(entry, PAYLOAD_CT_METER, ct, merged)
    has_serial = bool(subdevice_serial(normalized))
    for bucket in (PAYLOAD_SMART_PLUGS, PAYLOAD_METER_HEADS):
        items = entry.get(bucket)
        if not isinstance(items, list):
            continue
        if any(
            isinstance(item, dict) and item_ids & subdevice_identity_values(item)
            for item in items
        ):
            if has_serial:
                merger = (
                    merge_smart_plug_lists
                    if bucket == PAYLOAD_SMART_PLUGS
                    else merge_subdevice_lists_by_sn
                )
                entry[bucket] = merger(items, [normalized])
            else:
                entry[bucket] = merge_subdevice_list_by_identity(items, normalized)
            return True
    return False


def shelly_cloud_device_ids(entry: dict[str, Any]) -> list[str]:
    """Collects known Shelly Cloud device identifiers associated with an entry.

    Parameters:
        entry (dict[str, Any]): Entry dictionary containing stored device/subdevice
        descriptors.

    Returns:
        list[str]: Deduplicated list of Shelly Cloud device IDs discovered for the
        given entry.
    """
    ids: list[str] = []
    for candidate in entry_subdevice_candidates(entry):
        dev_id = shelly_cloud_api_device_id(candidate)
        if dev_id and dev_id not in ids:
            ids.append(dev_id)
    return ids


_LOCAL_DAILY_METRIC_BY_CHART_METRIC_KEY: Final[dict[str, str]] = {
    "pv_energy": APP_DEVICE_STAT_PV_ENERGY,
    "pv1_energy": APP_STAT_PV1_ENERGY,
    "pv2_energy": APP_STAT_PV2_ENERGY,
    "pv3_energy": APP_STAT_PV3_ENERGY,
    "pv4_energy": APP_STAT_PV4_ENERGY,
    "device_ongrid_input_energy": APP_DEVICE_STAT_ONGRID_INPUT,
    "device_ongrid_output_energy": APP_DEVICE_STAT_ONGRID_OUTPUT,
    "battery_charge_energy": APP_DEVICE_STAT_BATTERY_CHARGE,
    "battery_discharge_energy": APP_DEVICE_STAT_BATTERY_DISCHARGE,
    "grid_to_battery_energy": APP_DEVICE_STAT_ONGRID_TO_BATTERY,
    "battery_to_ac_energy": APP_DEVICE_STAT_BATTERY_TO_AC,
    "battery_to_grid_energy": APP_DEVICE_STAT_BATTERY_TO_GRID,
    "ct_input_energy": FIELD_CT_TOTAL_PHASE_ENERGY,
    "ct_output_energy": FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
    "eps_input_energy": APP_DEVICE_STAT_EPS_INPUT,
    "eps_output_energy": APP_DEVICE_STAT_EPS_OUTPUT,
}
# The cloud has no CT week/month/year values for third-party meters (Shelly
# cloud meter: every device/stat/ct period is {}); the smart-meter lifetime
# sensor's Recorder reading at the period start closes that gap.
_CT_PERIOD_LIFETIME_SENSORS: Final[dict[str, str]] = {
    FIELD_CT_TOTAL_PHASE_ENERGY: "smart_meter_lifetime_import_energy",
    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY: "smart_meter_lifetime_export_energy",
}
# A reading older than this before the period start does not cover the period.
_CT_PERIOD_BASELINE_LOOKBACK = timedelta(days=1)
# Year: any monthly reading before 1 January; none means the counter began this
# year, so the year total is the lifetime total (baseline 0).
_CT_YEAR_BASELINE_LOOKBACK = timedelta(days=3660)
_STATISTICS_HTTP_BACKFILL_WINDOW_DAYS = 120
CONF_HTTP_MAX_PARALLEL_REQUESTS = "http_max_parallel_requests"
DEFAULT_HTTP_MAX_PARALLEL_REQUESTS = 2
# The backend serializes statistics reads and returns 10426 under bursts. One
# complete six-source device/day (or closed-period family) per slow-metrics
# cycle keeps related Energy Dashboard series aligned without restoring the
# former 50/20-request storm that competed with current HTTP statistics.
_STATISTICS_HTTP_CYCLE_REQUEST_BUDGET = 12
_STATISTICS_HTTP_CYCLE_TIME_BUDGET_SEC = 20.0
# The budgets above pace the *steady-state* backfill against the 10426 burst
# limit. Applying them to the one-time startup sync as well turned it into a
# multi-week crawl: ~245 days x 6 sources in 6-request slices, 120 s apart.
# The startup sync runs once per install, so it gets its own, much wider budget
# and still yields to the same rate-limit handling on 10426.
_STATISTICS_HTTP_STARTUP_CYCLE_REQUEST_BUDGET = 400
_STATISTICS_HTTP_STARTUP_CYCLE_TIME_BUDGET_SEC = 300.0
_STATISTICS_HTTP_BACKFILL_INTERVAL_SEC = SLOW_METRICS_INTERVAL_SEC
_STATISTICS_HTTP_BACKFILL_RETRY_SEC = SLOW_METRICS_INTERVAL_SEC
_STATISTICS_HTTP_TRANSPORT_ERROR_MAX_ATTEMPTS = 3
_STATISTICS_HTTP_TRANSIENT_RETRY_SEC = SLOW_METRICS_INTERVAL_SEC
# Legacy keys are cleared when old backfill state is read; no cooldown ladder.
_STATISTICS_HTTP_EMPTY_DEFERRALS = "empty_deferrals"
_STATISTICS_HTTP_RETRY_AFTER_EPOCH = "retry_after_epoch"
_STATISTICS_HTTP_VERIFIED_TOTALS = "verified_totals"
_STATISTICS_HTTP_VERIFIED_TOTALS_RULE = "complete_5_minute_day_v1"
# Bump when the day-curve import changes; imported days of an older rule are
# reopened once (2026-09-25: gap fill into the sensors' own statistics).
# v2: day sensors fed through their documented fallback source (Netzbezug,
# Hauslast, battery flows) gained targets, so imported days are read again.
# v3: the same curves also fill the power sensors' missing hourly means.
_HTTP_DAY_CURVE_IMPORT_RULE = "sensor_day_reconcile_v3"
# Power sensors whose field is the very quantity of an App day power curve
# (PROTOCOL.md: stack = the whole battery stack). The onGrid curve is the
# device output (gridOutPw), not the grid-side "Netzbezug/Netzeinspeisung"
# (in/outGridSidePw), so grid power is deliberately not mapped.
_POWER_SENSOR_BY_CHART_METRIC: Final[dict[str, str]] = {
    "pv_energy": "pv_power_total",
    "pv1_energy": "pv1_power",
    "pv2_energy": "pv2_power",
    "pv3_energy": "pv3_power",
    "pv4_energy": "pv4_power",
    "battery_charge_energy": "stack_in_power",
    "battery_discharge_energy": "stack_out_power",
}
# Bump when unfilled days gain a source or target; reopens "empty"/"unmapped".
_HTTP_DAY_EMPTY_IMPORT_RULE = "month_chart_bucket_v1"
# HA compiles the previous hour a few seconds after the full hour.
_STATISTICS_IMPORT_THROTTLE_SEC = 300
_STATISTICS_IMPORT_STATE_TOLERANCE = 1e-4
_LOCAL_MQTT_CONFIG_RETRY_DELAYS_SEC = (15.0, 60.0, 300.0)
# Increased from 15s to 30s to handle slower device responses (owner live-verified)
_THIRD_PARTY_MQTT_READBACK_TIMEOUT_SEC = 30.0
_THIRD_PARTY_MQTT_READBACK_ATTEMPTS = 3
_THIRD_PARTY_MQTT_READBACK_ATTEMPT_TIMEOUT_SEC = 5.0
_THIRD_PARTY_MQTT_READBACK_RETRY_DELAY_SEC = 1.0
_ACCESSORY_IDENTITY_FIELDS: Final[frozenset[str]] = frozenset({
    FIELD_DEVICE_SN,
    FIELD_DEV_SN,
    FIELD_SN,
    FIELD_DEVICE_ID,
    FIELD_ID,
    FIELD_DEV_ID,
    FIELD_DEV_TYPE,
    FIELD_DEVICE_TYPE,
    FIELD_IDX,
})


@dataclass
class RejectionMetrics:
    """Runtime rejection counters exported through diagnostics."""

    http_auth_rejections: int = 0
    mqtt_broker_rejections: int = 0
    payload_validation_rejections: int = 0
    schema_rejections: int = 0
    timestamp_skew_rejections: int = 0
    auth_token_expiry_rejections: int = 0
    last_rejection: dict[str, str] | None = None

    def increment(self, counter: str, reason: str) -> None:
        """Count one rejection and remember the latest one.

        Every occurrence counts. An earlier version skipped repeats of the same
        (counter, reason) pair, which capped each counter at the number of
        distinct reasons — a run discarding thousands of payloads for one reason
        still reported ``1``. That defeats the documented purpose of the section
        (``docs/diagnostics.md``: external dashboards count rejections) and the
        de-duplication set also grew without bound, because ``reason`` carries
        arbitrary broker messages.
        """
        setattr(self, counter, getattr(self, counter) + 1)
        self.last_rejection = {
            "counter": counter,
            "reason": reason,
            "at": dt_util.utcnow().isoformat(),
        }

    def as_dict(self) -> dict[str, Any]:
        """Return diagnostics payload for rejection counters."""
        return {
            "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
            "counters": {
                "http_auth_rejections": self.http_auth_rejections,
                "mqtt_broker_rejections": self.mqtt_broker_rejections,
                "payload_validation_rejections": self.payload_validation_rejections,
                "schema_rejections": self.schema_rejections,
                "timestamp_skew_rejections": self.timestamp_skew_rejections,
                "auth_token_expiry_rejections": self.auth_token_expiry_rejections,
            },
            "last_rejection": self.last_rejection,
        }


def _serialize_mqtt_messages_by_device(
    handler: Callable[..., Awaitable[str | None]],
) -> Callable[..., Awaitable[str | None]]:
    """Serialize one device's callbacks without blocking other devices."""

    @wraps(handler)
    async def _wrapped(
        self: JackerySolarVaultCoordinator,
        topic: str,
        payload: dict[str, Any],
        **kwargs: object,
    ) -> str | None:
        device_id = self._resolve_device_id_from_mqtt(payload)
        lock_key = device_id or "__unresolved__"
        locks = getattr(self, "_mqtt_message_locks", None)
        if locks is None:
            locks = self._mqtt_message_locks = {}
        lock = locks.setdefault(lock_key, asyncio.Lock())
        async with lock:
            return await handler(self, topic, payload, **kwargs)

    return _wrapped


@dataclass(slots=True)
class _CloudCommandAttempt:
    """Bind one Cloud command result to its actual MQTT session and attempt."""

    command_key: tuple[str, int, int]
    attempt_id: int
    session_generation: int


@dataclass(frozen=True, slots=True)
class _MqttRouteContext:
    """Normalized metadata for one serialized MQTT frame."""

    device_id: str
    topic: str
    payload: dict[str, Any]
    body: dict[str, Any]
    current: dict[str, Any]
    source: TransportSource
    observed_at: datetime | None
    message_type: str | None
    local_report_type: int | None
    action_id: int | None
    cmd: int | None
    classified_body: dict[str, Any]
    is_subdevice: bool
    is_alarm: bool
    combine_data: bool


@dataclass(slots=True)
class _SubdeviceMergeContext:
    """Mutable ownership state for one accessory merge transaction."""

    updated: dict[str, Any]
    device_id: str | None
    source_transport: TransportSource
    observed_at: datetime | None
    touched: bool = False


@dataclass(frozen=True, slots=True)
class _LocalMqttBridgeConfig:
    """Resolved local MQTT bridge target and credentials."""

    host: str
    port: int
    username: str
    password: str


@dataclass(frozen=True, slots=True)
class _DeviceExtrasContext:
    """Inputs shared by one device-extras refresh transaction."""

    device_id: str
    device_sn: str | None
    system_id: str | None
    ct_device_id: str | None
    today: date
    stale_ok: bool


type _DeviceExtrasDescriptor = tuple[
    str,
    str | None,
    str | None,
    str | None,
]


@dataclass(slots=True)
class _GuardedUpdateCycle:
    """Mutable state shared by one HTTP-primary update transaction."""

    today: date
    local_daily_allow_new_anchor: bool
    started: float
    shelly_cloud_devices: list[dict[str, Any]]
    shelly_cache_is_new: bool
    shelly_cache_stale: bool
    shelly_cache_generation: float
    current_activation_issue_ids: set[str]
    system_cache: dict[str, dict[str, Any]] = dataclass_field(default_factory=dict)
    systems_needing_refresh: set[str] = dataclass_field(default_factory=set)
    historical_month_refreshers: list[Callable[[], Awaitable[_CachePayload]]] = (
        dataclass_field(default_factory=list)
    )
    devices_needing_refresh: dict[
        str,
        _DeviceExtrasDescriptor,
    ] = dataclass_field(default_factory=dict)
    devices_needing_enrichment_refresh: set[str] = dataclass_field(default_factory=set)
    result: dict[str, dict[str, Any]] = dataclass_field(default_factory=dict)
    invalid_device_ids: list[str] = dataclass_field(default_factory=list)
    property_fetch_completed: bool = False
    first_property_failure: tuple[str, JackeryError] | None = None


@dataclass(frozen=True, slots=True)
class _GuardedDeviceSources:
    """Validated HTTP and cached sources for one device merge."""

    old_entry: dict[str, Any]
    payload: dict[str, Any]
    device_sn: str | None
    system_id: str | None
    extras: dict[str, Any]
    pack_cache_timestamp: float
    pack_response_is_new: bool


@dataclass(slots=True)
class _HttpDayBackfillCandidate:
    """One independently retryable historical source/day bucket."""

    priority: int
    attempted: int
    last_attempt: str
    target_day: date
    attempts: int
    device_id: str
    section_prefix: str
    payload: dict[str, Any]
    day_state: dict[str, Any]
    days_state: dict[str, Any]


@dataclass(slots=True)
class _HttpDayBackfillProgress:
    """Mutable accounting for one bounded day-backfill pass."""

    target_days: list[date]
    force: bool
    window_days: int
    include_current_year: bool
    now_monotonic: float
    verification_only: bool = False
    gap_filled_rows: int = 0
    source_days: int = 0
    terminal_transitions: int = 0
    requests: int = 0
    pending_sources: int = 0
    actionable_sources: int = 0
    state_changed: bool = False
    rate_limited: bool = False
    stopped: bool = False
    empty_sources: int = 0
    unmapped_sources: int = 0
    successful_devices: set[str] = dataclass_field(default_factory=set)
    verified_day_updates: dict[str, dict[str, Any]] = dataclass_field(
        default_factory=dict
    )
    # One month chart per (device, source, month) serves every curveless day.
    month_sources: dict[tuple[str, str, str], dict[str, Any]] = dataclass_field(
        default_factory=dict
    )


class _HttpDayBackfillOptions(TypedDict, total=False):
    force: bool
    window_days: int
    include_current_year: bool
    request_budget: int | None
    verification_only: bool


@dataclass(slots=True)
class _HttpPeriodBackfillCandidate:
    """One independently retryable closed source/period bucket."""

    priority: int
    attempted: int
    last_attempt: str
    period_start: date
    device_id: str
    section_prefix: str
    date_type: str
    payload: dict[str, Any]
    bucket_state: dict[str, Any]
    type_state: dict[str, Any]


@dataclass(slots=True)
class _HttpPeriodBackfillProgress:
    """Mutable accounting for one bounded period-backfill pass."""

    requests: int = 0
    imported_sources: int = 0
    terminal_transitions: int = 0
    pending_sources: int = 0
    actionable_sources: int = 0
    open_sources: int = 0
    state_changed: bool = False
    rate_limited: bool = False
    stopped: bool = False
    empty_sources: int = 0
    unmapped_sources: int = 0


class _BleSendRequired(TypedDict):
    """Required BLE command arguments kept explicit at typed call sites."""

    cmd: int
    body: dict[str, Any] | bytes


class _BleSendOptions(_BleSendRequired, total=False):
    flags: int
    wait_for_ack: bool
    ack_timeout_sec: float
    mtu_override: int | None
    connect_timeout_sec: float


class _PublishCommandRequired(TypedDict):
    message_type: str
    action_id: int
    cmd: int
    body_fields: dict[str, Any]


class _PublishCommandOptions(_PublishCommandRequired, total=False):
    ensure_mqtt: bool
    cloud_attempt: _CloudCommandAttempt | None


class _PublishAllTransportOptions(_PublishCommandRequired, total=False):
    ble_extra_body_fields: dict[str, Any] | None
    ensure_mqtt: bool
    allow_ble: bool


class _ThirdPartyMqttRequired(TypedDict):
    enable: bool
    ip: str
    port: int


class _ThirdPartyMqttOptions(_ThirdPartyMqttRequired, total=False):
    username: str
    password: str
    token: str


class _AccessoryUpdateRequired(TypedDict):
    source: TransportSource


class _AccessoryUpdateOptions(_AccessoryUpdateRequired, total=False):
    current: Mapping[str, Any] | None
    observed_at: datetime | None


class _MergePropertiesOptions(TypedDict, total=False):
    source: TransportSource
    observed_at: datetime | None
    canonical_live_keys: frozenset[str]


class _DayChartPointsRequired(TypedDict):
    device_id: str
    payload: dict[str, Any]
    section_prefix: str
    stat_key: str
    metric_key: str
    bucket_minutes: int
    now: datetime


class _DayChartPointsOptions(_DayChartPointsRequired, total=False):
    use_local_day_guard: bool
    require_complete_day: bool

    # Write into this ``sensor.*`` statistic (source ``recorder``) instead of
    # the external ``jackery_solarvault:`` series.


class _HistoricalAppChartFetchRequired(TypedDict):
    device_id: str
    system_id: str | None
    section_prefix: str
    date_type: str
    period_start: date


class _HistoricalAppChartFetchOptions(
    _HistoricalAppChartFetchRequired,
    total=False,
):
    ct_device_id: str | None


class _VerifiedDayWindow(TypedDict):
    device_id: str
    target_day: date
    section_prefix: str
    week_start: date
    today: date


class _DocumentedHttpReadOptions(TypedDict, total=False):
    device_property: bool
    system_shadow: bool
    battery_packs: bool
    subdevice_dev_type: int | None


class _TtlFetchOptions(TypedDict, total=False):
    backoff_key: str | None
    stale_ok: bool


type _DocumentedHttpRequest = tuple[
    str,
    int | None,
    str | None,
    Awaitable[Any],
]


class JackerySolarVaultCoordinator(  # ruff: ignore[too-many-public-methods]  # HA coordinator owns the integration's public runtime surface.
    DataUpdateCoordinator[dict[str, dict[str, Any]]]
):
    """Polls all known Jackery devices."""

    _smart_plug_entity_aliases: dict[str, dict[str, _SmartPlugEntityAliases]]

    @staticmethod
    def _merge_dict_values(
        base: dict[str, Any],
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Recursively merge nested dictionaries while preserving old keys."""
        merged: dict[str, Any] = dict(base)
        for key, value in updates.items():
            cur = merged.get(key)
            if isinstance(cur, dict) and isinstance(value, dict):
                merged[key] = JackerySolarVaultCoordinator._merge_dict_values(
                    cur, value
                )
            else:
                merged[key] = value
        return merged

    _PRICE_OVERRIDE_TTL_SEC = 600
    _PROPERTY_OVERRIDE_TTL_SEC = 120

    _CT_METER_KEYS = CT_METER_KEYS
    _SUBDEVICE_HINT_KEYS = SUBDEVICE_HINT_KEYS
    _SUBDEVICE_ONLY_PROPERTY_KEYS = SUBDEVICE_ONLY_PROPERTY_KEYS
    _SUBDEVICE_MAIN_MIRROR_KEYS = SUBDEVICE_MAIN_MIRROR_KEYS
    _SUBDEVICE_DEV_TYPE_STRINGS = NON_BATTERY_SUBDEVICE_TYPES | {
        str(SUBDEVICE_DEV_TYPE_BATTERY_PACK),
    }
    _SYSTEM_INFO_KEYS = SYSTEM_INFO_KEYS
    _BATTERY_PACK_HINT_KEYS = BATTERY_PACK_HINT_KEYS
    _MAIN_PROPERTY_ALIAS_PAIRS = MAIN_PROPERTY_ALIAS_PAIRS
    _BATTERY_PACK_LIVE_KEYS = frozenset({FIELD_BAT_SOC, FIELD_CELL_TEMP})
    #: pv family tracked by the per-key stale marker (F7 2026-07-03):
    #: scalar PV power plus the nested pv1..pv4 MPPT objects.
    _PV_PROPERTY_KEYS = frozenset({
        FIELD_PV_PW,
        FIELD_PV1,
        FIELD_PV2,
        FIELD_PV3,
        FIELD_PV4,
    })
    _DEVICE_STATISTIC_LIVE_KEYS = frozenset({
        APP_DEVICE_STAT_PV_ENERGY,
        APP_DEVICE_STAT_BATTERY_CHARGE,
        APP_DEVICE_STAT_BATTERY_DISCHARGE,
        APP_DEVICE_STAT_ONGRID_INPUT,
        APP_DEVICE_STAT_ONGRID_OUTPUT,
        APP_DEVICE_STAT_BATTERY_TO_GRID,
        APP_DEVICE_STAT_PV_TO_BATTERY,
        APP_DEVICE_STAT_PV_TO_ONGRID,
        APP_DEVICE_STAT_ONGRID_TO_BATTERY,
        APP_DEVICE_STAT_EPS_INPUT,
        APP_DEVICE_STAT_EPS_OUTPUT,
    })
    _MAIN_LIVE_PROPERTY_KEYS = frozenset({
        *LOCAL_DAILY_LIFETIME_METRICS,
        # Sanitization synchronizes both sides of these App/property aliases.
        # Every alias must stay in the same live-ingest tier; otherwise fields
        # such as ``batterySoc`` bypass timestamp/freshness protection as if
        # they were static configuration.
        *{key for alias_pair in LIVE_PROPERTY_ALIAS_PAIRS for key in alias_pair},
        FIELD_SOC,
        FIELD_BAT_SOC,
        FIELD_CELL_TEMP,
        FIELD_CHARGE_PLAN_PW,
        FIELD_ENERGY_PLAN_PW,
        FIELD_PV_PW,
        FIELD_PV1,
        FIELD_PV2,
        FIELD_PV3,
        FIELD_PV4,
        FIELD_BAT_IN_PW,
        FIELD_BAT_OUT_PW,
        FIELD_STACK_IN_PW,
        FIELD_STACK_OUT_PW,
        FIELD_GRID_IN_PW,
        FIELD_GRID_OUT_PW,
        FIELD_IN_GRID_SIDE_PW,
        FIELD_OUT_GRID_SIDE_PW,
        FIELD_IN_ONGRID_PW,
        FIELD_OUT_ONGRID_PW,
        FIELD_OTHER_LOAD_PW,
        FIELD_SW_EPS_IN_PW,
        FIELD_SW_EPS_OUT_PW,
        FIELD_SW_EPS,
        FIELD_SW_EPS_STATE,
        FIELD_WORK_MODEL,
    })
    # The App renders these instantaneous power channels from CombineData.
    # CombineData/SystemBody names complete-stack power batInPw/batOutPw.
    # normalize_live_property_payload rewrites those packet-local names to the
    # stack fields before they reach this set. DeviceProperty/HTTP batInPw and
    # batOutPw therefore remain the independent main-battery measurements.
    _COMBINE_CANONICAL_PROPERTY_KEYS = frozenset({
        FIELD_STACK_IN_PW,
        FIELD_STACK_OUT_PW,
        FIELD_PV_PW,
        FIELD_GRID_IN_PW,
        FIELD_GRID_OUT_PW,
        FIELD_IN_ONGRID_PW,
        FIELD_OUT_ONGRID_PW,
        FIELD_IN_GRID_SIDE_PW,
        FIELD_OUT_GRID_SIDE_PW,
        FIELD_OTHER_LOAD_PW,
    })
    # devType -> coordinator live bucket holding that accessory's telemetry.
    # AGENTS.md HTTP-primary: the shadow fallback fills these buckets when the
    # supplemental Layer-5 push is absent, stale, or missing HTTP-only fields.
    _SHADOW_DEV_TYPE_BUCKETS: ClassVar[dict[int, str]] = {
        SUBDEVICE_DEV_TYPE_BATTERY_PACK: PAYLOAD_BATTERY_PACKS,
        SUBDEVICE_DEV_TYPE_COMBO: PAYLOAD_SUBDEVICES,
        SUBDEVICE_DEV_TYPE_CT: PAYLOAD_CT_METER,
        SUBDEVICE_DEV_TYPE_METER_HEAD: PAYLOAD_METER_HEADS,
        SUBDEVICE_DEV_TYPE_SOCKET: PAYLOAD_SMART_PLUGS,
    }
    _DEVICE_YEAR_BACKFILL_STAT_KEYS: ClassVar[dict[str, tuple[str, ...]]] = {
        APP_SECTION_PV_STAT: (
            APP_STAT_TOTAL_SOLAR_ENERGY,
            APP_STAT_PV1_ENERGY,
            APP_STAT_PV2_ENERGY,
            APP_STAT_PV3_ENERGY,
            APP_STAT_PV4_ENERGY,
        ),
        APP_SECTION_BATTERY_STAT: (
            APP_STAT_TOTAL_CHARGE,
            APP_STAT_TOTAL_DISCHARGE,
        ),
        APP_SECTION_HOME_STAT: (
            APP_STAT_TOTAL_IN_GRID_ENERGY,
            APP_STAT_TOTAL_OUT_GRID_ENERGY,
        ),
        APP_SECTION_CT_STAT: (
            APP_STAT_TOTAL_CT_INPUT_ENERGY,
            APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        ),
        APP_SECTION_EPS_STAT: (
            APP_STAT_TOTAL_IN_EPS_ENERGY,
            APP_STAT_TOTAL_OUT_EPS_ENERGY,
        ),
    }
    _SYSTEM_YEAR_BACKFILL_STAT_KEYS: ClassVar[dict[str, tuple[str, ...]]] = {
        APP_SECTION_HOME_TRENDS: (APP_STAT_TOTAL_HOME_ENERGY,),
    }

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: JackeryApi,
        update_interval: timedelta,
    ) -> None:
        """Initialise the entity from the coordinator and description."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} ({entry.title})",
            update_interval=update_interval,
        )
        interval_sec = self._init_api_http_state(entry, api, update_interval)

        self._init_cloud_query_state(interval_sec)
        self._init_runtime_task_and_ingest_state()
        self._init_statistics_storage_state(hass, entry)
        self._init_local_transport_state(api)
        self._init_polling_diagnostics_state(hass)

    def _init_api_http_state(
        self,
        entry: ConfigEntry,
        api: JackeryApi,
        update_interval: timedelta,
    ) -> int:
        """Initialize API ownership, HTTP concurrency, and discovery state."""
        self.api = api
        self.api.dev_mode_entry = entry
        self.api.payload_debug_callback = self._schedule_payload_debug_event
        self.api.auth_rejection_callback = self.record_http_auth_rejection
        self.rejection_metrics = RejectionMetrics()
        self.entry = entry
        self._configured_update_interval = update_interval
        http_parallelism = max(
            1,
            safe_int(
                entry.options.get(
                    CONF_HTTP_MAX_PARALLEL_REQUESTS,
                    DEFAULT_HTTP_MAX_PARALLEL_REQUESTS,
                )
            )
            or DEFAULT_HTTP_MAX_PARALLEL_REQUESTS,
        )
        # One gate covers every Layer-3 call so per-feature concurrency cannot
        # combine into a cloud burst large enough to trigger code 10426.
        self._http_request_semaphore = asyncio.Semaphore(http_parallelism)
        interval_sec = max(15, safe_int(update_interval.total_seconds()) or 15)
        self._slow_metrics_interval_sec = max(SLOW_METRICS_INTERVAL_SEC, interval_sec)
        self._price_config_interval_sec = max(PRICE_CONFIG_INTERVAL_SEC, interval_sec)
        self._last_discovery_refresh_monotonic: float = float("-inf")
        self._pending_discovery_parent_removals: set[tuple[str, str]] = set()
        self._device_index: dict[str, dict[str, Any]] = {}
        return interval_sec

    def _init_cloud_query_state(self, interval_sec: int) -> None:
        """Initialize slow HTTP caches and independent Cloud MQTT state."""
        self._slow_cache: dict[str, dict[str, tuple[float, Any]]] = {}
        self._cached_date: date | None = None
        self._mqtt: JackeryMqttPushClient | None = None
        self._mqtt_mgr = MqttConnectionManager()
        self._mqtt_session_generation = 0
        self._mqtt_session_actions_seen: set[tuple[str, int]] = set()
        self._mqtt_birth_snapshot_pending = False
        self._mqtt_birth_query_lock = asyncio.Lock()
        self._mqtt_birth_query_sequence = 0
        self._mqtt_birth_query_in_flight = False
        self._cloud_mqtt_command_failures: dict[tuple[str, int, int], str] = {}
        self._cloud_mqtt_command_attempts: dict[tuple[str, int, int], int] = {}
        self._cloud_mqtt_command_attempt_sequence = 0
        self._last_weather_plan_query: dict[str, float] = {}
        self._weather_plan_query_interval_sec = 180
        self._last_system_info_query: dict[str, float] = {}
        self._system_info_query_interval_sec = interval_sec
        self._last_subdevice_query: dict[str, float] = {}
        self._last_shadow_query: dict[str, float] = {}
        self._shadow_query_interval_sec = self._slow_metrics_interval_sec
        self._battery_pack_http_cache_seen: dict[str, float] = {}
        self._shelly_device_cache_seen = float("-inf")
        self._subdevice_query_interval_sec = interval_sec
        self._price_overrides: dict[str, tuple[float, dict[str, Any]]] = {}
        self._property_overrides: dict[str, tuple[float, dict[str, Any]]] = {}

    def _init_runtime_task_and_ingest_state(self) -> None:
        """Initialize recorder tasks and ordered push-ingest ownership."""
        self._statistics_backfill_task: asyncio.Task[None] | None = None
        self._statistics_recorder_lock = asyncio.Lock()
        self._statistics_backfill_store_lock = asyncio.Lock()
        self._statistics_import_ready = False
        self._battery_pack_ota_tasks: dict[str, asyncio.Task[None]] = {}
        self._ble_listener: Any = None
        self._ble_start_lock = asyncio.Lock()
        self._ble_delivery_results: dict[str, BleProcessDisposition] = {}
        self._ble_delivery_result_order: deque[str] = deque()
        self._ble_shutdown_drain_active = False
        self._last_http_refresh_completed_monotonic = float("-inf")
        self._last_http_device_refresh_monotonic: dict[str, float] = {}
        self._last_http_cycle_started_monotonic = float("-inf")
        self._last_http_cycle_completed_monotonic = float("-inf")
        self._last_poll_watchdog_request_monotonic = float("-inf")
        self._last_property_push_monotonic = float("-inf")
        self._live_ct_received_monotonic: dict[str, float] = {}
        self._property_source_state: dict[
            str,
            dict[ProvenanceKey, FieldProvenance],
        ] = {}
        self._canonical_live_property_state: dict[
            str,
            dict[str, tuple[float, Any]],
        ] = {}
        self._accessory_source_state: dict[
            tuple[str, str, str],
            dict[ProvenanceKey, FieldProvenance],
        ] = {}
        self._mqtt_message_locks: dict[str, asyncio.Lock] = {}
        self._payload_debug_pending_events: deque[
            dict[str, Any] | Callable[[], dict[str, Any]]
        ] = deque()
        self._battery_pack_identity_overrides: dict[tuple[str, int], str | None] = {}
        self._stat_import_last_sig: dict[str, str] = {}
        self._activation_issue_active: set[str] = set()

    def _init_statistics_storage_state(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
    ) -> None:
        """Initialize persistent statistics repair state."""
        self._last_stat_import_monotonic = float("-inf")
        self._statistics_backfill_store: Store[dict[str, Any]] = Store(
            hass,
            _STATISTICS_BACKFILL_STORE_VERSION,
            f"{DOMAIN}_{entry.entry_id}_{_STATISTICS_BACKFILL_STORE_KEY}",
        )
        self._statistics_backfill_state: dict[str, Any] = {
            _STATISTICS_BACKFILL_STORE_DEVICES: {},
        }
        self._statistics_backfill_state_loaded = False
        self._endpoint_backoff: dict[str, dict[str, Any]] = {}

    def _init_local_transport_state(self, api: JackeryApi) -> None:
        """Initialize reload-safe local transport and session state."""
        self._discovery_source = "none"
        self._persisted_mqtt_session = api.mqtt_session_snapshot()
        self._mqtt_session_cache_loaded = False
        self._local_daily_snapshots: dict[str, dict[str, Any]] = {}
        # (lifetime entity_id, period) -> (period start, Recorder reading at it)
        self._ct_period_baselines: dict[tuple[str, str], tuple[str, float | None]] = {}
        self._ct_period_baseline_loading: set[tuple[str, str]] = set()
        self._persisted_local_daily_signature: str | None = None
        self._local_daily_cache_loaded = False
        self._mqtt_poll_task: asyncio.Task[None] | None = None
        self._shadow_fallback_task: asyncio.Task[None] | None = None
        self._background_tasks: dict[str, asyncio.Task[Any]] = {}
        self._active_http_update_tasks: set[asyncio.Task[Any]] = set()
        self._shutdown_started = False
        self._base_shutdown_task: asyncio.Task[None] | None = None
        self._layer5_stop_lock = asyncio.Lock()
        self._layer5_stop_tasks: dict[str, tuple[object, asyncio.Task[None]]] = {}
        self._ble_connect_backoff: dict[str, BleConnectBackoff] = {}
        self._local_mqtt_any_traffic_observed_ids: set[str] = set()
        self._local_mqtt_head_traffic_observed_ids: set[str] = set()
        self._local_mqtt_lifetime_traffic_observed_ids: set[str] = set()
        self._local_mqtt_device_traffic_observed = False
        self._local_mqtt_device_traffic_observed_ids: set[str] = set()
        self._local_mqtt_last_message_monotonic = float("-inf")
        self._local_mqtt_last_device_message_monotonic: dict[str, float] = {}
        self._local_mqtt_config_retry_pending = False
        self._generated_third_party_mqtt_token: str | None = None
        self._local_mqtt_device_tokens: dict[str, str] = {}
        self._local_mqtt_config_applied_signature: (
            tuple[
                str,
                int,
                str,
                str,
                tuple[tuple[str, str], ...],
                tuple[str, ...],
            ]
            | None
        ) = None
        self._local_mqtt_config_observer: Callable[[dict[str, Any]], None] | None = None
        self._device_registry_observer: (
            Callable[[Mapping[str, dict[str, Any]]], None] | None
        ) = None
        self._third_party_mqtt_config_waiters: dict[
            str,
            list[asyncio.Future[dict[str, Any]]],
        ] = {}
        self._local_mqtt_config_diagnostics: dict[str, Any] = {
            "scheduled": 0,
            "attempts": 0,
            "target_count": 0,
            "last_status": "not_started",
            "last_attempt_at": None,
            "last_success_at": None,
            "last_errors": {},
        }
        self._local_mqtt_client: JackeryLocalMqttClient | None = None
        self._statistics_startup_sync_pending = True
        self._statistics_startup_fetched: set[tuple[str, str, str]] = set()

    def _init_polling_diagnostics_state(self, hass: HomeAssistant) -> None:
        """Initialize poll diagnostics and register the watchdog last."""
        self._polling_diagnostics: dict[str, Any] = {
            "cache_hits": 0,
            "cache_stale_returns": 0,
            "fetches": 0,
            "empty_fetches": 0,
            "failures": 0,
            "property_fetch_completed": False,
            "last_schedule_decision": "not_started",
            "overrun_active": False,
            "overrun_incident_count": 0,
            "last_cycle_elapsed_sec": 0.0,
            "current_overrun_sec": 0.0,
            "last_overrun_sec": 0.0,
            "max_overrun_sec": 0.0,
            "incident_max_overrun_sec": 0.0,
            "overrun_started_at": None,
            "last_overrun_at": None,
            "last_recovered_at": None,
            "last_recovery_duration_sec": None,
            "timeout_active": False,
            "timeout_incident_count": 0,
            "timeout_started_at": None,
            "last_timeout_at": None,
            "last_timeout_elapsed_sec": 0.0,
            "incident_max_timeout_elapsed_sec": 0.0,
            "last_timeout_recovered_at": None,
            "last_timeout_recovery_duration_sec": None,
        }
        self._polling_overrun_started_monotonic: float | None = None
        self._polling_timeout_started_monotonic: float | None = None
        self._statistics_import_diagnostics: dict[str, Any] = {
            "statistics_import_last_decision": "not_started",
            "last_status": "not_started",
        }
        self._last_statistics_http_backfill_monotonic = float("-inf")
        self._system_info_cache: dict[str, dict[str, Any]] = {}
        self._slow_metrics_bg_task: asyncio.Task[None] | None = None
        self._slow_http_request_semaphore = self._http_request_semaphore
        self._system_info_cache_monotonic: dict[str, float] = {}
        self._statistics_http_unsub: Callable[[], None] | None = None
        self._mqtt_poll_unsub: Callable[[], None] | None = async_track_time_interval(
            hass, self._async_poll_cloud_mqtt, self._configured_update_interval
        )
        self._poll_watchdog_unsub: Callable[[], None] | None = (
            async_track_time_interval(
                hass,
                self._async_poll_watchdog,
                timedelta(seconds=POLL_WATCHDOG_CHECK_INTERVAL_SEC),
            )
        )

    async def _async_poll_watchdog(self, _now: datetime) -> None:
        """Force a coordinator refresh when the poll cadence stalls silently."""
        if self._shutdown_started:
            return
        if self._active_http_update_tasks:
            # The per-cycle timeout owns in-flight stalls. Asking HA's debouncer
            # for another refresh here can queue a redundant post-cycle poll.
            return
        last_completed = self._last_http_cycle_completed_monotonic
        if last_completed == float("-inf"):
            # Startup: the first refresh has not completed yet; entry
            # setup / first-refresh error handling owns that phase.
            return
        age = time.monotonic() - last_completed
        threshold = max(
            POLL_WATCHDOG_STALL_FACTOR
            * self._configured_update_interval.total_seconds(),
            POLL_WATCHDOG_MIN_STALL_SEC,
        )
        if age <= threshold:
            return
        now_monotonic = time.monotonic()
        if now_monotonic - self._last_poll_watchdog_request_monotonic < threshold:
            return
        self._last_poll_watchdog_request_monotonic = now_monotonic
        _LOGGER.warning(
            "Jackery poll watchdog: no completed HTTP cycle for %.0fs "
            "(threshold %.0fs) — the scheduled cadence stalled; forcing a "
            "coordinator refresh now",
            age,
            threshold,
        )
        await self.async_request_refresh()

    def _schedule_payload_debug_event(
        self,
        event_or_factory: dict[str, Any] | Callable[[], dict[str, Any]],
    ) -> None:
        """Coalesce payload-file writes outside the primary HTTP request path."""
        if getattr(self, "_shutdown_started", False):
            return
        pending_events = getattr(self, "_payload_debug_pending_events", None)
        if pending_events is None:
            return
        if not _payload_debug_capture_enabled(getattr(self, "entry", None)):
            return
        pending_events.append(event_or_factory)
        self._schedule_background_once(
            "payload_debug_write",
            self._async_drain_payload_debug_events,
            name=f"{DOMAIN}_payload_debug_write",
        )

    async def _async_drain_payload_debug_events(self) -> None:
        """Write each pending payload event in one executor batch."""
        while self._payload_debug_pending_events:
            pending_events = list(self._payload_debug_pending_events)
            self._payload_debug_pending_events.clear()
            await self._async_payload_debug_events(pending_events)

    async def _async_flush_payload_debug_events(self) -> asyncio.Task[Any] | None:
        """Finish queued diagnostic writes before the coordinator cancels work."""
        task = self._background_tasks.get("payload_debug_write")
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(
                    asyncio.shield(task),
                    timeout=_BACKGROUND_TASK_STOP_TIMEOUT_SEC,
                )
            except TimeoutError:
                _LOGGER.warning(
                    "Jackery payload debug flush did not finish within %.1fs; "
                    "allowing the retained writer task to complete",
                    _BACKGROUND_TASK_STOP_TIMEOUT_SEC,
                )
                return task
            except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]
                _LOGGER.warning("Jackery payload debug flush failed: %s", err)

        if self._payload_debug_pending_events:
            try:
                await asyncio.wait_for(
                    self._async_drain_payload_debug_events(),
                    timeout=_BACKGROUND_TASK_STOP_TIMEOUT_SEC,
                )
            except TimeoutError:
                _LOGGER.warning(
                    "Jackery pending payload debug flush exceeded %.1fs",
                    _BACKGROUND_TASK_STOP_TIMEOUT_SEC,
                )
            except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]
                _LOGGER.warning("Jackery pending payload debug flush failed: %s", err)
        return task if task is not None and not task.done() else None

    async def _async_payload_debug_event(
        self,
        event_or_factory: dict[str, Any] | Callable[[], dict[str, Any]],
    ) -> None:
        """Append one raw/parsed diagnostic event when capture is enabled."""
        await self._async_payload_debug_events([event_or_factory])

    async def _async_payload_debug_events(
        self,
        event_or_factories: list[dict[str, Any] | Callable[[], dict[str, Any]]],
    ) -> None:
        """Prepare and append every supplied diagnostic event in one disk job."""
        if not _payload_debug_capture_enabled(getattr(self, "entry", None)):
            return
        events: list[dict[str, Any]] = []
        for event_or_factory in event_or_factories:
            if isinstance(event_or_factory, dict):
                event = dict(event_or_factory)
            else:
                event = event_or_factory()
            for empty_key in (
                "body_chart_series_debug",
                "data_chart_series_debug",
                "chart_series_debug",
            ):
                if empty_key in event and not event[empty_key]:
                    event.pop(empty_key)
            event.setdefault("timestamp", dt_util.now().isoformat())
            event.setdefault("entry_id", self.entry.entry_id)
            events.append(event)
        if not events:
            return
        path = self.hass.config.path(PAYLOAD_DEBUG_LOG_FILENAME)
        await self.hass.async_add_executor_job(
            append_payload_debug_lines,
            path,
            events,
            jackery_dev_mode_enabled(self.entry),
        )

    def _reset_discovery_removal_confirmations(
        self,
        source: str | None = None,
    ) -> None:
        """Clear stale consecutive-missing confirmations after an incomplete cycle."""
        if source is None:
            self._pending_discovery_parent_removals.clear()
            return
        self._pending_discovery_parent_removals = {
            confirmation
            for confirmation in self._pending_discovery_parent_removals
            if confirmation[0] != source
        }

    @staticmethod
    def _discovery_source_for_record(record: dict[str, Any]) -> str:
        """Return the authoritative source that owns one cached parent record."""
        device_meta = record.get(PAYLOAD_DEVICE_META)
        if isinstance(device_meta, dict):
            source = device_meta.get(PAYLOAD_DISCOVERY_SOURCE)
            if source in {
                DISCOVERY_SOURCE_SYSTEM_LIST,
                DISCOVERY_SOURCE_LEGACY_BIND_LIST,
            }:
                return str(source)
        if record.get(FIELD_SYSTEM_ID):
            return DISCOVERY_SOURCE_SYSTEM_LIST
        return DISCOVERY_SOURCE_LEGACY_BIND_LIST

    def _reconcile_discovery_parent_removals(
        self,
        new_index: dict[str, dict[str, Any]],
        *,
        system_source_valid: bool,
        legacy_source_valid: bool,
    ) -> tuple[dict[str, dict[str, Any]], set[str], set[str]]:
        """Require two consecutive complete-source omissions before parent removal."""
        reconciled = dict(new_index)
        next_confirmations: set[tuple[str, str]] = set()
        first_omissions: set[str] = set()
        confirmed_removals: set[str] = set()

        for device_id, previous in self._device_index.items():
            if device_id in new_index:
                continue
            source = self._discovery_source_for_record(previous)
            if source == DISCOVERY_SOURCE_SYSTEM_LIST and not system_source_valid:
                reconciled[device_id] = copy.deepcopy(previous)
                continue
            if source == DISCOVERY_SOURCE_LEGACY_BIND_LIST and not legacy_source_valid:
                reconciled[device_id] = copy.deepcopy(previous)
                continue
            confirmation = (source, device_id)
            if confirmation in self._pending_discovery_parent_removals:
                confirmed_removals.add(device_id)
                continue
            reconciled[device_id] = copy.deepcopy(previous)
            next_confirmations.add(confirmation)
            first_omissions.add(device_id)

        self._pending_discovery_parent_removals = next_confirmations
        return reconciled, first_omissions, confirmed_removals

    @staticmethod
    async def _async_cancel_discovery_task(
        task: asyncio.Task[list[dict[str, Any]]],
    ) -> None:
        """Cancel and drain the supplementary discovery request."""
        if not task.done():
            task.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await task

    def _system_discovery_entries_are_valid(
        self,
        systems: list[dict[str, Any]],
    ) -> bool:
        """Return whether every property parent has a stable identity."""
        for system in systems:
            devices = system[FIELD_DEVICES]
            property_devices = [
                device
                for device in devices
                if self._is_property_device_candidate(device)
            ]
            if devices and (
                not property_devices
                or any(
                    not valid_system_parent_identity(device)
                    for device in property_devices
                )
            ):
                return False
        return True

    async def _async_get_system_discovery(
        self,
        legacy_task: asyncio.Task[list[dict[str, Any]]],
    ) -> tuple[list[dict[str, Any]], bool] | None:
        """Fetch and validate primary system discovery."""
        try:
            systems = await self.api.async_get_system_list()
        except asyncio.CancelledError:
            await self._async_cancel_discovery_task(legacy_task)
            raise
        except JackeryAuthError as err:
            await self._async_cancel_discovery_task(legacy_task)
            self._reset_discovery_removal_confirmations()
            msg = (
                "Jackery credentials were rejected during system discovery. "
                "Re-authentication is required."
            )
            raise ConfigEntryAuthFailed(msg) from err
        except JackeryError as err:
            await self._async_cancel_discovery_task(legacy_task)
            self._reset_discovery_removal_confirmations()
            if self._device_index:
                _LOGGER.debug(
                    "Jackery system/list is temporarily unavailable; preserving "
                    "the validated discovery index for this HTTP refresh: %s",
                    err,
                )
                return None
            msg = f"system/list failed: {err}"
            raise UpdateFailed(msg) from err

        response = self.api.last_system_list_response
        source_valid = valid_system_discovery_response(response)
        entries = response.get(FIELD_DATA) if isinstance(response, Mapping) else None
        explicitly_empty = isinstance(entries, list) and not entries and not systems
        if not source_valid and not explicitly_empty:
            await self._async_cancel_discovery_task(legacy_task)
            self._reset_discovery_removal_confirmations()
            self.record_payload_validation_rejection("system_list_malformed")
            msg = (
                "system/list returned a missing or malformed system/device-list payload"
            )
            raise UpdateFailed(msg)
        if explicitly_empty:
            self._reset_discovery_removal_confirmations(DISCOVERY_SOURCE_SYSTEM_LIST)
        if not self._system_discovery_entries_are_valid(systems):
            await self._async_cancel_discovery_task(legacy_task)
            self._reset_discovery_removal_confirmations()
            msg = "system/list returned devices that cannot be indexed safely"
            raise UpdateFailed(msg)
        return systems, source_valid

    def _system_discovery_index(
        self,
        systems: list[dict[str, Any]],
        discovered_at: str,
    ) -> dict[str, dict[str, Any]]:
        """Build the property-parent index from validated system entries."""
        index: dict[str, dict[str, Any]] = {}
        for system in systems:
            system_id = system.get(FIELD_ID) or system.get(FIELD_SYSTEM_ID)
            devices = system[FIELD_DEVICES]
            accessories = [
                {**dict(device), SUBDEVICE_FIELD_LAST_SEEN_AT: discovered_at}
                for device in devices
                if isinstance(device, dict)
                and not self._is_property_device_candidate(device)
            ]
            system_meta = {
                key: value for key, value in system.items() if key != FIELD_DEVICES
            }
            system_meta[FIELD_ACCESSORIES] = accessories
            for device in devices:
                if not isinstance(
                    device, dict
                ) or not self._is_property_device_candidate(device):
                    continue
                device_id = device.get(FIELD_DEVICE_ID) or device.get(FIELD_ID)
                if not device_id:
                    continue
                device_meta = dict(device)
                device_meta[PAYLOAD_DISCOVERY_SOURCE] = DISCOVERY_SOURCE_SYSTEM_LIST
                index[str(device_id)] = {
                    FIELD_SYSTEM_ID: str(system_id) if system_id else None,
                    PAYLOAD_SYSTEM_META: system_meta,
                    PAYLOAD_DEVICE_META: device_meta,
                }
        return index

    def _validated_legacy_discovery(
        self,
        legacy: list[dict[str, Any]],
        *,
        has_system_devices: bool,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Validate one completed legacy bind/list response."""
        response = self.api.last_legacy_device_list_response
        source_valid = valid_discovery_list_response(response)
        if source_valid:
            return legacy, True
        self._reset_discovery_removal_confirmations(DISCOVERY_SOURCE_LEGACY_BIND_LIST)
        entries = response.get(FIELD_DATA) if isinstance(response, Mapping) else None
        explicitly_empty = isinstance(entries, list) and not entries and not legacy
        if explicitly_empty:
            _LOGGER.debug(
                "Jackery: legacy bind/list returned an explicit empty list; "
                "not using it as parent-removal evidence",
            )
            return [], False
        if not has_system_devices:
            self._reset_discovery_removal_confirmations()
            self.record_payload_validation_rejection("bind_list_malformed")
            msg = "legacy bind/list returned a missing or malformed list payload"
            raise UpdateFailed(msg)
        self.record_payload_validation_rejection("bind_list_malformed_preserved")
        _LOGGER.warning(
            "Jackery: legacy bind/list returned a malformed payload; "
            "preserving prior legacy devices",
        )
        return [], False

    async def _async_get_legacy_discovery(
        self,
        task: asyncio.Task[list[dict[str, Any]]],
        *,
        has_system_devices: bool,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Await supplementary legacy discovery without masking primary success."""
        try:
            legacy = await task
        except JackeryAuthError as err:
            if has_system_devices:
                self._reset_discovery_removal_confirmations(
                    DISCOVERY_SOURCE_LEGACY_BIND_LIST
                )
                _LOGGER.debug(
                    "Jackery: legacy portable discovery auth failed after "
                    "system/list succeeded; keeping system/list discovery",
                )
                return [], False
            self._reset_discovery_removal_confirmations()
            msg = (
                "Jackery credentials were rejected during legacy device discovery. "
                "Re-authentication is required."
            )
            raise ConfigEntryAuthFailed(msg) from err
        except JackeryError as err:
            if not has_system_devices:
                self._reset_discovery_removal_confirmations()
                msg = f"legacy bind/list failed: {err}"
                raise UpdateFailed(msg) from err
            self._reset_discovery_removal_confirmations(
                DISCOVERY_SOURCE_LEGACY_BIND_LIST
            )
            _LOGGER.debug(
                "Jackery: legacy portable discovery failed after system/list "
                "succeeded; preserving prior legacy devices: %s",
                err,
            )
            return [], False
        return self._validated_legacy_discovery(
            legacy,
            has_system_devices=has_system_devices,
        )

    def _merge_legacy_discovery(
        self,
        index: dict[str, dict[str, Any]],
        legacy: list[dict[str, Any]],
    ) -> None:
        """Add Jackery legacy parents that system/list did not contain."""
        for device in legacy:
            if not self._is_property_device_candidate(device):
                continue
            device_id = (
                device.get(FIELD_DEV_ID)
                or device.get(FIELD_DEVICE_ID)
                or device.get(FIELD_ID)
                or device.get(FIELD_DEV_SN)
                or device.get(FIELD_DEVICE_SN)
            )
            if not device_id or str(device_id) in index:
                continue
            device_meta = dict(device)
            device_meta[PAYLOAD_DISCOVERY_SOURCE] = DISCOVERY_SOURCE_LEGACY_BIND_LIST
            index[str(device_id)] = {
                FIELD_SYSTEM_ID: None,
                PAYLOAD_SYSTEM_META: {},
                PAYLOAD_DEVICE_META: device_meta,
            }

    async def _async_commit_discovery_index(
        self,
        new_index: dict[str, dict[str, Any]],
        *,
        system_source_valid: bool,
        legacy_source_valid: bool,
    ) -> None:
        """Reconcile, persist, and publish one complete discovery transaction."""
        fresh_device_ids = set(new_index)
        new_index, first_omissions, confirmed_removals = (
            self._reconcile_discovery_parent_removals(
                new_index,
                system_source_valid=system_source_valid,
                legacy_source_valid=legacy_source_valid,
            )
        )
        if first_omissions:
            _LOGGER.warning(
                "Jackery: authoritative discovery omitted %d parent device(s); "
                "retaining them until a second consecutive complete result",
                len(first_omissions),
            )
        if confirmed_removals:
            _LOGGER.warning(
                "Jackery: authoritative discovery confirmed removal of %d parent "
                "device(s) in two consecutive complete results",
                len(confirmed_removals),
            )
        self._device_index = new_index
        self._last_discovery_refresh_monotonic = time.monotonic()
        await self._async_save_discovery_cache()
        if self._device_index:
            self._schedule_background_once(
                "http_accessory_discovery",
                self._async_refresh_http_accessories,
                name=f"{DOMAIN}_http_accessory_discovery",
            )
        if fresh_device_ids:
            _LOGGER.info(
                "Jackery: discovered %d device(s) from system/list + legacy bind/list",
                len(fresh_device_ids),
            )
        elif not self._device_index:
            msg = (
                "Jackery: no devices found on either /v1/device/system/list "
                "or /v1/device/bind/list."
            )
            _LOGGER.error(msg)

    async def async_discover(self) -> bool:
        """Populate _device_index from config or /v1/device/system/list."""
        # Both discovery endpoints are independent. Start the supplementary
        # legacy request now so a cold poll spends one HTTP wave on discovery,
        # not two serial request timeouts before its first property snapshot.
        legacy_task = asyncio.create_task(
            self.api.async_list_devices_legacy(),
            name=f"{DOMAIN}_http_legacy_discovery",
        )
        system_discovery = await self._async_get_system_discovery(legacy_task)
        if system_discovery is None:
            return True
        systems, system_source_valid = system_discovery
        new_index = self._system_discovery_index(
            systems,
            datetime.now(UTC).isoformat(),
        )

        # Legacy bind/list is supplementary for mixed accounts. Some accounts can
        # have Home systems from system/list and Explorer portables from bind/list.
        legacy, legacy_source_valid = await self._async_get_legacy_discovery(
            legacy_task,
            has_system_devices=bool(new_index),
        )
        self._merge_legacy_discovery(new_index, legacy)

        await self._async_commit_discovery_index(
            new_index,
            system_source_valid=system_source_valid,
            legacy_source_valid=legacy_source_valid,
        )
        return True

    async def _async_enumerate_http_accessories(
        self,
        index: dict[str, dict[str, Any]],
    ) -> list[BaseException]:
        """Overlay HTTP-enumerated accessories onto each device's system metadata.

        This is the HTTP-primary discovery source for the ``accessories`` list read
        by the subdevice presence predicates, so subdevices are discovered even when
        MQTT never connects. It runs on the discovery cadence only and is therefore
        kept off the hot ``_async_update_data`` poll cycle.

        Failures never break discovery; they are logged and returned so an explicit
        user action can surface them. Enumeration does not own reauthentication:
        ``async_discover``'s primary ``system/list`` block runs *before* this and
        already converts an auth failure to ``ConfigEntryAuthFailed``.

        Args:
            index: Freshly built device index mapping device id to its discovery
                record. Accessory entries are merged into each record's system
                metadata in place, keyed by ``deviceSn`` for idempotency.

        Returns:
            The per-device enumeration failures, empty when every call succeeded.
        """
        if not index:
            return []
        # accessories/list is the read path. synchronizeSmartAccessoriesData is
        # an upload of device-reported sub-devices (app HomeDeviceController
        # posts a RequestTypeBean array) and must not be sent empty here.
        calls = {
            (dev_id, "accessories"): partial(
                self.api.async_get_accessories_list, dev_id
            )
            for dev_id in index
        }
        results = await self._async_http_calls(calls)
        failures: list[BaseException] = []
        for (dev_id, _endpoint), accessories in results.items():
            if isinstance(accessories, BaseException):
                _LOGGER.debug(
                    "Jackery: accessory enumeration failed for %s (best-effort): %s",
                    dev_id,
                    accessories,
                )
                failures.append(accessories)
                continue
            if isinstance(accessories, list):
                self._overlay_http_accessories(
                    index[dev_id],
                    [item for item in accessories if isinstance(item, dict)],
                )
        return failures

    async def _async_refresh_http_accessories(self) -> list[BaseException]:
        """Refresh HTTP accessory discovery outside the live-property hot path.

        Returns:
            The enumeration failures, empty when every call succeeded.
        """
        if self._shutdown_started or not self._device_index:
            return []
        before = copy.deepcopy(self._device_index)
        refreshed = copy.deepcopy(before)
        failures = await self._async_enumerate_http_accessories(refreshed)
        if operator.truth(self._shutdown_started):
            return failures

        next_index = dict(self._device_index)
        topology_updates: dict[str, dict[str, Any]] = {}
        index_changed = False
        for device_id, before_record in before.items():
            refreshed_record = refreshed.get(device_id)
            current_record = self._device_index.get(device_id)
            if not isinstance(refreshed_record, dict) or not isinstance(
                current_record, dict
            ):
                continue
            before_system = before_record.get(PAYLOAD_SYSTEM_META) or {}
            refreshed_system = refreshed_record.get(PAYLOAD_SYSTEM_META) or {}
            if not isinstance(before_system, dict) or not isinstance(
                refreshed_system, dict
            ):
                continue
            before_accessories = before_system.get(FIELD_ACCESSORIES)
            refreshed_accessories = refreshed_system.get(FIELD_ACCESSORIES)
            if refreshed_accessories == before_accessories:
                continue

            current_system = dict(current_record.get(PAYLOAD_SYSTEM_META) or {})
            current_system[FIELD_ACCESSORIES] = copy.deepcopy(refreshed_accessories)
            next_record = dict(current_record)
            next_record[PAYLOAD_SYSTEM_META] = current_system
            next_index[device_id] = next_record
            index_changed = True
            if self._accessory_topology(refreshed_accessories) != (
                self._accessory_topology(before_accessories)
            ):
                topology_updates[device_id] = {
                    PAYLOAD_SYSTEM: {
                        FIELD_ACCESSORIES: copy.deepcopy(refreshed_accessories),
                    },
                }

        if not index_changed:
            return failures
        self._device_index = next_index
        await self._async_save_discovery_cache()
        if topology_updates and self.data:
            self._push_partial_update(topology_updates)
        _LOGGER.debug("Jackery: refreshed HTTP accessory discovery in background")
        return failures

    @staticmethod
    def _accessory_topology(accessories: object) -> object:
        """Return accessory content without observation-only timestamps."""
        if not isinstance(accessories, list):
            return accessories
        return [
            {
                key: value
                for key, value in item.items()
                if key != SUBDEVICE_FIELD_LAST_SEEN_AT
            }
            if isinstance(item, dict)
            else item
            for item in accessories
        ]

    @staticmethod
    def _overlay_http_accessories(
        record: dict[str, Any],
        accessories: list[dict[str, Any]],
    ) -> None:
        """Merge HTTP accessory entries into a device record's system metadata.

        Entries are merged by ``deviceSn`` so an accessory already present from the
        ``system/list`` device array and the same accessory returned by
        ``accessories/list`` collapse to a single dict (idempotent — a duplicate
        serial is never appended). Entries without a serial are appended as-is.

        Only non-``None`` values from the HTTP item overwrite an existing entry, so
        a null field in the ``accessories/list`` payload (e.g. ``devType=None``)
        cannot blank a value ``system/list`` had populated. Blanking ``devType``
        would silently defeat the presence predicates, which compare
        ``str(devType) == "<n>"`` and would see ``"None"``.

        Args:
            record: Discovery record whose system metadata is updated in place.
            accessories: Accessory dicts from ``async_get_accessories_list``.
        """
        discovered_at = datetime.now(UTC).isoformat()
        valid = [
            {**item, SUBDEVICE_FIELD_LAST_SEEN_AT: discovered_at}
            for item in accessories
            if isinstance(item, dict)
        ]
        if not valid:
            return
        system_meta = record[PAYLOAD_SYSTEM_META]
        existing = system_meta.get(FIELD_ACCESSORIES)
        merged = list(existing) if isinstance(existing, list) else []
        for item in valid:
            merged = merge_subdevice_list_by_identity(merged, item)
        system_meta[FIELD_ACCESSORIES] = merged

    @callback
    def async_schedule_discovery_refresh(self) -> None:
        """Queue immediate HTTP discovery after a successful remote binding."""
        if self._shutdown_started:
            return
        self._last_discovery_refresh_monotonic = (
            time.monotonic() - self._slow_metrics_interval_sec
        )
        self.entry.async_create_background_task(
            self.hass,
            self.async_request_refresh(),
            name=f"{DOMAIN}_discovery_refresh_{self.entry.entry_id}",
            eager_start=False,
        )

    async def _async_refresh_discovery_if_due(self) -> None:
        """Refresh discovery metadata periodically for runtime device additions."""
        now = time.monotonic()
        if (
            now - self._last_discovery_refresh_monotonic
            < self._slow_metrics_interval_sec
        ):
            return
        old_device_ids = set(self._device_index)
        self._last_discovery_refresh_monotonic = now
        try:
            discovery_applied = await self.async_discover()
        except ConfigEntryAuthFailed:
            raise
        except JackeryAuthError as err:
            _raise_config_entry_auth_failed(
                "Jackery credentials were rejected during device rediscovery",
                err,
            )
        except JackeryError as err:
            _LOGGER.debug("Jackery runtime discovery refresh failed: %s", err)
            return
        except UpdateFailed as err:
            _LOGGER.debug("Jackery runtime discovery refresh failed: %s", err)
            return
        if not discovery_applied:
            return
        current_device_ids = set(self._device_index)
        removed_device_ids = old_device_ids - current_device_ids
        if removed_device_ids:
            removed_registry_devices = self._unlink_removed_parent_devices(
                removed_device_ids
            )
            _LOGGER.info(
                "Jackery: runtime discovery removed %d parent device(s) and "
                "unlinked %d registry device(s): %s",
                len(removed_device_ids),
                removed_registry_devices,
                ", ".join(sorted(removed_device_ids)),
            )
        new_device_ids = current_device_ids - old_device_ids
        if new_device_ids:
            _LOGGER.info(
                "Jackery: runtime discovery added %d device(s): %s",
                len(new_device_ids),
                ", ".join(sorted(new_device_ids)),
            )
            # The shared command router starts BLE and Cloud MQTT independently.
            # Do not gate a newly discovered device's Local-MQTT configuration
            # on either supplemental connection state.
            self.async_schedule_local_mqtt_device_config()

    def _unlink_removed_parent_devices(self, device_ids: set[str]) -> int:
        """Unlink removed parents and their descendants from this config entry."""
        if self.config_entry is None:
            return 0
        registry = dr.async_get(self.hass)
        unlinked = 0
        for device_id in sorted(device_ids):
            parent = registry.async_get_device_by_identifier(
                (DOMAIN, device_id),
                self.config_entry.entry_id,
            )
            if parent is not None:
                linked_device_ids = {parent.id}
                changed = True
                while changed:
                    changed = False
                    for device in registry.devices:
                        if (
                            device.id not in linked_device_ids
                            and device.via_device_id in linked_device_ids
                            and device.config_entry_id == self.entry.entry_id
                        ):
                            linked_device_ids.add(device.id)
                            changed = True
                self._remove_registry_entities_for_devices(linked_device_ids)
                ordered_device_ids = [
                    *sorted(linked_device_ids - {parent.id}),
                    parent.id,
                ]
                for registry_device_id in ordered_device_ids:
                    registry_device = registry.async_get(registry_device_id)
                    if (
                        registry_device is None
                        or registry_device.config_entry_id != self.entry.entry_id
                    ):
                        continue
                    # HA 2026.9: a device belongs to exactly one config entry,
                    # so detaching ours is removal — `remove_config_entry_id`
                    # now raises.
                    registry.async_remove_device(registry_device_id)
                    unlinked += 1
            for cache_key in tuple(self._slow_cache):
                if cache_key == f"dev:{device_id}" or cache_key.startswith(
                    f"dev:{device_id}:"
                ):
                    self._slow_cache.pop(cache_key, None)
            self._last_system_info_query.pop(device_id, None)
            self._last_weather_plan_query.pop(device_id, None)
            self._last_subdevice_query.pop(device_id, None)
            self._last_shadow_query.pop(device_id, None)
            self._system_info_cache.pop(device_id, None)
            self._system_info_cache_monotonic.pop(device_id, None)
            self._battery_pack_http_cache_seen.pop(device_id, None)
        return unlinked

    def _remove_registry_entities_for_devices(self, device_ids: set[str]) -> int:
        """Remove this config entry's entities attached to removed devices."""
        registry = er.async_get(self.hass)
        removed = 0
        for entity in tuple(
            er.async_entries_for_config_entry(registry, self.entry.entry_id)
        ):
            if entity.device_id not in device_ids:
                continue
            registry.async_remove(entity.entity_id)
            removed += 1
        return removed

    @staticmethod
    def _is_property_device_candidate(dev: dict[str, Any]) -> bool:
        """Filter out accessory entries that do not support /device/property."""
        # Observed for third-party accessories (e.g., Shelly): bindKey=0 and
        # no Jackery model metadata. Those IDs return API code=20000.
        bind_key = dev.get(FIELD_BIND_KEY)
        if safe_bool(bind_key) is False:
            return False
        if safe_int(dev.get(FIELD_DEV_TYPE)) == SUBDEVICE_DEV_TYPE_CT and safe_bool(
            dev.get(FIELD_IS_CLOUD)
        ):
            return False
        return not (not dev.get(FIELD_MODEL_CODE) and not dev.get(FIELD_DEV_MODEL))

    # ------------------------------------------------------------------
    # MQTT state management — delegated to MqttConnectionManager
    # ------------------------------------------------------------------

    @staticmethod
    def _is_mqtt_auth_failure(message: object) -> bool:
        """Return True for broker-side MQTT credential rejection."""
        return is_mqtt_auth_failure(message)

    def _mqtt_connect_backoff_remaining(self) -> int:
        """Return remaining Cloud-MQTT connect backoff seconds."""
        return self._mqtt_mgr.backoff_remaining()

    def _pause_mqtt_after_auth_failure(
        self,
        message: object,
        *,
        streak: int | None = None,
    ) -> None:
        """Pause MQTT after a broker auth rejection while HTTP keeps polling."""
        self.rejection_metrics.increment("mqtt_broker_rejections", str(message))
        self.api.invalidate_mqtt_session_for_http_refresh()
        self._mqtt_mgr.fingerprint = None
        self._mqtt_mgr.pause_after_auth_failure(message, streak=streak)

    def record_http_auth_rejection(self, status: int, data: object) -> None:
        """Record HTTP/API authentication rejection metrics."""
        reason = f"http_{status}"
        # The API client owns the App-specific token-expiry payload contract.
        if self.api.is_token_expired_response(status, data):
            self.rejection_metrics.increment("auth_token_expiry_rejections", reason)
            return
        self.rejection_metrics.increment("http_auth_rejections", reason)

    def record_schema_rejection(self, reason: str) -> None:
        """Record a schema/data-quality rejection."""
        self.rejection_metrics.increment("schema_rejections", reason)

    def record_payload_validation_rejection(self, reason: str) -> None:
        """Record a payload discarded for violating the expected schema."""
        self.rejection_metrics.increment("payload_validation_rejections", reason)

    def record_timestamp_skew_rejection(self, reason: str) -> None:
        """Record a value whose timestamp drift put it outside tolerance."""
        self.rejection_metrics.increment("timestamp_skew_rejections", reason)

    def defer_background_auth_failure(self, err: ConfigEntryAuthFailed) -> None:
        """Route background auth failures through the next coordinator refresh."""
        self._mqtt_mgr.defer_background_auth_failure(self._mqtt, str(err))

    def _bump_polling_diag(self, key: str) -> None:
        """Increment a numeric HTTP polling diagnostic counter safely."""
        values = self._polling_diagnostics
        current = safe_int(values.get(key)) or 0
        values[key] = current + 1

    def _note_polling_timeout(self, started: float) -> None:
        """Record one bounded HTTP polling-timeout incident."""
        completed = time.monotonic()
        elapsed = max(0.0, completed - started)
        interval_sec = self._configured_update_interval.total_seconds()
        overrun_sec = max(0.0, elapsed - interval_sec)
        now_iso = dt_util.utcnow().isoformat()
        diagnostics = self._polling_diagnostics
        diagnostics["last_status"] = "timeout"
        diagnostics["last_cycle_elapsed_sec"] = round(elapsed, 3)
        diagnostics["current_overrun_sec"] = round(overrun_sec, 3)
        diagnostics["last_timeout_at"] = now_iso
        diagnostics["last_timeout_elapsed_sec"] = round(elapsed, 3)
        diagnostics["incident_max_timeout_elapsed_sec"] = round(
            max(
                float(diagnostics.get("incident_max_timeout_elapsed_sec", 0.0)),
                elapsed,
            ),
            3,
        )
        if overrun_sec > 0.0:
            diagnostics["last_overrun_sec"] = round(overrun_sec, 3)
            diagnostics["last_overrun_at"] = now_iso
            diagnostics["max_overrun_sec"] = round(
                max(float(diagnostics.get("max_overrun_sec", 0.0)), overrun_sec),
                3,
            )
        if bool(diagnostics.get("timeout_active")):
            return
        diagnostics["timeout_active"] = True
        diagnostics["timeout_incident_count"] = (
            safe_int(diagnostics.get("timeout_incident_count")) or 0
        ) + 1
        diagnostics["timeout_started_at"] = now_iso
        diagnostics["incident_max_timeout_elapsed_sec"] = round(elapsed, 3)
        self._polling_timeout_started_monotonic = started
        _LOGGER.warning(
            "Jackery HTTP polling timed out after %.2fs; HTTP will retry on the "
            "next coordinator cycle",
            elapsed,
        )

    def _recover_polling_timeout(self) -> None:
        """Close an active HTTP polling-timeout incident after a clean cycle."""
        diagnostics = self._polling_diagnostics
        if not bool(diagnostics.get("timeout_active")):
            return
        completed = time.monotonic()
        started = self._polling_timeout_started_monotonic
        duration = max(0.0, completed - started) if started is not None else 0.0
        diagnostics["timeout_active"] = False
        diagnostics["last_timeout_recovered_at"] = dt_util.utcnow().isoformat()
        diagnostics["last_timeout_recovery_duration_sec"] = round(duration, 3)
        _LOGGER.info(
            "Jackery HTTP polling recovered after %.2fs; longest timed-out cycle "
            "was %.2fs",
            duration,
            float(diagnostics.get("incident_max_timeout_elapsed_sec", 0.0)),
        )
        self._polling_timeout_started_monotonic = None

    async def async_start_mqtt(self) -> None:
        """Start (or reconfigure) MQTT push channel."""
        if self._mqtt is None:
            try:
                mqtt_client_cls = await self.hass.async_add_executor_job(
                    _load_mqtt_push_client,
                )
            except ModuleNotFoundError as err:
                if err.name != "aiomqtt":
                    raise
                _LOGGER.warning(
                    "Jackery MQTT push is unavailable because aiomqtt is not installed",
                )
                return

            # The deferred Layer-5 startup and a foreground command can reach
            # this point concurrently. Re-check after the executor await so
            # only one runtime is constructed and owned by the coordinator.
            if self._mqtt is None:
                self._mqtt = mqtt_client_cls(
                    self.hass,
                    self.async_handle_mqtt_message,
                    self._async_mqtt_connected,
                    disconnect_callback=self._async_handle_mqtt_disconnect,
                    config_entry=getattr(self, "entry", None),
                )
        try:
            # Layer 5 is supplemental. Initial MQTT startup must not wait for
            # broker CONNACK because that can stall the primary HTTP path.
            await self._async_ensure_mqtt(force=True, wait_connected=False)
        except ConfigEntryAuthFailed as err:
            # MQTT is a supplemental transport. A connect/startup failure must
            # not open reauth or stop the HTTP coordinator; the HTTP/API path is
            # the only auth authority.
            self.defer_background_auth_failure(err)
        except RuntimeError as err:
            _LOGGER.debug(
                "Jackery MQTT initial connect did not complete; "
                "HTTP polling remains active: %s",
                err,
            )
            return

    async def _async_mqtt_connected(self) -> None:
        """Request a full app-style MQTT snapshot after every broker connect."""
        if self._shutdown_started:
            return
        self._synchronize_mqtt_session_generation()
        self._mqtt_birth_snapshot_pending = True
        self._mqtt_mgr.record_connect_success(self._mqtt, self.api.mqtt_fingerprint)
        # Re-run the App-proven 3046/BLE-113 bridge configuration after each
        # Cloud-MQTT reconnect. The direct Local-MQTT lifecycle also schedules
        # this independently, so BLE-only operation does not depend on Cloud MQTT.
        self.async_schedule_local_mqtt_device_config()
        snapshot = dict(self.data or {})
        if not snapshot:
            _LOGGER.debug(
                "Jackery Cloud MQTT birth snapshot deferred until HTTP discovery "
                "provides the device inventory"
            )
            return

        await self._async_mqtt_poll_queries(snapshot)

    def _synchronize_mqtt_session_generation(self) -> int:
        """Synchronize session state with the MQTT client's ownership counter."""
        mqtt = getattr(self, "_mqtt", None)
        current_generation = getattr(self, "_mqtt_session_generation", 0)
        generation = mqtt.session_generation if mqtt is not None else current_generation
        if not hasattr(self, "_mqtt_session_generation"):
            self._mqtt_session_generation = generation
        if generation == current_generation:
            return generation
        self._mqtt_session_generation = generation
        if not hasattr(self, "_mqtt_session_actions_seen"):
            self._mqtt_session_actions_seen = set()
        self._mqtt_session_actions_seen.clear()
        self._mqtt_birth_snapshot_pending = True
        if not hasattr(self, "_cloud_mqtt_command_failures"):
            self._cloud_mqtt_command_failures = {}
        self._cloud_mqtt_command_failures.clear()
        if not hasattr(self, "_cloud_mqtt_command_attempts"):
            self._cloud_mqtt_command_attempts = {}
        self._cloud_mqtt_command_attempts.clear()
        return generation

    async def _async_handle_mqtt_disconnect(self) -> None:
        """Recover from a server-side MQTT drop without flooding the log.

        Some Jackery broker disconnects (server-side TCP reset, Errno 104)
        cause aiomqtt's session task to exit with an MqttError. Recreating
        the client immediately on disconnect tears down the prior session
        cleanly and queues a fresh broker session, respecting
        ``MQTT_RECONNECT_THROTTLE_SEC`` so a flapping link cannot cause
        reconnect storms.
        """
        if self._shutdown_started or self._mqtt is None:
            return
        last_error = self._mqtt.diagnostics.get("last_error")
        if last_error:
            self._mqtt_mgr.handle_connect_error(self._mqtt, last_error)
        stopping_states = {
            CoreState.stopping,
            CoreState.stopped,
        }
        final_write_state = getattr(CoreState, "final_write", None)
        if final_write_state is not None:
            stopping_states.add(final_write_state)
        if self.hass.state in stopping_states:
            return

        mqtt = self._mqtt

        async def _reconnect_background() -> None:
            """Retry this Cloud-MQTT client until it connects or is stopped."""
            while (
                not self._shutdown_started
                and self._mqtt is mqtt
                and not mqtt.is_connected
            ):
                retry_delay = self._mqtt_mgr.retry_delay()
                if retry_delay > 0:
                    await asyncio.sleep(retry_delay)
                if self._shutdown_started or self._mqtt is not mqtt:
                    return
                try:
                    # This is the dedicated recovery loop: after the manager's
                    # bounded delay has elapsed it must start a fresh session and
                    # observe the CONNACK/subscription result before deciding
                    # whether another retry is needed.  Fire-and-forget startup
                    # left a disconnected client parked until an unrelated call.
                    await self._async_ensure_mqtt(force=True, wait_connected=True)
                except ConfigEntryAuthFailed as err:
                    self.defer_background_auth_failure(err)
                except JackeryAuthError as err:
                    if self._mqtt_mgr.retry_delay() <= 0:
                        self._mqtt_mgr.handle_connect_error(mqtt, err)
                    _LOGGER.debug(
                        "Jackery MQTT auto-reconnect hit a transport auth error; "
                        "HTTP polling remains authoritative: %s",
                        err,
                    )
                except BACKGROUND_TASK_ERRORS as err:
                    if self._mqtt_mgr.retry_delay() <= 0:
                        self._mqtt_mgr.handle_connect_error(mqtt, err)
                    _LOGGER.debug(
                        "Jackery MQTT auto-reconnect after disconnect failed: %s",
                        err,
                    )
                if self._mqtt_mgr.retry_delay() <= 0:
                    self._mqtt_mgr.note_connect_failure(
                        mqtt.diagnostics.get("last_error")
                        or "MQTT session did not connect",
                    )

        self._schedule_background_once(
            "mqtt_reconnect",
            _reconnect_background,
            name=f"{DOMAIN}_mqtt_reconnect",
        )

    @property
    def configured_update_interval(self) -> timedelta:
        """The integration's coordinator polling interval."""
        return self._configured_update_interval

    async def _async_http_call(
        self,
        call: Callable[[], Awaitable[_HttpPayload]],
    ) -> _HttpPayload:
        """Run one Layer-3 operation under the coordinator-wide limit."""
        async with self._http_request_semaphore:
            return await call()

    async def _async_http_calls(
        self,
        calls: Mapping[_HttpCallKey, Callable[[], Awaitable[_HttpPayload]]],
    ) -> dict[_HttpCallKey, _HttpPayload | BaseException]:
        """Run keyed independent HTTP calls with structured concurrency.

        Transport and payload failures remain values owned by their stable
        device/endpoint key. Authentication failures escape the worker and
        make ``TaskGroup`` cancel siblings immediately. Cancellation is never
        converted into data, which lets config-entry unload drain cleanly.
        """
        results: dict[_HttpCallKey, _HttpPayload | BaseException] = {}

        async def _worker(
            key: _HttpCallKey,
            call: Callable[[], Awaitable[_HttpPayload]],
        ) -> None:
            try:
                results[key] = await self._async_http_call(call)
            except (JackeryAuthError, asyncio.CancelledError):  # fmt: skip
                raise
            except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]  # isolate transport/payload errors
                results[key] = err

        try:
            async with asyncio.TaskGroup() as group:
                for key, call in calls.items():
                    group.create_task(_worker(key, call), name=f"{DOMAIN}_http_{key}")
        except* JackeryAuthError as auth_group:
            raise auth_group.exceptions[0] from None
        return results

    def async_set_scan_interval(self, update_interval: timedelta) -> None:
        """Apply a new live-poll interval without reloading the config entry.

        The options flow can change the cadence at runtime. Both the configured
        baseline (used for cycle budgets and TTL derivations) and the
        coordinator's own scheduling interval have to move together, otherwise
        the overrun accounting keeps measuring against the old cadence.
        """
        self._configured_update_interval = update_interval
        interval_sec = max(15, int(update_interval.total_seconds()))
        self._slow_metrics_interval_sec = max(
            SLOW_METRICS_INTERVAL_SEC,
            interval_sec,
        )
        if self._statistics_http_unsub is not None:
            self._statistics_http_unsub()
            self._statistics_http_unsub = async_track_time_interval(
                self.hass,
                self._async_poll_http_statistics,
                min(update_interval, timedelta(seconds=30)),
            )
        if self._mqtt_poll_unsub is not None:
            self._mqtt_poll_unsub()
            self._mqtt_poll_unsub = async_track_time_interval(
                self.hass, self._async_poll_cloud_mqtt, update_interval
            )
        self._system_info_query_interval_sec = interval_sec
        self._subdevice_query_interval_sec = interval_sec
        cast("Any", self).update_interval = update_interval

    @staticmethod
    def _poll_cycle_timeout_seconds() -> float:
        """Return the hard cap for an HTTP coordinator cycle."""
        # A property fetch may invalidate the current device index and trigger
        # rediscovery within this same outer timeout. Its replacement size is
        # unknowable at cycle start, so a shorter warm-cycle budget can cancel a
        # valid newly discovered multi-device request queue.
        return COORDINATOR_UPDATE_TIMEOUT_SEC

    def _schedule_background_once(
        self,
        key: str,
        factory: Callable[[], Coroutine[Any, Any, Any]],
        *,
        name: str,
    ) -> asyncio.Task[Any] | None:
        """Create one identity-safe coordinator task for a logical operation."""
        if self._shutdown_started:
            return None
        current = self._background_tasks.get(key)
        if current is not None and not current.done():
            return current
        task = self._create_entry_background_task(
            factory(),
            name=name,
        )
        self._background_tasks[key] = task

        def _task_done(done: asyncio.Task[Any]) -> None:
            if self._background_tasks.get(key) is done:
                self._background_tasks.pop(key, None)
            try:
                done.result()
            except asyncio.CancelledError:
                return
            except ConfigEntryAuthFailed as err:
                self.defer_background_auth_failure(err)
            except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]  # Callback must consume every failed task.
                _LOGGER.debug("Jackery background task %s failed: %s", key, err)

        task.add_done_callback(_task_done)
        return task

    def _create_entry_background_task(
        self,
        operation: Coroutine[Any, Any, Any],
        *,
        name: str,
    ) -> asyncio.Task[Any]:
        """Create coordinator work owned by this config entry."""
        entry = getattr(self, "config_entry", None) or getattr(self, "entry", None)
        create_background_task = getattr(
            entry,
            "async_create_background_task",
            None,
        )
        if create_background_task is not None:
            return cast(
                "asyncio.Task[Any]",
                create_background_task(
                    self.hass,
                    operation,
                    name=name,
                    eager_start=False,
                ),
            )
        task: asyncio.Task[Any] = self.hass.async_create_background_task(
            operation, name=name, eager_start=False
        )
        return task

    @callback
    def async_schedule_local_mqtt_device_config(self) -> asyncio.Task[Any] | None:
        """Schedule one config push and replay a connect that arrives mid-flight."""
        key = "local_mqtt_device_config"
        if self._shutdown_started:
            return None
        self._local_mqtt_config_diagnostics["scheduled"] = (
            safe_int(self._local_mqtt_config_diagnostics.get("scheduled")) or 0
        ) + 1
        current = self._background_tasks.get(key)
        if current is not None and not current.done():
            # A transport state change arrived while the idempotent App command
            # was in flight. Replay once after it completes; never overlap
            # 3046/BLE-113 writers.
            self._local_mqtt_config_retry_pending = True
            return current

        async def _apply_with_pending_replay() -> None:
            failure_retry = 0
            while not self._shutdown_started:
                self._local_mqtt_config_retry_pending = False
                success = await self.async_apply_local_mqtt_config_to_devices()
                awaiting_device_traffic = self._local_mqtt_config_diagnostics.get(
                    "last_status",
                ) in {
                    "awaiting_device_traffic",
                    "config_confirmed_awaiting_device_traffic",
                }
                if success is False or awaiting_device_traffic:
                    if failure_retry >= len(_LOCAL_MQTT_CONFIG_RETRY_DELAYS_SEC):
                        self._local_mqtt_config_diagnostics[
                            "last_retry_exhausted_at"
                        ] = datetime.now(UTC).isoformat()
                        return
                    await self._async_local_mqtt_config_retry_sleep(
                        _LOCAL_MQTT_CONFIG_RETRY_DELAYS_SEC[failure_retry],
                    )
                    failure_retry += 1
                    continue
                failure_retry = 0
                if not self._local_mqtt_config_retry_pending:
                    return

        return self._schedule_background_once(
            key,
            _apply_with_pending_replay,
            name=f"{DOMAIN}_local_mqtt_device_config",
        )

    @staticmethod
    async def _async_local_mqtt_config_retry_sleep(delay: float) -> None:
        """Sleep before a bounded 3046/BLE-113 retry without blocking HA."""
        await asyncio.sleep(delay)

    def _note_property_equivalent_push(
        self,
        _device_id: str,
        body: Mapping[str, Any],
    ) -> None:
        """Remember the latest property-equivalent push for diagnostics."""
        now = time.monotonic()
        if any(key in body for key in self._MAIN_LIVE_PROPERTY_KEYS):
            self._last_property_push_monotonic = now

    def _supplemental_transport_tasks(self) -> set[asyncio.Task[Any]]:
        """Return background work that must never fence primary HTTP startup."""
        pending_tasks = {
            task
            for task in (
                self._statistics_backfill_task,
                self._slow_metrics_bg_task,
                self._mqtt_poll_task,
                self._shadow_fallback_task,
                *self._battery_pack_ota_tasks.values(),
                *self._background_tasks.values(),
            )
            if task is not None and not task.done()
        }
        self._retain_pending_supplemental_tasks(pending_tasks)
        return pending_tasks

    def _retain_pending_supplemental_tasks(
        self,
        pending_tasks: set[asyncio.Task[Any]],
    ) -> None:
        """Drop completed supplemental task references and retain retryable work."""
        if self._statistics_backfill_task not in pending_tasks:
            self._statistics_backfill_task = None
        if self._slow_metrics_bg_task not in pending_tasks:
            self._slow_metrics_bg_task = None
        if self._mqtt_poll_task not in pending_tasks:
            self._mqtt_poll_task = None
        if self._shadow_fallback_task not in pending_tasks:
            self._shadow_fallback_task = None
        self._battery_pack_ota_tasks = {
            key: task
            for key, task in self._battery_pack_ota_tasks.items()
            if task in pending_tasks
        }
        self._background_tasks = {
            key: task
            for key, task in self._background_tasks.items()
            if task in pending_tasks
        }

    def _fence_shutdown_callbacks(self) -> None:
        """Synchronously stop new callbacks before shutdown awaits anything."""
        # Reload must not wait for BLE/MQTT drains or diagnostic file writes.
        # Fence callbacks synchronously; the retained coordinator owns those
        # resources until ``async_stop_supplemental_transports`` finishes them.
        self._shutdown_started = True
        self._ble_shutdown_drain_active = True
        if self._poll_watchdog_unsub is not None:
            self._poll_watchdog_unsub()
            self._poll_watchdog_unsub = None
        mqtt_poll_unsub = getattr(self, "_mqtt_poll_unsub", None)
        if mqtt_poll_unsub is not None:
            mqtt_poll_unsub()
            self._mqtt_poll_unsub = None
        statistics_http_unsub = getattr(self, "_statistics_http_unsub", None)
        if statistics_http_unsub is not None:
            statistics_http_unsub()
            self._statistics_http_unsub = None
        if self._ble_listener is None:
            self._ble_shutdown_drain_active = False

    async def _async_await_base_shutdown(self) -> None:
        """Await the single HA-owned base shutdown without cancelling it."""
        if self._base_shutdown_task is None:
            self._base_shutdown_task = self.hass.async_create_background_task(
                super().async_shutdown(),
                name=f"{DOMAIN}_base_shutdown_{self.entry.entry_id}",
                eager_start=False,
            )
        base_shutdown_task = self._base_shutdown_task
        try:
            await asyncio.shield(base_shutdown_task)
        except asyncio.CancelledError:
            # If only this outer waiter was cancelled, the shielded primary
            # shutdown still owns the work and must remain single-flight.
            if (
                base_shutdown_task.done()
                and self._base_shutdown_task is base_shutdown_task
            ):
                self._base_shutdown_task = None
            raise
        except Exception:
            if self._base_shutdown_task is base_shutdown_task:
                self._base_shutdown_task = None
            raise

    async def _async_cancel_active_http_updates_for_shutdown(self) -> None:
        """Cancel primary HTTP updates and retain any task still unwinding."""
        tracked_tasks = set(self._active_http_update_tasks)
        for task in tracked_tasks:
            if not task.done():
                task.cancel()
        if tracked_tasks:
            done_tasks, pending_tasks = await asyncio.wait(
                tracked_tasks,
                timeout=0,
            )
            for task in done_tasks:
                try:
                    task.result()
                except asyncio.CancelledError:
                    continue
                except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]
                    _LOGGER.warning(
                        "Jackery background task %s failed during stop: %s",
                        task.get_name(),
                        err,
                    )
            self._active_http_update_tasks.intersection_update(pending_tasks)

    async def async_shutdown(self) -> None:
        """Fence primary updates and hand slow transport cleanup to the reaper."""
        self._fence_shutdown_callbacks()
        await self._async_await_base_shutdown()
        await self._async_cancel_active_http_updates_for_shutdown()

    @property
    def has_pending_supplemental_transport_cleanup(self) -> bool:
        """Whether there are pending supplemental transport tasks to clean up."""
        return bool(
            self._supplemental_transport_tasks()
            or bool(getattr(self, "_layer5_stop_tasks", {}))
            or getattr(self, "_mqtt", None) is not None
            or getattr(self, "_ble_listener", None) is not None
        )

    async def async_stop_supplemental_transports(self) -> None:
        """Retry pending task and transport cleanup, preserving visible failures."""
        await self._async_flush_payload_debug_events()
        tasks = self._supplemental_transport_tasks()
        for task in tasks:
            task.cancel()
        pending_tasks: set[asyncio.Task[Any]] = set()
        if tasks:
            done_tasks, pending_tasks = await asyncio.wait(
                tasks,
                timeout=_BACKGROUND_TASK_STOP_TIMEOUT_SEC,
            )
            for task in done_tasks:
                try:
                    task.result()
                except asyncio.CancelledError:
                    continue
                except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]
                    _LOGGER.warning(
                        "Jackery supplemental task %s failed during cleanup: %s",
                        task.get_name(),
                        err,
                    )
        self._retain_pending_supplemental_tasks(pending_tasks)
        cleanup_errors: list[str] = []
        if pending_tasks:
            cleanup_errors.append(
                f"{len(pending_tasks)} supplemental task(s) did not stop within "
                f"{_BACKGROUND_TASK_STOP_TIMEOUT_SEC:.1f}s"
            )
        cleanup_errors.extend(await self._async_stop_layer5_transports())
        if cleanup_errors:
            raise RuntimeError("; ".join(cleanup_errors))

    async def _async_stop_layer5_transports(self) -> list[str]:
        """Serialize inspection, waiting, and consumption of Layer-5 owners."""
        lock = getattr(self, "_layer5_stop_lock", None)
        if not isinstance(lock, asyncio.Lock):
            lock = asyncio.Lock()
            self._layer5_stop_lock = lock
        async with lock:
            return await self._async_stop_layer5_transports_locked()

    def _layer5_stop_task_records(
        self,
    ) -> dict[str, tuple[object, asyncio.Task[None]]]:
        """Return the retained single-flight stop-task records."""
        records = getattr(self, "_layer5_stop_tasks", None)
        if isinstance(records, dict):
            return cast("dict[str, tuple[object, asyncio.Task[None]]]", records)
        records = {}
        self._layer5_stop_tasks = records
        return records

    @staticmethod
    def _layer5_stop_record_state(
        record: object,
        client: object,
    ) -> tuple[asyncio.Task[None] | None, bool]:
        """Return this client's task and whether an older task blocks it."""
        if not (
            isinstance(record, tuple)
            and len(record) == _LAYER5_STOP_RECORD_FIELDS
            and isinstance(record[1], asyncio.Task)
        ):
            return None, False
        task = cast("asyncio.Task[None]", record[1])
        if record[0] is client:
            return task, False
        return None, not task.done()

    def _create_layer5_stop_task(
        self,
        label: str,
        attribute: str,
        client: object,
        records: dict[str, tuple[object, asyncio.Task[None]]],
    ) -> tuple[asyncio.Task[None] | None, str | None]:
        """Start one HA-owned transport stop task, or finish a sync stop."""
        records.pop(label, None)
        stop = getattr(client, "async_stop", None)
        if not callable(stop):
            return None, None
        try:
            operation = stop()
        except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]
            return None, f"{label} stop failed: {err}"
        if not inspect.isawaitable(operation):
            if getattr(self, attribute, None) is client:
                setattr(self, attribute, None)
            return None, None

        async def _await_stop(awaitable: Awaitable[object] = operation) -> None:
            await awaitable

        stop_wrapper = _await_stop()
        try:
            task = self.hass.async_create_background_task(
                stop_wrapper,
                name=(
                    f"{DOMAIN}_{label.casefold()}_transport_stop_{self.entry.entry_id}"
                ),
                eager_start=False,
            )
        except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]
            stop_wrapper.close()
            close_operation = getattr(operation, "close", None)
            if callable(close_operation):
                close_operation()
            return None, f"{label} stop task creation failed: {err}"
        records[label] = (client, task)
        return task, None

    async def _async_collect_layer5_stop_results(
        self,
        active: dict[asyncio.Task[None], tuple[str, str, object]],
    ) -> list[str]:
        """Consume completed stops and retain visible errors for pending ones."""
        if not active:
            return []
        done, pending = await asyncio.wait(
            set(active),
            timeout=_BACKGROUND_TASK_STOP_TIMEOUT_SEC,
        )
        errors: list[str] = []
        for task in done:
            label, attribute, client = active[task]
            error = self._consume_layer5_stop_task(
                label,
                attribute,
                client,
                task,
            )
            if error is not None:
                errors.append(error)
        for task in pending:
            label, _attribute, _client = active[task]
            errors.append(
                f"{label} stop still pending after "
                f"{_BACKGROUND_TASK_STOP_TIMEOUT_SEC:.1f}s"
            )
        return errors

    async def _async_stop_layer5_transports_locked(self) -> list[str]:
        """Hard-bound and single-flight MQTT/BLE transport shutdown.

        Pending stop tasks remain HA-owned and are retried by supplemental
        cleanup. They never fence the already-stopped primary HTTP coordinator.
        """
        stop_tasks = self._layer5_stop_task_records()
        stop_errors: list[str] = []
        active: dict[asyncio.Task[None], tuple[str, str, object]] = {}
        for label, attribute in (("MQTT", "_mqtt"), ("BLE", "_ble_listener")):
            client = getattr(self, attribute, None)
            if client is None or not hasattr(client, "async_stop"):
                continue

            record = stop_tasks.get(label)
            task, replacement_blocked = self._layer5_stop_record_state(record, client)
            if task is not None:
                if task.done():
                    error = self._consume_layer5_stop_task(
                        label,
                        attribute,
                        client,
                        task,
                    )
                    if error is not None:
                        stop_errors.append(error)
                    continue
                active[task] = (label, attribute, client)
                continue
            if replacement_blocked:
                stop_errors.append(
                    f"{label} replacement is waiting for an older stop task"
                )
                continue
            new_task, error = self._create_layer5_stop_task(
                label,
                attribute,
                client,
                stop_tasks,
            )
            if error is not None:
                stop_errors.append(error)
            elif new_task is not None:
                active[new_task] = (label, attribute, client)

        stop_errors.extend(await self._async_collect_layer5_stop_results(active))
        return stop_errors

    def _consume_layer5_stop_task(
        self,
        label: str,
        attribute: str,
        client: object,
        task: asyncio.Task[None],
    ) -> str | None:
        """Consume one completed transport stop and clear only its identity."""
        record = self._layer5_stop_tasks.get(label)
        if not (
            isinstance(record, tuple)
            and len(record) == _LAYER5_STOP_RECORD_FIELDS
            and record[0] is client
            and record[1] is task
        ):
            return f"{label} stop task lost ownership before completion"
        self._layer5_stop_tasks.pop(label, None)
        try:
            task.result()
        except asyncio.CancelledError:
            return f"{label} stop was cancelled"
        except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]
            return f"{label} stop failed: {err}"
        if getattr(self, attribute, None) is client:
            setattr(self, attribute, None)
        if label == "BLE":
            self._ble_shutdown_drain_active = False
        return None

    # ------------------------------------------------------------------
    # BLE transport (experimental, Phase 3a)
    # ------------------------------------------------------------------

    def _ble_writes_enabled(self) -> bool:
        """Return whether BLE writes are allowed for this entry.

        Deliberately gated on the BLE transport option **alone**. An earlier
        revision required a second ``enable_ble_writes`` opt-in (default off)
        on top of it, which meant the BLE setters never fired unless both switches
        were on. BLE writes are no longer experimental, so that second gate is gone
        and the option stays hidden: enabling the BLE transport enables the setters
        with it. Do not restore the second gate.
        """
        return config_entry_bool_option(
            self.entry,
            CONF_ENABLE_BLE_TRANSPORT,
            DEFAULT_ENABLE_BLE_TRANSPORT,
        )

    async def async_send_ble_command(
        self,
        device_id: str,
        **options: Unpack[_BleSendOptions],
    ) -> bool:
        """Send a single command frame to the device over BLE.

        Accepts the same ``cmd``/body shape as the MQTT setter pipeline:
        JSON-serialises ``body`` if it is a dict, otherwise uses it
        verbatim. Returns ``True`` if the GATT write completed (and, when
        ``wait_for_ack`` is set, the device echoed a decoded notify frame
        in time). Returns ``False`` only when the BLE listener is not
        connected to the device. The shared command router starts the
        Cloud-MQTT attempt independently, so either transport can complete
        the command.

        Raises ``RuntimeError`` on ACK timeout when ``wait_for_ack`` is
        enabled. The shared command router isolates that BLE failure from
        the concurrent Cloud-MQTT write. SolarVault setter writes are
        idempotent.

        The trailer is currently sent as four NUL bytes — the firmware
        may or may not validate it; see :class:`.client.ble.BleBinaryFrame`.
        """
        cmd = options["cmd"]
        body = options["body"]
        flags = options.get("flags", 0)
        wait_for_ack = options.get("wait_for_ack", False)
        ack_timeout_sec = options.get(
            "ack_timeout_sec",
            DEFAULT_BLE_ACK_TIMEOUT_SEC,
        )
        mtu_override = options.get("mtu_override")
        connect_timeout_sec = options.get("connect_timeout_sec", 0.0)
        portable_ble_type = PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID.get(flags)
        if (
            isinstance(flags, bool)
            or isinstance(cmd, bool)
            or (
                (flags, cmd) not in _HOME_BLE_COMMAND_PAIRS and portable_ble_type != cmd
            )
        ):
            return False
        if not self._ble_writes_enabled() or self._ble_listener is None:
            return False

        # FIX: Body-Validierung hinzufügen
        # Type signature ensures body is dict | bytes,
        # but validate dict is JSON-serializable
        if isinstance(body, dict):
            # JSON-Validierung
            try:
                json.dumps(body)
            except (TypeError, ValueError):  # fmt: skip
                _LOGGER.exception(
                    "Invalid JSON in BLE command body for device %s", device_id
                )
                raise

        # Device-Lock für Race-Condition-Schutz hinzufügen
        if not hasattr(self, "_device_locks"):
            self._device_locks: dict[str, asyncio.Lock] = {}

        lock = self._device_locks.setdefault(device_id, asyncio.Lock())

        async with lock:
            if isinstance(body, dict):
                transport_body = self._command_body_for_transport(body, cmd=cmd)
                payload = json.dumps(
                    transport_body,
                    separators=(",", ":"),
                    ensure_ascii=False,
                )
                body_bytes = payload.encode("utf-8")
            else:
                body_bytes = bytes(body)
            if (
                connect_timeout_sec > 0
                and not await self._ble_listener.async_ensure_connected(
                    device_id,
                    timeout_sec=connect_timeout_sec,
                )
            ):
                return False
            sent = await self._ble_listener.async_send_command(
                device_id,
                msg_id=flags,
                ble_msg_type=cmd,
                body=body_bytes,
                wait_for_ack=wait_for_ack,
                ack_timeout_sec=ack_timeout_sec,
                mtu_override=mtu_override,
            )
            return bool(sent)

    def ble_observations(self) -> dict[str, Any]:
        """Return a JSON-friendly snapshot of the BLE listener stats.

        Used by diagnostics + the optional BLE-status sensor. Returns an
        empty dict when BLE is disabled or the listener is not running so
        the integration stays usable on systems without Bluetooth.
        """
        ble_enabled = config_entry_bool_option(
            self.entry,
            CONF_ENABLE_BLE_TRANSPORT,
            DEFAULT_ENABLE_BLE_TRANSPORT,
        )
        ble_write_enabled = self._ble_writes_enabled()
        listener_running = self._ble_listener is not None

        listener_stats: dict[str, Any] = (
            dict(self._ble_listener.all_stats())
            if self._ble_listener is not None
            else {}
        )

        device_ids = set(self._device_index)
        device_ids.update(listener_stats)
        snapshot: dict[str, Any] = {}
        for device_id in sorted(device_ids):
            stats = listener_stats.get(device_id)
            last_frame = getattr(stats, "last_frame", None)
            last_connect_at = getattr(stats, "last_connect_at", None)
            last_disconnect_at = getattr(stats, "last_disconnect_at", None)
            last_ack_at = getattr(stats, "last_ack_at", None)
            entry: dict[str, Any] = {
                "enabled": ble_enabled,
                "write_enabled": ble_write_enabled,
                "running": listener_running,
                "advertisements_seen": int(getattr(stats, "advertisements_seen", 0)),
                "connect_attempts": int(getattr(stats, "connect_attempts", 0)),
                "connect_failures": int(getattr(stats, "connect_failures", 0)),
                "frames_received": int(getattr(stats, "frames_received", 0)),
                "frames_decoded": int(getattr(stats, "frames_decoded", 0)),
                "frames_decode_failed": int(getattr(stats, "frames_decode_failed", 0)),
                "multi_chunk_frames_buffered": int(
                    getattr(stats, "multi_chunk_frames_buffered", 0)
                ),
                "multi_chunk_messages_assembled": int(
                    getattr(stats, "multi_chunk_messages_assembled", 0)
                ),
                "multi_chunk_assemblies_dropped": int(
                    getattr(stats, "multi_chunk_assemblies_dropped", 0)
                ),
                "multi_chunk_drop_reasons": dict(
                    getattr(stats, "multi_chunk_drop_reasons", {})
                ),
                "multi_chunk_expired_by_cmd": dict(
                    getattr(stats, "multi_chunk_expired_by_cmd", {})
                ),
                "multi_chunk_owner_rejected_by_cmd": dict(
                    getattr(stats, "multi_chunk_owner_rejected_by_cmd", {})
                ),
                "multi_chunk_final_incomplete_by_cmd": dict(
                    getattr(stats, "multi_chunk_final_incomplete_by_cmd", {})
                ),
                "last_multi_chunk_final_incomplete_by_cmd": dict(
                    getattr(stats, "last_multi_chunk_final_incomplete_by_cmd", {})
                ),
                "notify_frames_dropped": int(
                    getattr(stats, "notify_frames_dropped", 0)
                ),
                "notify_queue_depth": int(getattr(stats, "notify_queue_depth", 0)),
                "notify_queue_high_watermark": int(
                    getattr(stats, "notify_queue_high_watermark", 0)
                ),
                "notify_queue_oldest_age_sec": float(
                    getattr(stats, "notify_queue_oldest_age_sec", 0.0)
                ),
                "acks_received": int(getattr(stats, "acks_received", 0)),
                "acks_timed_out": int(getattr(stats, "acks_timed_out", 0)),
                "last_error": getattr(stats, "last_error", None),
                "last_decode_error": getattr(stats, "last_decode_error", None),
                "last_sink_error": getattr(stats, "last_sink_error", None),
                "last_connect_at": (
                    last_connect_at.isoformat()
                    if isinstance(last_connect_at, datetime)
                    else None
                ),
                "last_disconnect_at": (
                    last_disconnect_at.isoformat()
                    if isinstance(last_disconnect_at, datetime)
                    else None
                ),
                "last_ack_at": (
                    last_ack_at.isoformat()
                    if isinstance(last_ack_at, datetime)
                    else None
                ),
                "mtu": (
                    self._ble_listener.mtu_for_device(device_id)
                    if self._ble_listener is not None
                    else None
                ),
                # Per-cmd unrouted counter so the maintainer sees what
                # BLE telemetry currently flows past without being
                # merged into coordinator.data. Cmd 120 (system /
                # per-device / CT lifetime) is the most common entry.
                "unrouted_frames_by_cmd": dict(
                    getattr(stats, "unrouted_frames_by_cmd", {}),
                ),
            }
            if last_frame is not None:
                entry["last_frame"] = {
                    "received_at": last_frame.received_at.isoformat(),
                    "raw_hex": last_frame.raw_bytes.hex(),
                    "raw_len": len(last_frame.raw_bytes),
                    "decode_error": last_frame.decode_error,
                    "parsed": (
                        {
                            "frame_index": last_frame.parsed.frame_index,
                            "chunk_count": last_frame.parsed.chunk_count,
                            "flags": last_frame.parsed.flags,
                            "cmd": last_frame.parsed.cmd,
                            "body_len": len(last_frame.parsed.body),
                            "body_preview": last_frame.parsed.body[:240].decode(
                                "utf-8",
                                errors="replace",
                            ),
                            "trailer_hex": last_frame.parsed.trailer.hex(),
                        }
                        if last_frame.parsed is not None
                        else None
                    ),
                }
            snapshot[device_id] = entry
        return snapshot

    def http_api_observations(self) -> dict[str, Any]:
        """Return a JSON-friendly snapshot of the HTTP API + Cloud MQTT counters.

        Used by the HTTP API diagnostic sensor. Merges the API transport
        counters with the Cloud MQTT push-client diagnostics so the sensor
        gives a single view of the cloud path health.
        """
        api_snap = self.api.diagnostics_snapshot()
        mqtt_snap = self.mqtt_diagnostics_snapshot()
        return {
            "connected": mqtt_snap.get("connected", False),
            "requests_total": api_snap.get("requests_total", 0),
            "requests_failed": api_snap.get("requests_failed", 0),
            "timeouts_total": api_snap.get("timeouts_total", 0),
            "auth_retries": api_snap.get("auth_retries", 0),
            "mqtt_messages_seen": mqtt_snap.get("messages_seen", 0),
            "mqtt_messages_dropped": mqtt_snap.get("messages_dropped", 0),
            "mqtt_birth_publishes": mqtt_snap.get("birth_publishes", 0),
            "mqtt_birth_publish_failed": mqtt_snap.get("birth_publish_failed", 0),
            "mqtt_last_birth_at": mqtt_snap.get("last_birth_at"),
            "last_error": mqtt_snap.get("last_error"),
            "connect_attempts": mqtt_snap.get("connect_attempts", 0),
            "consecutive_auth_failures": mqtt_snap.get("consecutive_auth_failures", 0),
        }

    def cloud_mqtt_observations(self) -> dict[str, Any]:
        """Return a JSON-friendly snapshot of the Cloud MQTT push client.

        Used by the Cloud MQTT diagnostic sensor. Enriches the raw
        ``diagnostics_snapshot`` with coordinator-level MQTT context.
        """
        snap = self.mqtt_diagnostics_snapshot()
        return {
            "connected": snap.get("connected", False),
            "messages_seen": snap.get("messages_seen", 0),
            "messages_dropped": snap.get("messages_dropped", 0),
            "pending_message_tasks": snap.get("pending_message_tasks", 0),
            "max_pending_message_tasks": snap.get("max_pending_message_tasks"),
            "message_queue_unbounded": snap.get("message_queue_unbounded", False),
            "message_queue_depth": snap.get("message_queue_depth", 0),
            "message_consumer_running": snap.get("message_consumer_running", False),
            "messages_delivered": snap.get("messages_delivered", 0),
            "message_handler_errors": snap.get("message_handler_errors", 0),
            "birth_publishes": snap.get("birth_publishes", 0),
            "birth_publish_failed": snap.get("birth_publish_failed", 0),
            "last_birth_at": snap.get("last_birth_at"),
            "last_connect_at": snap.get("last_connect_at"),
            "last_disconnect_at": snap.get("last_disconnect_at"),
            "last_message_at": snap.get("last_message_at"),
            "last_error": snap.get("last_error"),
            "connect_attempts": snap.get("connect_attempts", 0),
            "consecutive_auth_failures": snap.get("consecutive_auth_failures", 0),
            "topic_count": snap.get("topic_count", 0),
            "tls_custom_ca_loaded": snap.get("tls_custom_ca_loaded", False),
            "library": snap.get("library"),
        }

    def local_mqtt_observations(self) -> dict[str, Any]:
        """Return a JSON-friendly snapshot of the direct Local MQTT bridge."""
        client = self._local_mqtt_client
        snap = (
            client.diagnostics_snapshot()
            if isinstance(client, JackeryLocalMqttClient)
            else {}
        )
        any_traffic_ids: set[str] = getattr(
            self,
            "_local_mqtt_any_traffic_observed_ids",
            set(),
        )
        head_traffic_ids: set[str] = getattr(
            self,
            "_local_mqtt_head_traffic_observed_ids",
            getattr(self, "_local_mqtt_device_traffic_observed_ids", set()),
        )
        lifetime_traffic_ids: set[str] = getattr(
            self,
            "_local_mqtt_lifetime_traffic_observed_ids",
            set(),
        )
        return {
            "enabled": bool(snap.get("enabled", False)),
            "connected": snap.get("connected", False),
            "broker_connected": snap.get("broker_connected", False),
            "subscribed": snap.get("subscribed", False),
            "started": snap.get("started", False),
            "subscription_filter_count": snap.get("subscription_filter_count", 0),
            "topics_seen_count": snap.get("topics_seen_count", 0),
            "topics_seen_truncated": snap.get("topics_seen_truncated", False),
            "device_traffic_observed": bool(any_traffic_ids),
            "head_device_traffic_observed": bool(head_traffic_ids),
            "lifetime_traffic_observed": bool(lifetime_traffic_ids),
            "device_traffic_observed_count": len(any_traffic_ids),
            "head_device_traffic_observed_count": len(head_traffic_ids),
            "lifetime_traffic_observed_count": len(lifetime_traffic_ids),
            "messages_received": snap.get("messages_received", 0),
            # Non-telemetry broker traffic is counted separately as filtered.
            # Drops therefore mean no sink, an explicit coordinator rejection,
            # an oversized payload, or a sink exception.
            "messages_dropped": snap.get("messages_dropped", 0),
            "messages_forwarded": snap.get("messages_forwarded", 0),
            "messages_filtered": snap.get("messages_filtered", 0),
            "messages_rejected_by_sink": snap.get("messages_rejected_by_sink", 0),
            "rejection_reason_counts": dict(
                getattr(self, "_local_mqtt_rejection_reasons", {})
            ),
            "last_rejection_reason": getattr(
                self,
                "_local_mqtt_last_rejection_reason",
                None,
            ),
            "messages_oversized": snap.get("messages_oversized", 0),
            "sink_errors": snap.get("sink_errors", 0),
            "last_sink_error": snap.get("last_sink_error"),
            "last_connect_at": snap.get("last_connect_at"),
            "last_disconnect_at": snap.get("last_disconnect_at"),
            "last_message_at": snap.get("last_message_at"),
            "last_error": snap.get("last_error"),
            "connect_attempts": snap.get("connect_attempts", 0),
            "local_mqtt_active": self._local_mqtt_is_active(),
            "library": snap.get("library"),
        }

    def _local_mqtt_is_active(self, now_monotonic: float | None = None) -> bool:
        """Return whether Local MQTT has delivered a recent telemetry frame.

        This is message-freshness telemetry only. It never controls HTTP,
        Cloud MQTT, or BLE lifecycle decisions.
        """
        now = time.monotonic() if now_monotonic is None else now_monotonic
        last_message = safe_float(
            getattr(self, "_local_mqtt_last_message_monotonic", float("-inf")),
        )
        if last_message is None:
            return False
        return now - last_message <= MQTT_LIVE_THRESHOLD_SEC

    def _ble_backoff_for_device(self, device_id: str) -> BleConnectBackoff:
        """Return the Coordinator-owned BLE connect backoff for one device."""
        backoff = self._ble_connect_backoff.get(device_id)
        if backoff is None:
            backoff = BleConnectBackoff()
            self._ble_connect_backoff[device_id] = backoff
        return backoff

    def _ble_connect_backoff_remaining(self, device_id: str, now: float) -> float:
        """Return remaining BLE connect backoff seconds for a device."""
        return self._ble_backoff_for_device(device_id).seconds_until_allowed(now)

    def _ble_note_connect_failure(self, device_id: str, now: float) -> float:
        """Record a BLE connect failure and return the next retry delay."""
        return self._ble_backoff_for_device(device_id).record_failure(now)

    def _ble_note_connect_success(self, device_id: str) -> None:
        """Clear BLE connect backoff after a successful device session."""
        self._ble_backoff_for_device(device_id).record_success()

    async def _async_ingest_ble_observation(
        self,
        device_id: str,
        observation: BleFrameObservation,
    ) -> BleProcessDisposition:
        """Apply and cache only confirmed BLE delivery IDs."""
        delivery_id = observation.delivery_id
        if delivery_id is not None and delivery_id in self._ble_delivery_results:
            return self._ble_delivery_results[delivery_id]

        # The decoder below contains no suspension point, so mutation plus this
        # commit is atomic with respect to event-loop cancellation. A retried
        # transport delivery therefore observes the committed result.
        result_or_awaitable = self._async_ingest_ble_observation_once(
            device_id,
            observation,
        )
        result = (
            await result_or_awaitable
            if inspect.isawaitable(result_or_awaitable)
            else result_or_awaitable
        )
        if delivery_id is not None and result is BleProcessDisposition.CONFIRMED:
            if len(self._ble_delivery_result_order) >= _BLE_DELIVERY_RESULT_CACHE_SIZE:
                oldest = self._ble_delivery_result_order.popleft()
                self._ble_delivery_results.pop(oldest, None)
            self._ble_delivery_result_order.append(delivery_id)
            self._ble_delivery_results[delivery_id] = result
        return result

    @staticmethod
    def _decode_ble_payload(
        device_id: str,
        observation: BleFrameObservation,
    ) -> dict[str, Any] | None:
        """Decode one BLE JSON body and remove its transport command field."""
        parsed = observation.parsed
        if observation.is_fragment or parsed is None or not parsed.body:
            return None
        try:
            decoded = json.loads(parsed.body.decode("utf-8"))
        except PAYLOAD_PARSE_ERRORS as err:
            _LOGGER.debug(
                "Jackery BLE %s: body is not JSON (cmd=%d, %d bytes): %s",
                device_id,
                parsed.cmd,
                len(parsed.body),
                err,
            )
            return None
        if not isinstance(decoded, dict):
            _LOGGER.debug(
                "Jackery BLE %s: body decoded to %s, expected dict",
                device_id,
                type(decoded).__name__,
            )
            return None
        payload = {key: value for key, value in decoded.items() if key != FIELD_CMD}
        return payload or None

    @staticmethod
    def _message_type_for_payload(payload: Mapping[str, Any]) -> str | None:
        """Return a non-empty App message type."""
        value = payload.get(FIELD_MESSAGE_TYPE)
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _is_combine_data_message(
        message_type: str | None,
        action_id: int | None,
        cmd: int | None,
    ) -> bool:
        """Return whether a frame carries CombineData properties."""
        return (
            message_type
            in {
                MQTT_MESSAGE_QUERY_COMBINE_DATA,
                MQTT_MESSAGE_UPLOAD_COMBINE_DATA,
                MQTT_MESSAGE_UPLOAD_INCREMENTAL_COMBINE_DATA,
                MQTT_MESSAGE_CONTROL_COMBINE,
            }
            or action_id in MQTT_ACTION_IDS_COMBINE
            or cmd in {MQTT_CMD_QUERY_COMBINE_DATA, MQTT_CMD_CONTROL_COMBINE}
        )

    def _ble_config_payload_update(
        self,
        device_id: str,
        current: dict[str, Any],
        payload: dict[str, Any],
        cmd: int,
        action_id: int,
    ) -> dict[str, Any] | None:
        """Return the first matching BLE config-family update."""
        message_type = self._message_type_for_payload(payload)
        classified = {**payload, FIELD_CMD: cmd}
        # Telemetry notifications reuse header numbers that also name App actions.
        # Their command and body, not that header alone, identify the route.
        route_action_id = (
            None
            if cmd
            in {
                MQTT_CMD_QUERY_DEVICE_PROPERTY,
                MQTT_CMD_DEVICE_PROPERTY_CHANGE,
                MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
                MQTT_CMD_CONTROL_SUB_DEVICE,
                MQTT_CMD_QUERY_COMBINE_DATA,
                MQTT_CMD_CONTROL_COMBINE,
            }
            else action_id
        )
        update: dict[str, Any] | None = None
        if is_alarm_message(message_type, route_action_id, classified):
            update = {
                PAYLOAD_DEVICE_ALERT: merge_live_properties(
                    current.get(PAYLOAD_DEVICE_ALERT) or {}, payload
                )
            }
        elif is_third_party_mqtt_config_message(
            message_type,
            route_action_id,
            classified,
        ):
            update = {
                PAYLOAD_THIRD_PARTY_MQTT_CONFIG: (
                    self._store_third_party_mqtt_config_body(
                        device_id,
                        payload,
                        action_id,
                    )
                )
            }
        elif is_wifi_config_message(message_type, route_action_id, classified):
            update = {PAYLOAD_WIFI_CONFIG: payload}
        elif is_wifi_list_message(route_action_id, classified):
            update = {PAYLOAD_WIFI_LIST: payload}
        elif is_time_zone_config_message(route_action_id, classified):
            update = {PAYLOAD_TIMEZONE_CONFIG: payload}
            timezone = payload.get(FIELD_TIMEZONE)
            if timezone is not None:
                system = dict(current.get(PAYLOAD_SYSTEM) or {})
                system[FIELD_TIMEZONE] = timezone
                update[PAYLOAD_SYSTEM] = system
                self._patch_device_index_system_meta(
                    device_id,
                    {FIELD_TIMEZONE: timezone},
                )
        elif is_grid_standard_sync_message(route_action_id, classified):
            update = {}
            value = payload.get(FIELD_GRID_STANDARD)
            if value is None:
                value = payload.get(FIELD_SAFETY)
            if value is not None:
                system = dict(current.get(PAYLOAD_SYSTEM) or {})
                system[FIELD_GRID_STANDARD] = str(value)
                update[PAYLOAD_SYSTEM] = system
                self._patch_device_index_system_meta(
                    device_id,
                    {FIELD_GRID_STANDARD: str(value)},
                )
        elif is_mqtt_connect_info_message(route_action_id, classified):
            update = {PAYLOAD_MQTT_CONNECT_INFO: payload}
        elif is_device_ota_version_message(route_action_id, classified):
            ota = dict(current.get(PAYLOAD_OTA) or {})
            ota.update(payload)
            update = {PAYLOAD_OTA: ota}
        return update

    def _ble_app_payload_update(
        self,
        payload: dict[str, Any],
        cmd: int,
        action_id: int,
    ) -> dict[str, Any] | None:
        """Return the first matching BLE app-feature update."""
        message_type = self._message_type_for_payload(payload)
        if (
            message_type
            in {
                MQTT_MESSAGE_UPLOAD_WEATHER_PLAN,
                MQTT_MESSAGE_QUERY_WEATHER_PLAN,
                MQTT_MESSAGE_SEND_WEATHER_ALERT,
                MQTT_MESSAGE_CANCEL_WEATHER_ALERT,
            }
            or cmd == MQTT_CMD_QUERY_WEATHER_PLAN
        ):
            return {PAYLOAD_WEATHER_PLAN: payload}
        if (
            message_type == MQTT_MESSAGE_DOWNLOAD_DEVICE_SCHEDULE
            or cmd == MQTT_CMD_DOWNLOAD_DEVICE_SCHEDULE
        ):
            return {PAYLOAD_TASK_PLAN: payload}
        if message_type in {
            MQTT_MESSAGE_QUERY_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_INSERT_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_UPDATE_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_DELETE_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_QUERY_CURRENT_ELECTRICITY_STRATEGY,
        }:
            return {PAYLOAD_ELECTRICITY_STRATEGY: payload}
        if message_type in {
            MQTT_MESSAGE_TOU_SCHEDULE,
            MQTT_MESSAGE_QUERY_TOU_SCHEDULE,
        }:
            return {PAYLOAD_TOU_SCHEDULE: payload}
        if message_type == MQTT_MESSAGE_SET_BATTERY_BOUNDARY:
            return {PAYLOAD_BATTERY_BOUNDARY: payload}
        return None

    def _apply_ble_subdevice_or_properties(
        self,
        device_id: str,
        observation: BleFrameObservation,
        current: dict[str, Any],
        updated: dict[str, Any],
        payload: dict[str, Any],
    ) -> bool:
        """Apply the final exclusive BLE subdevice or property route."""
        parsed = observation.parsed
        if parsed is None:
            return False
        cmd = parsed.cmd
        action_id = parsed.flags
        message_type = self._message_type_for_payload(payload)
        classified = {**payload, FIELD_CMD: cmd}
        envelope: dict[str, Any] = {}
        if cmd == MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY:
            envelope[FIELD_ACTION_ID] = action_id
        if message_type is not None:
            envelope[FIELD_MESSAGE_TYPE] = message_type
        is_subdevice = self._is_subdevice_payload(
            envelope, classified
        ) or self._is_battery_pack_temperature_frame(
            device_id,
            current,
            classified,
        )
        if (
            is_subdevice
            or cmd == MQTT_CMD_CONTROL_SUB_DEVICE
            or (
                cmd == MQTT_CMD_QUERY_COMBINE_DATA
                and self._is_subdevice_payload(payload, classified)
            )
        ):
            return self._merge_subdevice_data(
                updated,
                payload,
                device_id=device_id,
                source_transport=TransportSource.BLE,
                observed_at=observation.received_at,
            )

        combine_data = self._is_combine_data_message(message_type, action_id, cmd)
        property_payload = self._normalize_live_property_payload(
            payload,
            combine_data=combine_data,
        )
        updated[PAYLOAD_PROPERTIES] = self._merge_main_properties_for_device(
            device_id,
            current.get(PAYLOAD_PROPERTIES) or {},
            property_payload,
            source=TransportSource.BLE,
            observed_at=observation.received_at,
            canonical_live_keys=(
                self._COMBINE_CANONICAL_PROPERTY_KEYS if combine_data else frozenset()
            ),
        )
        return bool(property_payload)

    def _finalize_ble_observation_route(
        self,
        device_id: str,
        observation: BleFrameObservation,
        current: dict[str, Any],
        updated: dict[str, Any],
        touched: bool,
    ) -> BleProcessDisposition:
        """Return the delivery disposition after one atomic BLE route."""
        if not touched:
            if self._ble_listener is not None and observation.parsed is not None:
                cmd = observation.parsed.cmd
                stats = self._ble_listener.stats_for(device_id)
                stats.unrouted_frames_by_cmd[cmd] = (
                    stats.unrouted_frames_by_cmd.get(cmd, 0) + 1
                )
            return BleProcessDisposition.UNROUTED
        if updated == current:
            return BleProcessDisposition.CONFIRMED
        committed = self._schedule_ble_partial_update(
            device_id,
            updated,
            observed_at=observation.received_at,
        )
        return (
            BleProcessDisposition.CONFIRMED
            if committed
            else BleProcessDisposition.RETRY
        )

    async def _async_ingest_ble_observation_once(
        self,
        device_id: str,
        observation: BleFrameObservation,
    ) -> BleProcessDisposition:
        """Decode and merge one requested or unsolicited BLE frame."""
        payload = self._decode_ble_payload(device_id, observation)
        parsed = observation.parsed
        cmd = parsed.cmd if parsed is not None else None
        self._schedule_payload_debug_event(
            lambda: {
                "kind": TransportSource.BLE.value,
                "topic": f"ble://{device_id}/cmd{cmd}",
                "device_id": device_id,
                "cmd": cmd,
                "body_size": len(parsed.body) if parsed is not None else None,
                "payload": payload,
                "payload_chart_series_debug": chart_series_debug(payload),
                "decode_error": observation.decode_error,
                "raw_hex": observation.raw_bytes.hex(),
                "received_at": observation.received_at.isoformat(),
                "session_generation": observation.session_generation,
                "notify_sequence": observation.notify_sequence,
            },
        )
        if payload is None:
            return BleProcessDisposition.INVALID
        assert parsed is not None
        assert cmd is not None
        action_id = parsed.flags

        current_device = self._ble_partial_update_base(device_id)
        if not isinstance(current_device, dict):
            # The GATT session is already bound to a cached identity. A frame
            # for an identity absent from both cache and committed state is
            # rejected rather than attributed to another device.
            return BleProcessDisposition.RETRY
        updated = dict(current_device)
        route_update = self._ble_config_payload_update(
            device_id,
            current_device,
            payload,
            cmd,
            action_id,
        )
        if route_update is None:
            route_update = self._ble_app_payload_update(payload, cmd, action_id)
        if route_update is None:
            touched = self._apply_ble_subdevice_or_properties(
                device_id,
                observation,
                current_device,
                updated,
                payload,
            )
        else:
            updated.update(route_update)
            touched = True

        return self._finalize_ble_observation_route(
            device_id,
            observation,
            current_device,
            updated,
            touched,
        )

    async def async_start_ble_transport(self) -> None:
        """Start the optional BLE listener if the config-entry option is set.

        Safe to call repeatedly; only the first call attaches a listener.
        Failures are logged at WARNING and don't propagate — BLE is an
        opt-in diagnostic channel and must not break cloud setup.
        """
        async with self._ble_start_lock:
            if self._ble_listener is not None or self._shutdown_started:
                return
            if not config_entry_bool_option(
                self.entry,
                CONF_ENABLE_BLE_TRANSPORT,
                DEFAULT_ENABLE_BLE_TRANSPORT,
            ):
                return

            async def _sink(
                device_id: str,
                observation: BleFrameObservation,
            ) -> BleProcessDisposition:
                """Route every requested or unsolicited frame through shared ingest."""
                return await self._async_ingest_ble_observation(device_id, observation)

            try:
                ble_transport_module = await self.hass.async_add_executor_job(
                    importlib.import_module,
                    f"{__package__}.client.ble_transport",
                )
                listener_class = cast(  # ty: ignore[redundant-cast]
                    "Any", ble_transport_module
                ).JackeryBleListener
            except (AttributeError, ImportError) as err:
                _LOGGER.warning(
                    "Jackery BLE transport is unavailable; retrying independently: %s",
                    err,
                )
                self._schedule_ble_start_retry()
                return

            # The executor import is a suspension point.  Shutdown raises its
            # fence before waiting for this same start lock, so do not create or
            # start a transport after that fence.
            if bool(getattr(self, "_shutdown_started", False)):
                return

            listener = listener_class(
                self.hass,
                _sink,
                key_resolver=self.device_bluetooth_key,
                ble_address_resolver=self._ble_address_for_device,
                connect_backoff_remaining=self._ble_connect_backoff_remaining,
                connect_backoff_note_failure=self._ble_note_connect_failure,
                connect_backoff_note_success=self._ble_note_connect_success,
                serial_resolver=self.device_id_for_ble_serial,
                config_entry=self.entry,
            )
            try:
                await listener.async_start(list(self._device_index.keys()))
            except BACKGROUND_TASK_ERRORS as err:
                cleanup_failed = False
                try:
                    await listener.async_stop()
                except Exception as stop_err:  # ruff: ignore[catch-exception-or-base-exception]
                    cleanup_failed = True
                    _LOGGER.warning(
                        "Jackery: BLE listener stop after start failure "
                        "also failed: %s",
                        stop_err,
                    )
                _LOGGER.warning(
                    "Jackery BLE listener failed to start; retrying independently: %s",
                    err,
                )
                if cleanup_failed:
                    # A partial start may already own callbacks, clients or
                    # accepted FIFO work. Retain that exact object so bounded
                    # Layer-5 cleanup retries it before any replacement exists.
                    self._ble_listener = listener
                elif not bool(getattr(self, "_shutdown_started", False)):
                    self._schedule_ble_start_retry()
                return
            if bool(getattr(self, "_shutdown_started", False)):
                # Startup crossed the shutdown fence while suspended. Publish
                # the local listener only into the coordinator's stop ownership;
                # shutdown is waiting on this lock and will drain it through the
                # bounded, retryable Layer-5 stop path before reporting success.
                self._ble_listener = listener
                return
            self._ble_listener = listener
            _LOGGER.info(
                "Jackery BLE listener attached for %d device(s)",
                len(self._device_index),
            )

    def _schedule_ble_start_retry(self) -> asyncio.Task[Any] | None:
        """Keep retrying BLE listener startup without involving other transports."""

        async def _retry() -> None:
            delay = BLE_CONNECT_BACKOFF_INITIAL_SEC
            while (
                not self._shutdown_started
                and self._ble_listener is None
                and config_entry_bool_option(
                    self.entry,
                    CONF_ENABLE_BLE_TRANSPORT,
                    DEFAULT_ENABLE_BLE_TRANSPORT,
                )
            ):
                await asyncio.sleep(delay)
                await self.async_start_ble_transport()
                delay = min(delay * 2, BLE_CONNECT_BACKOFF_MAX_SEC)

        return self._schedule_background_once(
            "ble_start_retry",
            _retry,
            name=f"{DOMAIN}_ble_start_retry",
        )

    async def async_reconcile_ble_transport(self) -> None:
        """Restart only BLE after its option changes, leaving HTTP untouched."""
        if self._shutdown_started:
            return
        listener = self._ble_listener
        if listener is not None:
            try:
                async with asyncio.timeout(_BACKGROUND_TASK_STOP_TIMEOUT_SEC):
                    await listener.async_stop()
            except TimeoutError:
                _LOGGER.warning(
                    "Jackery BLE option reconfiguration exceeded %.1fs; "
                    "HTTP remains active",
                    _BACKGROUND_TASK_STOP_TIMEOUT_SEC,
                )
                return
            except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]  # Optional BLE failures stay isolated from HTTP.
                _LOGGER.warning(
                    "Jackery BLE option reconfiguration failed; HTTP remains "
                    "active: %s",
                    err,
                )
                return
            if self._ble_listener is listener:
                self._ble_listener = None
        await self.async_start_ble_transport()

    def _ble_address_for_device(self, device_id: str) -> str | None:
        """Best-effort lookup of the BLE MAC for a Jackery device id.

        BLE addresses are learnt at advertisement time (the listener stores
        ``serial → MAC`` in its own state). The coordinator does not cache
        the MAC because it can change between adapter resets; the listener's
        in-memory map is the source of truth.
        """
        if self._ble_listener is None:
            return None
        return cast("str | None", self._ble_listener.address_for_device_id(device_id))

    def device_id_for_ble_serial(self, ble_serial: str) -> str | None:
        """Map a BLE-broadcast serial to its Jackery device id.

        The HTTP ``/v1/device/system/list`` response uses a longer
        serial form than the BLE manufacturer-data field. Example from a
        SolarVault 3 Pro Max captured 2026-05-16:

            HTTP  deviceSn: ``HR2C04000280HH3``  (15 chars, ``H`` prefix)
            BLE   adv data: ``R2C04000280HH3``   (14 chars, no prefix)

        The mapping is therefore "BLE serial is a suffix of HTTP serial".
        We accept exact match too in case future firmware aligns them, and
        we case-fold both sides because Jackery is inconsistent.
        """
        if not ble_serial:
            return None
        target = ble_serial.strip().upper()
        matches: list[str] = []
        for device_id, idx in self._device_index.items():
            device_meta = idx.get(PAYLOAD_DEVICE_META) or {}
            http_sn = (
                str(
                    device_meta.get(FIELD_DEVICE_SN)
                    or device_meta.get(FIELD_DEV_SN)
                    or "",
                )
                .strip()
                .upper()
            )
            if not http_sn:
                continue
            if http_sn == target or http_sn.endswith(target):
                matches.append(device_id)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            _LOGGER.warning(
                "Jackery BLE advertisement matched multiple cached devices; "
                "rejecting the ambiguous identity",
            )
        return None

    def async_start_statistics_imports(self) -> None:
        """Allow recorder-statistics imports after sensor entities exist."""
        self._statistics_import_ready = True
        if self._statistics_http_unsub is None:
            self._statistics_http_unsub = async_track_time_interval(
                self.hass,
                self._async_poll_http_statistics,
                min(self._configured_update_interval, timedelta(seconds=30)),
            )
        if self.data:
            self._schedule_statistics_import(self.data)
            self._schedule_background_once(
                "http_statistics_tick",
                lambda: self._async_poll_http_statistics(dt_util.utcnow()),
                name=f"{DOMAIN}_http_statistics_tick",
            )

    async def _async_poll_http_statistics(self, _now: datetime) -> None:
        """Refresh HTTP statistics on their own timer, even after a property failure."""
        if self._shutdown_started:
            return
        snapshot = self.data or {}
        today = self._local_today()
        system_ids: set[str] = set()
        refreshers: list[Callable[[], Awaitable[_CachePayload]]] = []
        for dev_id, idx in self._device_index.items():
            payload = snapshot.get(dev_id) or {}
            sys_id = str(idx[FIELD_SYSTEM_ID]) if idx.get(FIELD_SYSTEM_ID) else None
            device = payload.get(PAYLOAD_DEVICE) or {}
            device_meta = idx.get(PAYLOAD_DEVICE_META) or {}
            dev_sn = device.get(FIELD_DEVICE_SN) or device_meta.get(FIELD_DEVICE_SN)
            if sys_id and self._system_slow_cache_refresh_due(sys_id):
                system_ids.add(sys_id)
            if self._device_slow_cache_refresh_due(
                dev_id, device_sn=dev_sn, system_id=sys_id
            ):
                refreshers.append(
                    partial(
                        self._fetch_device_extras,
                        _DeviceExtrasContext(
                            device_id=dev_id,
                            device_sn=dev_sn,
                            system_id=sys_id,
                            ct_device_id=self._smart_meter_accessory_device_id(idx),
                            today=today,
                            stale_ok=False,
                        ),
                    )
                )
        historical_month_refreshers: list[Callable[[], Awaitable[_CachePayload]]] = []
        for sys_id in system_ids:
            await self._fetch_system(
                sys_id,
                today=today,
                system_cache={},
                historical_month_refreshers=historical_month_refreshers,
                stale_ok=True,
            )
        refreshers.extend(historical_month_refreshers)
        if system_ids or refreshers:
            self._launch_background_slow_refresh(
                system_ids,
                self._async_get_with_ttl,
                device_refreshers=refreshers,
            )
        if snapshot:
            self._schedule_statistics_import(snapshot)

    async def _async_ensure_mqtt(
        self,
        *,
        force: bool = False,
        wait_connected: bool = False,
    ) -> None:
        """Ensure MQTT is connected with credentials from current login session."""
        mqtt = self._mqtt
        if mqtt is None:
            return

        current_fp = self.api.mqtt_fingerprint
        if self._mqtt_mgr.should_skip_reconnect(mqtt, current_fp, force=force):
            return

        # Cache-only: MQTT is a data-transport layer and must NEVER trigger
        # login/reauth (owner invariant 2026-07-05). It consumes the session
        # the HTTP/API login cached; when none is present yet, back off and
        # let the HTTP path acquire it — do NOT escalate to reauth.
        creds = self.api.get_cached_mqtt_credentials()
        if creds is None:
            _LOGGER.debug(
                "Jackery MQTT: no cached credentials yet; deferring connect to "
                "the HTTP login path",
            )
            return

        if not self._mqtt_mgr.generated_mac_warning_logged and str(
            self.api.mqtt_mac_id_source,
        ).startswith("generated"):
            _LOGGER.debug(
                "Jackery MQTT uses internally generated macId (%s)",
                self.api.mqtt_mac_id_source,
            )
            self._mqtt_mgr.generated_mac_warning_logged = True

        fingerprint = self.api.mqtt_fingerprint
        if (
            self._mqtt_mgr.fingerprint is not None
            and fingerprint != self._mqtt_mgr.fingerprint
        ):
            _LOGGER.info("Jackery MQTT: credential session changed, reconnecting")

        # A concurrent unload/reload may replace the MQTT runtime while we
        # awaited credentials. Bail out quietly instead of touching a stale
        # handle that might already be stopped.
        if self._mqtt is not mqtt:
            return

        self._mqtt_mgr.record_connect_attempt()
        await mqtt.async_start(
            client_id=creds[MQTT_CREDENTIAL_CLIENT_ID],
            username=creds[MQTT_CREDENTIAL_USERNAME],
            password=creds[MQTT_CREDENTIAL_PASSWORD],
            user_id=creds[MQTT_CREDENTIAL_USER_ID],
            wait_connected=False,
        )
        if self._mqtt is not mqtt:
            return
        if not wait_connected:
            # ``async_start`` returns immediately when its active session has
            # exactly these credentials. Only that client-verified no-op may
            # repair manager state after a delayed/cancelled connect callback.
            if mqtt.is_connected:
                self._mqtt_mgr.record_connect_success(mqtt, fingerprint)
            return
        if wait_connected:
            try:
                await mqtt.async_wait_until_connected(timeout_sec=30.0)
            except RuntimeError as err:
                mqtt_last_error = mqtt.diagnostics.get("last_error")
                if self._is_mqtt_auth_failure(err) or self._is_mqtt_auth_failure(
                    mqtt_last_error,
                ):
                    streak = mqtt.consecutive_auth_failures
                    self._pause_mqtt_after_auth_failure(
                        mqtt_last_error or err,
                        streak=streak,
                    )
                    raise
                _LOGGER.debug(
                    "Jackery MQTT connect check did not complete "
                    "(TLS chain+hostname verified when the broker accepted TCP; "
                    "strict AKID check suppressed if supported): %s",
                    err,
                )
                self._mqtt_mgr.handle_connect_error(mqtt, mqtt_last_error or err)
                raise
        self._mqtt_mgr.record_connect_success(mqtt, fingerprint)

    def _mqtt_route_context(
        self,
        topic: str,
        payload: dict[str, Any],
        source: TransportSource,
    ) -> _MqttRouteContext | None:
        """Normalize one MQTT envelope without discarding its original payload."""
        device_id = (
            self._resolve_device_id_from_mqtt(
                payload, allow_single_device_fallback=False
            )
            if source is TransportSource.LOCAL_MQTT
            else self._resolve_device_id_from_mqtt(payload)
        )
        if not device_id:
            return None
        current = self._transport_partial_update_base(device_id)
        if current is None:
            return None
        body = payload.get(FIELD_BODY)
        if not isinstance(body, dict):
            alternate = payload.get(FIELD_DATA)
            body = alternate if isinstance(alternate, dict) else {}
        message_type = self._message_type_for_payload(payload)
        local_report_type = (
            first_nonblank_int(payload.get("type"))
            if source is TransportSource.LOCAL_MQTT
            else None
        )
        action_id = first_nonblank_int(payload.get(FIELD_ACTION_ID))
        if source is TransportSource.CLOUD_MQTT and action_id is not None:
            self._synchronize_mqtt_session_generation()
            self._mqtt_session_actions_seen.add((device_id, action_id))
        cmd = first_nonblank_int(body.get(FIELD_CMD))
        classified = body if cmd is None else {**body, FIELD_CMD: cmd}
        is_subdevice = self._is_subdevice_payload(
            payload, classified
        ) or self._is_battery_pack_temperature_frame(
            device_id,
            current,
            classified,
        )
        is_alarm = is_alarm_message(message_type, action_id, classified)
        return _MqttRouteContext(
            device_id=device_id,
            topic=topic,
            payload=payload,
            body=body,
            current=current,
            source=source,
            observed_at=mqtt_payload_observed_at(
                payload, self.record_timestamp_skew_rejection
            ),
            message_type=message_type,
            local_report_type=local_report_type,
            action_id=action_id,
            cmd=cmd,
            classified_body=classified,
            is_subdevice=is_subdevice,
            is_alarm=is_alarm,
            combine_data=self._is_combine_data_message(
                message_type,
                action_id,
                cmd,
            ),
        )

    @staticmethod
    def _mqtt_is_config_message(context: _MqttRouteContext) -> bool:
        """Return whether a frame belongs to a non-property config family."""
        return (
            is_wifi_config_message(
                context.message_type,
                context.action_id,
                context.classified_body,
            )
            or is_wifi_list_message(context.action_id, context.classified_body)
            or is_time_zone_config_message(
                context.action_id,
                context.classified_body,
            )
            or is_grid_standard_sync_message(
                context.action_id,
                context.classified_body,
            )
            or is_mqtt_connect_info_message(
                context.action_id,
                context.classified_body,
            )
            or is_device_ota_version_message(
                context.action_id,
                context.classified_body,
            )
            or is_third_party_mqtt_config_message(
                context.message_type,
                context.action_id,
                context.classified_body,
            )
        )

    def _mqtt_device_topic_update(
        self,
        context: _MqttRouteContext,
    ) -> tuple[dict[str, Any], bool]:
        """Build the exclusive /device or /config topic update."""
        update, touched = self._mqtt_device_config_update(context)
        if (
            context.body
            and not touched
            and not context.is_alarm
            and not context.is_subdevice
        ):
            property_body = self._normalize_live_property_payload(
                context.body,
                combine_data=context.combine_data,
            )
            update[PAYLOAD_PROPERTIES] = self._merge_main_properties_for_device(
                context.device_id,
                context.current.get(PAYLOAD_PROPERTIES) or {},
                property_body,
                source=context.source,
                observed_at=context.observed_at,
                canonical_live_keys=(
                    self._COMBINE_CANONICAL_PROPERTY_KEYS
                    if context.combine_data
                    else frozenset()
                ),
            )
            touched = bool(property_body)

        serial = context.payload.get(FIELD_DEVICE_SN)
        if serial and not context.is_subdevice:
            metadata = dict(context.current.get(PAYLOAD_DEVICE) or {})
            if metadata.get(FIELD_DEVICE_SN) != serial:
                metadata[FIELD_DEVICE_SN] = serial
                update[PAYLOAD_DEVICE] = metadata
                touched = True
        return update, touched

    def _mqtt_device_config_update(
        self,
        context: _MqttRouteContext,
    ) -> tuple[dict[str, Any], bool]:
        """Build the first matching MQTT config-family update."""
        body = context.body
        update: dict[str, Any] = {}
        touched = bool(body)
        if not body:
            return update, False
        if is_wifi_config_message(
            context.message_type,
            context.action_id,
            context.classified_body,
        ):
            update[PAYLOAD_WIFI_CONFIG] = body
        elif is_wifi_list_message(
            context.action_id,
            context.classified_body,
        ):
            update[PAYLOAD_WIFI_LIST] = body
        elif is_time_zone_config_message(
            context.action_id,
            context.classified_body,
        ):
            update[PAYLOAD_TIMEZONE_CONFIG] = body
            timezone = body.get(FIELD_TIMEZONE)
            if timezone is not None:
                system = dict(context.current.get(PAYLOAD_SYSTEM) or {})
                system[FIELD_TIMEZONE] = timezone
                update[PAYLOAD_SYSTEM] = system
                self._patch_device_index_system_meta(
                    context.device_id,
                    {FIELD_TIMEZONE: timezone},
                )
        elif is_grid_standard_sync_message(
            context.action_id,
            context.classified_body,
        ):
            value = body.get(FIELD_GRID_STANDARD)
            if value is None:
                value = body.get(FIELD_SAFETY)
            if value is not None:
                system = dict(context.current.get(PAYLOAD_SYSTEM) or {})
                system[FIELD_GRID_STANDARD] = str(value)
                update[PAYLOAD_SYSTEM] = system
                self._patch_device_index_system_meta(
                    context.device_id,
                    {FIELD_GRID_STANDARD: str(value)},
                )
        elif is_mqtt_connect_info_message(
            context.action_id,
            context.classified_body,
        ):
            update[PAYLOAD_MQTT_CONNECT_INFO] = body
        elif is_device_ota_version_message(
            context.action_id,
            context.classified_body,
        ):
            ota = dict(context.current.get(PAYLOAD_OTA) or {})
            ota.update(body)
            update[PAYLOAD_OTA] = ota
        elif is_third_party_mqtt_config_message(
            context.message_type,
            context.action_id,
            context.classified_body,
        ):
            update[PAYLOAD_THIRD_PARTY_MQTT_CONFIG] = (
                self._store_third_party_mqtt_config_body(
                    context.device_id,
                    body,
                    context.action_id,
                )
            )
        else:
            touched = False
        return update, touched

    def _apply_mqtt_topic_route(
        self,
        context: _MqttRouteContext,
        updated: dict[str, Any],
    ) -> bool:
        """Apply the topic-scoped route while preserving exclusive topic order."""
        touched = False
        if context.topic.endswith(("/device", "/config")):
            route_update, touched = self._mqtt_device_topic_update(context)
            updated.update(route_update)
        elif context.topic.endswith("/alert"):
            updated[PAYLOAD_DEVICE_ALERT] = merge_live_properties(
                context.current.get(PAYLOAD_DEVICE_ALERT) or {},
                context.body or context.payload,
            )
            touched = True
        elif context.topic.endswith("/notice"):
            updated[PAYLOAD_NOTICE] = context.payload
            touched = True
        return touched

    @staticmethod
    def _apply_mqtt_app_shadow_updates(
        context: _MqttRouteContext,
        updated: dict[str, Any],
    ) -> bool:
        """Apply every matching cumulative App shadow family."""
        value = context.body or context.payload
        touched = False
        if context.is_alarm or (
            not context.is_subdevice
            and any(key in value for key in (FIELD_ALARM_ID, FIELD_SYS_ALERT_COUNT))
        ):
            updated[PAYLOAD_DEVICE_ALERT] = merge_live_properties(
                context.current.get(PAYLOAD_DEVICE_ALERT) or {}, value
            )
            touched = True
        if (
            context.message_type
            in {
                MQTT_MESSAGE_UPLOAD_WEATHER_PLAN,
                MQTT_MESSAGE_QUERY_WEATHER_PLAN,
                MQTT_MESSAGE_SEND_WEATHER_ALERT,
                MQTT_MESSAGE_CANCEL_WEATHER_ALERT,
            }
            or context.cmd == MQTT_CMD_QUERY_WEATHER_PLAN
            or context.action_id
            in {
                ACTION_ID_QUERY_WEATHER_PLAN,
                ACTION_ID_STORM_MINUTES,
                ACTION_ID_DELETE_STORM_ALERT,
                ACTION_ID_STORM_WARNING,
            }
        ):
            updated[PAYLOAD_WEATHER_PLAN] = value
            touched = True
        if (
            context.message_type == MQTT_MESSAGE_DOWNLOAD_DEVICE_SCHEDULE
            or context.action_id in MQTT_ACTION_IDS_SCHEDULE
        ):
            updated[PAYLOAD_TASK_PLAN] = value
            touched = True
        if context.message_type in {
            MQTT_MESSAGE_QUERY_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_INSERT_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_UPDATE_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_DELETE_ELECTRICITY_STRATEGY,
            MQTT_MESSAGE_QUERY_CURRENT_ELECTRICITY_STRATEGY,
        }:
            updated[PAYLOAD_ELECTRICITY_STRATEGY] = value
            touched = True
        if context.message_type in {
            MQTT_MESSAGE_TOU_SCHEDULE,
            MQTT_MESSAGE_QUERY_TOU_SCHEDULE,
        }:
            updated[PAYLOAD_TOU_SCHEDULE] = value
            touched = True
        if context.message_type == MQTT_MESSAGE_SET_BATTERY_BOUNDARY:
            updated[PAYLOAD_BATTERY_BOUNDARY] = value
            touched = True
        if context.message_type == MQTT_MESSAGE_QUERY_CIRCUIT_PROPERTY:
            updated[PAYLOAD_CIRCUIT_PROPERTY] = value
            touched = True
        return touched

    def _mqtt_is_device_property_snapshot(
        self,
        context: _MqttRouteContext,
    ) -> bool:
        """Return whether a frame is a main-device property snapshot."""
        if (
            context.is_subdevice
            or not context.body
            or self._mqtt_is_config_message(context)
        ):
            return False
        return (
            (
                context.source is TransportSource.LOCAL_MQTT
                and bool(_LOCAL_MQTT_TOPIC_RE.search(context.topic))
            )
            or context.local_report_type in {2, 25, 106, 107}
            or context.message_type
            in {
                MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
                MQTT_MESSAGE_QUERY_DEVICE_PROPERTY,
            }
            or context.action_id in MQTT_ACTION_IDS_DEVICE_PROPERTY
            or context.cmd
            in {
                MQTT_CMD_DEVICE_PROPERTY_CHANGE,
                MQTT_CMD_QUERY_DEVICE_PROPERTY,
            }
        )

    def _merge_mqtt_main_properties(
        self,
        context: _MqttRouteContext,
        updated: dict[str, Any],
        *,
        canonical: bool,
    ) -> dict[str, Any]:
        """Normalize and merge one main-device MQTT property body."""
        property_body = self._normalize_live_property_payload(
            context.body,
            combine_data=context.combine_data,
        )
        updated[PAYLOAD_PROPERTIES] = self._merge_main_properties_for_device(
            context.device_id,
            context.current.get(PAYLOAD_PROPERTIES) or {},
            property_body,
            source=context.source,
            observed_at=context.observed_at,
            canonical_live_keys=(
                self._COMBINE_CANONICAL_PROPERTY_KEYS if canonical else frozenset()
            ),
        )
        return property_body

    def _cache_mqtt_system_info(
        self,
        device_id: str,
        property_body: Mapping[str, Any],
    ) -> None:
        """Retain CombineData-only system fields across MQTT disconnects."""
        cached = {
            key: property_body[key]
            for key in self._SYSTEM_INFO_KEYS
            if property_body.get(key) is not None
        }
        if cached:
            self._system_info_cache.setdefault(device_id, {}).update(cached)
            self._system_info_cache_monotonic[device_id] = time.monotonic()

    def _apply_mqtt_property_updates(
        self,
        context: _MqttRouteContext,
        updated: dict[str, Any],
    ) -> bool:
        """Apply every matching main-property route cumulatively."""
        touched = False
        if self._mqtt_is_device_property_snapshot(context):
            touched = bool(
                self._merge_mqtt_main_properties(
                    context,
                    updated,
                    canonical=False,
                )
            )
        if context.combine_data and not context.is_subdevice and context.body:
            property_body = self._merge_mqtt_main_properties(
                context,
                updated,
                canonical=True,
            )
            self._cache_mqtt_system_info(context.device_id, property_body)
            touched = bool(property_body) or touched
        if (
            not context.is_subdevice
            and not context.is_alarm
            and context.body
            and any(key in context.body for key in self._MAIN_LIVE_PROPERTY_KEYS)
        ):
            touched = (
                bool(
                    self._merge_mqtt_main_properties(
                        context,
                        updated,
                        canonical=context.combine_data,
                    )
                )
                or touched
            )
        return touched

    def _apply_mqtt_subdevice_update(
        self,
        context: _MqttRouteContext,
        updated: dict[str, Any],
    ) -> bool:
        """Apply one matching subdevice payload without filtering its fields."""
        if not (
            isinstance(context.body.get(FIELD_SUB_DEVICES), list)
            or context.local_report_type == MQTT_CMD_NOTIFY_DEVICE_CAN_OTA
            or context.message_type
            in {
                MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
                MQTT_MESSAGE_UPLOAD_SUBDEVICE_INCREMENTAL_PROPERTY,
            }
            or context.is_subdevice
            or context.action_id in MQTT_ACTION_IDS_SUBDEVICE
        ):
            return False
        source = context.body or context.payload
        return self._merge_subdevice_data(
            updated,
            source,
            device_id=context.device_id,
            source_transport=context.source,
            observed_at=context.observed_at,
        )

    def _publish_mqtt_route_update(
        self,
        context: _MqttRouteContext,
        updated: dict[str, Any],
        *,
        touched: bool,
    ) -> str | None:
        """Publish one cumulative MQTT transaction when it changed HA state."""
        if not touched:
            return None
        updated[PAYLOAD_MQTT_LAST] = {
            "topic": context.topic,
            FIELD_MESSAGE_TYPE: context.payload.get(FIELD_MESSAGE_TYPE),
            FIELD_ACTION_ID: context.payload.get(FIELD_ACTION_ID),
            FIELD_TIMESTAMP: context.payload.get(FIELD_TIMESTAMP),
            FIELD_DEVICE_SN: context.payload.get(FIELD_DEVICE_SN),
            "received_at_monotonic": time.monotonic(),
            "source": context.source.value,
        }
        partial_update = changed_dict_values(context.current, updated)
        if not partial_update:
            return None
        self._push_partial_update(
            {context.device_id: partial_update},
            source=context.source,
            observed_at=context.observed_at,
        )
        if updated.get(PAYLOAD_BATTERY_PACKS):
            self._schedule_battery_pack_ota_enrichment(context.device_id)
        return context.device_id

    @_serialize_mqtt_messages_by_device
    async def async_handle_mqtt_message(
        self,
        topic: str,
        payload: dict[str, Any],
        *,
        source: TransportSource = TransportSource.CLOUD_MQTT,
    ) -> str | None:
        """Merge inbound MQTT payloads into coordinator data and push update."""
        # Lazy-built event: when the dedicated payload_debug logger is not
        # explicitly at DEBUG level, the factory is never called — saving the
        # ``chart_series_debug`` walk on the per-MQTT-message hot path.
        self._schedule_payload_debug_event(
            lambda: {
                "kind": source.value,
                "topic": topic,
                "payload": payload,
                "body_type": type(payload.get(FIELD_BODY)).__name__,
                "data_type": type(payload.get(FIELD_DATA)).__name__,
                "body_chart_series_debug": chart_series_debug(payload.get(FIELD_BODY)),
                "data_chart_series_debug": chart_series_debug(payload.get(FIELD_DATA)),
            },
        )
        context = self._mqtt_route_context(topic, payload, source)
        if context is None:
            return None
        updated = dict(context.current)
        touched = self._apply_mqtt_topic_route(context, updated)

        touched = self._apply_mqtt_app_shadow_updates(context, updated) or touched

        touched = self._apply_mqtt_property_updates(context, updated) or touched

        touched = self._apply_mqtt_subdevice_update(context, updated) or touched

        return self._publish_mqtt_route_update(
            context,
            updated,
            touched=touched,
        )

    def _resolve_device_id_from_mqtt(
        self,
        payload: dict[str, Any],
        *,
        allow_single_device_fallback: bool = True,
    ) -> str | None:
        body = payload.get(FIELD_BODY)
        if not isinstance(body, dict):
            alt_body = payload.get(FIELD_DATA)
            body = alt_body if isinstance(alt_body, dict) else {}

        for key in (FIELD_DEVICE_ID, FIELD_DEV_ID):
            value = payload.get(key)
            if value is None:
                value = body.get(key)
            if value is not None and str(value) in self._device_index:
                return str(value)

        device_sn = payload.get(FIELD_DEVICE_SN) or body.get(FIELD_DEVICE_SN)
        if device_sn:
            matching_device_ids: list[str] = []
            for dev_id, idx in self._device_index.items():
                candidates = [
                    (idx.get(PAYLOAD_DEVICE_META) or {}).get(FIELD_DEVICE_SN),
                    (idx.get(PAYLOAD_DEVICE_META) or {}).get(FIELD_DEV_SN),
                    ((self.data or {}).get(dev_id, {}).get(PAYLOAD_DEVICE) or {}).get(
                        FIELD_DEVICE_SN,
                    ),
                    (
                        (self.data or {}).get(dev_id, {}).get(PAYLOAD_DISCOVERY) or {}
                    ).get(FIELD_DEVICE_SN),
                ]
                if any(
                    candidate is not None and str(candidate) == str(device_sn)
                    for candidate in candidates
                ):
                    matching_device_ids.append(dev_id)
            if len(matching_device_ids) == 1:
                return matching_device_ids[0]
            # Never assign an explicit unknown/ambiguous serial to an unrelated
            # sole cached device.
            return None

        if allow_single_device_fallback and len(self._device_index) == 1:
            return next(iter(self._device_index))
        return None

    def _record_local_mqtt_traffic(
        self,
        device_id: str,
        *,
        official_head_topic: bool,
        body: object,
    ) -> None:
        """Record accepted Local-MQTT traffic without conflating Shelly frames."""
        now = time.monotonic()
        self._local_mqtt_last_message_monotonic = now
        self._local_mqtt_last_device_message_monotonic[device_id] = now
        any_traffic_ids: set[str] = getattr(
            self,
            "_local_mqtt_any_traffic_observed_ids",
            set(),
        )
        self._local_mqtt_any_traffic_observed_ids = any_traffic_ids
        any_traffic_ids.add(device_id)
        if not official_head_topic:
            return
        head_traffic_ids: set[str] = getattr(
            self,
            "_local_mqtt_head_traffic_observed_ids",
            set(),
        )
        self._local_mqtt_head_traffic_observed_ids = head_traffic_ids
        head_traffic_ids.add(device_id)
        observed_ids: set[str] = getattr(
            self,
            "_local_mqtt_device_traffic_observed_ids",
            set(),
        )
        self._local_mqtt_device_traffic_observed_ids = observed_ids
        observed_ids.add(device_id)
        self._local_mqtt_device_traffic_observed = True
        if not isinstance(body, dict) or not any(
            metric in body for metric in LOCAL_DAILY_LIFETIME_METRICS
        ):
            return
        lifetime_traffic_ids: set[str] = getattr(
            self,
            "_local_mqtt_lifetime_traffic_observed_ids",
            set(),
        )
        self._local_mqtt_lifetime_traffic_observed_ids = lifetime_traffic_ids
        lifetime_traffic_ids.add(device_id)

    def _record_unrouted_local_mqtt_message(self, reason: str) -> bool:
        """Record a frame that reached the router but was not device telemetry."""
        reasons = getattr(self, "_local_mqtt_rejection_reasons", None)
        if not isinstance(reasons, dict):
            reasons = {}
            self._local_mqtt_rejection_reasons = reasons
        reasons[reason] = int(reasons.get(reason, 0)) + 1
        self._local_mqtt_last_rejection_reason = reason
        return False

    def _apply_shelly_rpc_local_update(
        self,
        topic: str,
        payload: Mapping[str, Any],
    ) -> str | None:
        """Merge and publish one matching Shelly RPC CT observation."""
        shelly_update = shelly_rpc_ct_update(payload)
        if shelly_update is None:
            return None
        _shelly_mac, ct_update = shelly_update
        for device_id, entry in (self.data or {}).items():
            if not isinstance(entry, dict) or not (
                self._shelly_cloud_device_matches_entry(entry, ct_update)
            ):
                continue
            current_ct = entry.get(PAYLOAD_CT_METER)
            partial_entry = {
                PAYLOAD_CT_METER: (
                    dict(current_ct) if isinstance(current_ct, dict) else {}
                )
            }
            if not self._merge_shelly_cloud_item(partial_entry, ct_update):
                return device_id
            observed_at = datetime.now(UTC)
            partial_entry[PAYLOAD_MQTT_LAST] = {
                "topic": topic,
                FIELD_DEVICE_SN: ct_update[FIELD_DEVICE_SN],
                FIELD_TIMESTAMP: observed_at.isoformat(),
                "received_at_monotonic": time.monotonic(),
                "source": TransportSource.LOCAL_MQTT.value,
            }
            received = getattr(self, "_live_ct_received_monotonic", None)
            if received is None:
                received = self._live_ct_received_monotonic = {}
            received[device_id] = time.monotonic()
            self._push_partial_update(
                {device_id: partial_entry},
                source=TransportSource.LOCAL_MQTT,
                observed_at=observed_at,
            )
            return device_id
        return None

    async def async_handle_local_mqtt_message(
        self,
        topic: str,
        payload: dict[str, Any] | None = None,
        raw_bytes: bytes | None = None,
    ) -> bool:
        """Route local third-party MQTT JSON through the shared MQTT parser.

        The device-side third-party bridge can publish body-only JSON on the
        local broker instead of the cloud envelope. Wrap that body so the
        existing MQTT/BLE routing logic sees the same normalized shape.

        Returns:
            True only when shared ingest accepted the frame for one known device.
        """
        ingress_payload = payload
        self._schedule_payload_debug_event(
            lambda: {
                "kind": "local_mqtt_ingress",
                "topic": topic,
                "payload": ingress_payload,
                "raw_hex": raw_bytes.hex() if raw_bytes is not None else None,
            },
        )
        if not payload and raw_bytes:
            payload = self._decode_local_mqtt_binary_payload(raw_bytes)
        if not payload:
            return self._record_unrouted_local_mqtt_message("empty_payload")

        accepted_device_id = self._apply_shelly_rpc_local_update(topic, payload)
        normalized = self._normalize_local_mqtt_payload(payload, topic)
        if normalized is None:
            return self._record_unrouted_local_mqtt_message("unknown_device")
        if "type" in payload:
            normalized["type"] = payload["type"]

        if accepted_device_id is None:
            accepted_device_id = await self.async_handle_mqtt_message(
                topic,
                normalized,
                source=TransportSource.LOCAL_MQTT,
            )
        if not accepted_device_id:
            local_report_type = first_nonblank_int(normalized.get("type"))
            body = normalized.get(FIELD_BODY)
            if (
                local_report_type not in {2, 23, 25, 101, 105, 106, 107}
                or not isinstance(body, dict)
                or not body
            ):
                return self._record_unrouted_local_mqtt_message("unsupported_report")
            accepted_device_id = self._resolve_device_id_from_mqtt(
                normalized, allow_single_device_fallback=False
            )
            if not accepted_device_id:
                return self._record_unrouted_local_mqtt_message("unknown_device")
        # Freshness is diagnostic state only; Local MQTT never controls the
        # lifecycle or scheduling of HTTP, Cloud MQTT, or BLE.
        self._record_local_mqtt_traffic(
            accepted_device_id,
            official_head_topic=bool(_LOCAL_MQTT_TOPIC_RE.search(topic)),
            body=normalized.get(FIELD_BODY),
        )
        return True

    async def async_poll_local_mqtt_devices(
        self,
        topic_prefix: str,
        *,
        device_topic_segment: Literal["device", "devices"] = "device",
    ) -> int:
        """Publish the official Jackery host/system/sub-device request family."""
        client = self._local_mqtt_client
        if not isinstance(client, JackeryLocalMqttClient) or not client.is_connected:
            return 0
        clean_prefix = topic_prefix.strip("/")
        if not clean_prefix:
            return 0
        sent = 0
        for device_id in sorted(self.data or {}):
            device_sn = self._resolve_device_sn(device_id)
            if not device_sn:
                continue
            token = self._local_mqtt_device_token(device_id)
            if not token:
                continue
            action_topic = f"{clean_prefix}/{device_topic_segment}/{device_sn}/action"
            request_specs: tuple[tuple[int, dict[str, Any] | None], ...] = (
                (25, None),
                (105, None),
                (2, None),
                (100, {FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_BATTERY_PACK}),
                (100, {FIELD_DEV_TYPE: 2}),
                (100, {FIELD_DEV_TYPE: 5}),
                (100, {FIELD_DEV_TYPE: 6}),
            )
            for request_type, body in request_specs:
                await client.async_publish(
                    action_topic,
                    {
                        "type": request_type,
                        "eventId": 0,
                        "messageId": random.randint(1000, 9999),
                        "ts": int(time.time()),
                        "token": token,
                        FIELD_BODY: body,
                    },
                )
                sent += 1
        return sent

    def _decode_local_mqtt_binary_payload(
        self,
        raw_bytes: bytes,
    ) -> dict[str, Any] | None:
        """Decode an app-framed local MQTT payload with a cached device key.

        Plain JSON is parsed by the transport before this helper is called.
        This fallback preserves the other documented bridge form: an ESP or
        firmware bridge can forward the same encrypted binary notification
        emitted by the device. The key still originates exclusively from the
        HTTP discovery cache; Local MQTT never authenticates or derives it.
        """
        candidates = [raw_bytes]
        try:
            encoded = raw_bytes.decode("ascii").strip()
        except UnicodeDecodeError:
            pass
        else:
            try:
                decoded = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):  # fmt: skip
                pass
            else:
                if decoded != raw_bytes:
                    candidates.append(decoded)

        for device_id in self._device_index:
            key = self.device_bluetooth_key(str(device_id))
            if not key:
                continue
            for candidate in candidates:
                try:
                    frame = decrypt_binary_notify(candidate, key)
                    decoded_payload = json.loads(frame.body)
                except (
                    UnicodeDecodeError,
                    json.JSONDecodeError,
                    TypeError,
                    ValueError,
                ):
                    continue
                if not isinstance(decoded_payload, dict):
                    continue
                decoded_payload.setdefault(FIELD_DEVICE_ID, str(device_id))
                decoded_payload.setdefault(FIELD_CMD, frame.cmd)
                return decoded_payload
        return None

    def _normalize_local_mqtt_payload(
        self,
        payload: dict[str, Any],
        topic: str,
    ) -> dict[str, Any] | None:
        """Keep child identity in the body and verify the envelope's parent."""
        normalized = normalize_local_mqtt_payload(payload)
        topic_serial = local_mqtt_topic_device_serial(topic)
        explicit_serial = (
            normalized.get(FIELD_DEVICE_SN)
            or normalized.get(FIELD_DEV_SN)
            or normalized.get(FIELD_SN)
        )
        if topic_serial and explicit_serial and str(explicit_serial) != topic_serial:
            body = normalized.get(FIELD_BODY)
            pack_body = normalize_battery_pack_payload(body)
            is_flat = not any(
                isinstance(payload.get(key), dict) for key in (FIELD_BODY, FIELD_DATA)
            )
            untyped = all(
                payload.get(key) is None for key in (FIELD_DEV_TYPE, FIELD_DEVICE_TYPE)
            )
            if (
                isinstance(body, dict)
                and not self._BATTERY_PACK_HINT_KEYS.isdisjoint(pack_body)
                and is_flat
                and untyped
            ):
                if (
                    pack_serial := battery_pack_serial(pack_body)
                ) is not None and pack_serial != str(explicit_serial):
                    return None
                parent_id = self._resolve_device_id_from_mqtt(
                    {FIELD_DEVICE_SN: topic_serial}, allow_single_device_fallback=False
                )
                packs = (
                    (self.data or {})
                    .get(parent_id or "", {})
                    .get(PAYLOAD_BATTERY_PACKS)
                )
                if isinstance(packs, list) and any(
                    isinstance(pack, dict)
                    and battery_pack_serial(pack) == str(explicit_serial)
                    for pack in packs
                ):
                    for key in (FIELD_DEVICE_SN, FIELD_DEV_SN, FIELD_SN):
                        if (serial_value := normalized.pop(key, None)) is not None:
                            body[key] = serial_value
                    body[FIELD_DEV_TYPE] = SUBDEVICE_DEV_TYPE_BATTERY_PACK
                    explicit_serial = topic_serial
            if str(explicit_serial) != topic_serial:
                return None
        if explicit_serial is not None:
            normalized[FIELD_DEVICE_SN] = explicit_serial
        elif topic_serial:
            normalized[FIELD_DEVICE_SN] = topic_serial
        if topic_serial:
            if any(
                (identifier := normalized.get(key)) is not None
                and str(identifier) not in self._device_index
                for key in (FIELD_DEVICE_ID, FIELD_DEV_ID)
            ):
                return None
            resolved = self._resolve_device_id_from_mqtt(
                normalized, allow_single_device_fallback=False
            )
            if resolved and self._resolve_device_sn(resolved) != topic_serial:
                return None
        return normalized

    def _resolve_device_sn(self, device_id: str) -> str | None:
        idx = self._device_index.get(device_id) or {}
        from_idx = (idx.get(PAYLOAD_DEVICE_META) or {}).get(FIELD_DEVICE_SN)
        if from_idx:
            return str(from_idx)
        data = (self.data or {}).get(device_id, {})
        for section in (PAYLOAD_DEVICE, PAYLOAD_DISCOVERY):
            sn = (data.get(section) or {}).get(FIELD_DEVICE_SN)
            if sn:
                return str(sn)
        return None

    def device_bluetooth_key(self, device_id: str) -> bytes | None:
        """Return the per-device AES key used for BLE frame encryption.

        Source: ``bluetoothKey`` from the ``/v1/device/system/list``
        response. The HTTP response places the key at the **system**
        level (i.e. ``data[].bluetoothKey``), not in the per-device
        ``data[].devices[].bluetoothKey`` slot (which is ``null`` for
        the main SolarVault on every observed account). The lookup
        therefore checks the device-meta block first — in case a future
        firmware version migrates the key down — and falls back to the
        system-meta block, then to the live ``coordinator.data`` snapshot.

        Both AES-128 (16 bytes) and AES-256 (32 bytes) are accepted; the
        decoded byte length picks the cipher mode in
        :mod:`.client.ble`. Returns ``None`` when no usable key exists.
        """
        idx = self._device_index.get(device_id) or {}
        device_meta = idx.get(PAYLOAD_DEVICE_META) or {}
        system_meta = idx.get(PAYLOAD_SYSTEM_META) or {}
        data_payload = (self.data or {}).get(device_id, {}) or {}
        live_system = data_payload.get(PAYLOAD_SYSTEM) or {}
        # Search order: per-device meta → system meta → live system data.
        # The first non-empty value wins so post-discovery updates can
        # supply the key if the initial discovery missed it.
        candidates = (
            device_meta.get(FIELD_BLUETOOTH_KEY),
            system_meta.get(FIELD_BLUETOOTH_KEY),
            live_system.get(FIELD_BLUETOOTH_KEY),
        )
        raw = next((c for c in candidates if c), None)
        if not raw:
            return None
        try:
            key = base64.b64decode(str(raw))
        except (ValueError, binascii.Error):  # fmt: skip
            _LOGGER.debug("Jackery: bluetoothKey for %s is not valid base64", device_id)
            return None
        if len(key) not in BLE_AES_KEY_LENGTHS:
            _LOGGER.debug(
                "Jackery: bluetoothKey for %s decodes to %d bytes (expected one of %s)",
                device_id,
                len(key),
                BLE_AES_KEY_LENGTHS,
            )
            return None
        return key

    def _resolve_system_id(self, device_id: str) -> str | None:
        idx = self._device_index.get(device_id) or {}
        sys_id = idx.get(FIELD_SYSTEM_ID)
        if sys_id:
            return str(sys_id)
        payload = (self.data or {}).get(device_id, {})
        sys_meta = payload.get(PAYLOAD_SYSTEM) or {}
        sys_id = sys_meta.get(FIELD_ID) or sys_meta.get(FIELD_SYSTEM_ID)
        if sys_id is not None:
            return str(sys_id)
        return None

    def device_supports_third_party_mqtt(self, device_id: str) -> bool:
        """Return True if the device supports third-party MQTT configuration.

        True when the device has already sent a ThirdPartMQTTConfig payload
        (``PAYLOAD_THIRD_PARTY_MQTT_CONFIG`` present) or when
        ``device_supports_advanced`` is True from Home/System payload evidence.
        """
        payload = (self.data or {}).get(device_id, {})
        return (
            PAYLOAD_THIRD_PARTY_MQTT_CONFIG in payload
            or self.device_supports_advanced(device_id)
        )

    def device_supports_advanced(self, device_id: str) -> bool:
        """Return True if the device exposes advanced controls.

        Home-family devices expose the full setting catalog. Prefer stable
        system-list/property metadata over a transient ``maxOutPw`` value so
        disabling a push transport cannot remove buttons or switches. Portable
        legacy-bind devices remain excluded.

        Centralized so that every platform asks the same question the same
        way; previously this 1-liner was duplicated across button/select/
        sensor/switch.
        """
        payload = (self.data or {}).get(device_id, {})
        raw_props = payload.get(PAYLOAD_PROPERTIES) or {}
        props = raw_props if isinstance(raw_props, dict) else {}
        raw_http_props = payload.get(PAYLOAD_HTTP_PROPERTIES) or {}
        if isinstance(raw_http_props, dict) and raw_http_props:
            props = merge_present_dict_values(props, raw_http_props)
        if FIELD_MAX_OUT_PW in props:
            return True

        index = getattr(self, "_device_index", {}).get(device_id) or {}
        for system in (
            payload.get(PAYLOAD_SYSTEM),
            payload.get(PAYLOAD_SYSTEM_META),
            index.get(PAYLOAD_SYSTEM_META),
        ):
            if isinstance(system, dict) and system:
                return True

        metadata = [
            payload.get(PAYLOAD_DEVICE),
            payload.get(PAYLOAD_DISCOVERY),
            index.get(PAYLOAD_DEVICE_META),
        ]
        if any(
            isinstance(item, dict)
            and item.get(PAYLOAD_DISCOVERY_SOURCE) == DISCOVERY_SOURCE_LEGACY_BIND_LIST
            for item in metadata
        ):
            return False
        return any(
            isinstance(item, dict)
            and bool(item.get(FIELD_MODEL_CODE) or item.get(FIELD_DEV_MODEL))
            for item in metadata
        )

    # ------------------------------------------------------------------
    # Property merging & payload helpers
    # ------------------------------------------------------------------

    @classmethod
    def _merge_main_properties(
        cls,
        base: dict[str, Any],
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Sanitize, merge, and normalize main-device property payloads."""
        merged = merge_present_dict_values(
            sanitize_main_properties(base),
            sanitize_main_properties(updates),
        )
        return sync_property_aliases(merged, cls._MAIN_PROPERTY_ALIAS_PAIRS)

    def _active_property_overrides(self, device_id: str) -> dict[str, Any]:
        """Return unexpired local writes that should beat stale snapshots."""
        override = self._property_overrides.get(device_id)
        if override is None:
            return {}
        override_ts, updates = override
        if time.monotonic() - override_ts >= self._PROPERTY_OVERRIDE_TTL_SEC:
            self._property_overrides.pop(device_id, None)
            return {}
        return dict(updates)

    def _active_canonical_live_properties(self, device_id: str) -> dict[str, Any]:
        """Return fresh App-canonical live values and prune expired fields."""
        source_state = getattr(self, "_canonical_live_property_state", None)
        if not isinstance(source_state, dict):
            return {}
        device_state = source_state.get(device_id)
        if not isinstance(device_state, dict):
            return {}
        now = time.monotonic()
        freshness = self._transport_source_freshness_window()
        active: dict[str, Any] = {}
        for field, state in tuple(device_state.items()):
            received_at, value = state
            if now - received_at >= freshness:
                device_state.pop(field, None)
                continue
            active[field] = value
        if not device_state:
            source_state.pop(device_id, None)
        return active

    def _remember_canonical_live_properties(
        self,
        device_id: str,
        updates: Mapping[str, Any],
    ) -> None:
        """Remember accepted CombineData values as per-field live overlays."""
        if not updates:
            return
        source_state = getattr(self, "_canonical_live_property_state", None)
        if not isinstance(source_state, dict):
            source_state = self._canonical_live_property_state = {}
        device_state = source_state.setdefault(device_id, {})
        now = time.monotonic()
        for field, value in updates.items():
            device_state[field] = (now, value)

    def _transport_source_freshness_window(self) -> float:
        """Return the observation age used by entity health reporting."""
        interval = getattr(self, "_configured_update_interval", timedelta(seconds=15))
        return max(60.0, interval.total_seconds() * 2)

    @staticmethod
    def _property_update_was_accepted(
        accepted: Mapping[str, Any],
        key: str,
        value: object,
    ) -> bool:
        """Return whether an incoming scalar or sparse mapping reached the merge."""
        accepted_value = accepted.get(key)
        if isinstance(value, Mapping):
            return isinstance(accepted_value, Mapping) and all(
                accepted_value.get(nested_key) == nested_value
                for nested_key, nested_value in value.items()
            )
        return bool(accepted_value == value)

    def _property_updates_for_source(
        self,
        device_id: str,
        updates: dict[str, Any],
        source: TransportSource,
        *,
        base: Mapping[str, Any] | None = None,
        observed_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Prepare one transport's live properties and retain provenance."""
        clean = {
            field: value
            for field, value in sanitize_main_properties(updates).items()
            if not is_blank(value)
        }
        source_state = getattr(self, "_property_source_state", None)
        if source_state is None:
            source_state = self._property_source_state = {}
        device_state = source_state.setdefault(device_id, {})
        now = time.monotonic()
        current_values: dict[str, Any] = dict(base) if isinstance(base, Mapping) else {}
        live_updates = {
            key: value
            for key, value in clean.items()
            if key in self._MAIN_LIVE_PROPERTY_KEYS
        }
        # No age pre-filter here: ingest keeps a newer value per field
        # (``incoming_is_older``); dropping a whole late frame outside ingest
        # discarded 2209 cloud-MQTT live observations (60-506 s) in the logs.
        non_live_updates = {
            key: value
            for key, value in clean.items()
            if key not in self._MAIN_LIVE_PROPERTY_KEYS
        }

        # Only live telemetry receives the short Layer-5-over-HTTP freshness
        # preference. Static/configuration properties must remain replaceable
        # by the authoritative HTTP snapshot even when an MQTT frame arrived
        # moments earlier. This keeps the live overlay independent without
        # allowing it to freeze unrelated HTTP configuration fields.
        result = ingest_observation(
            Observation(
                source=source,
                device_id=device_id,
                section=PAYLOAD_PROPERTIES,
                payload=live_updates,
                observed_at=observed_at,
                received_at_monotonic=now,
            ),
            current=current_values,
            provenance=device_state,
            received_at_monotonic=now,
            freshness_window_seconds=self._transport_source_freshness_window(),
        )
        if non_live_updates:
            result = ingest_observation(
                Observation(
                    source=source,
                    device_id=device_id,
                    section=PAYLOAD_PROPERTIES,
                    payload=non_live_updates,
                    received_at_monotonic=now,
                ),
                current=result.payload,
                provenance=result.provenance,
                received_at_monotonic=now,
                freshness_window_seconds=0.0,
            )
        source_state[device_id] = result.provenance
        return result.payload

    def _accessory_updates_for_source(
        self,
        device_id: str | None,
        bucket: str,
        identity: str,
        updates: dict[str, Any],
        **options: Unpack[_AccessoryUpdateOptions],
    ) -> dict[str, Any]:
        """Prepare one transport's accessory fields and retain provenance."""
        source = options["source"]
        current = options.get("current")
        observed_at = options.get("observed_at")
        if device_id is None:
            return dict(updates)
        source_state = getattr(self, "_accessory_source_state", None)
        if source_state is None:
            source_state = self._accessory_source_state = {}
        state_key = (device_id, bucket, identity)
        item_state = source_state.setdefault(state_key, {})
        now = time.monotonic()
        always_accepted: dict[str, Any] = {}
        guarded: dict[str, Any] = {}
        for field, value in updates.items():
            if field == SUBDEVICE_FIELD_LAST_SEEN_AT or field in (
                _ACCESSORY_IDENTITY_FIELDS
            ):
                always_accepted[field] = value
                continue
            if is_blank(value):
                continue
            guarded[field] = value
        current_values: dict[str, Any] = (
            dict(current) if isinstance(current, Mapping) else {}
        )
        # No age pre-filter: ingest decides per field (see live path above);
        # the removed gate dropped 900 cloud-MQTT pack/CT observations.
        result = ingest_observation(
            Observation(
                source=source,
                device_id=device_id,
                section=bucket,
                payload=guarded,
                observed_at=observed_at,
                received_at_monotonic=now,
            ),
            current=current_values,
            provenance=item_state,
            received_at_monotonic=now,
            freshness_window_seconds=self._transport_source_freshness_window(),
        )
        source_state[state_key] = result.provenance
        return {**result.payload, **always_accepted}

    def _merge_main_properties_for_device(
        self,
        device_id: str,
        base: dict[str, Any],
        updates: dict[str, Any],
        **options: Unpack[_MergePropertiesOptions],
    ) -> dict[str, Any]:
        """Merge main properties with provenance and setter protection."""
        source = options.get("source", TransportSource.CLOUD_MQTT)
        observed_at = options.get("observed_at")
        canonical_live_keys = options.get("canonical_live_keys", frozenset())
        accepted = self._property_updates_for_source(
            device_id,
            updates,
            source,
            base=base,
            observed_at=observed_at,
        )
        observation_is_fresh = observed_at is None or (
            max(0.0, (utc_now() - observed_at).total_seconds())
            <= self._transport_source_freshness_window()
        )
        if source is not TransportSource.HTTP and observation_is_fresh:
            incoming_live_updates = {
                key: value
                for key, value in sanitize_main_properties(updates).items()
                if key in self._MAIN_LIVE_PROPERTY_KEYS
                and not is_blank(value)
                and self._property_update_was_accepted(accepted, key, value)
            }
            self._note_property_equivalent_push(device_id, incoming_live_updates)
            canonical_updates = {
                key: value
                for key, value in incoming_live_updates.items()
                if key in canonical_live_keys
            }
            self._remember_canonical_live_properties(device_id, canonical_updates)
        merged = self._merge_main_properties(base, accepted)
        canonical_live = self._active_canonical_live_properties(device_id)
        if canonical_live:
            merged = self._merge_main_properties(merged, canonical_live)
        overrides = self._active_property_overrides(device_id)
        if not overrides:
            return merged
        return self._merge_main_properties(merged, overrides)

    def _overlay_cached_system_info(
        self,
        device_id: str,
        props: dict[str, Any],
    ) -> dict[str, Any]:
        """Fill HTTP-missing SystemBody fields from the CombineData cache.

        Fill-only + TTL: the cache exists so SystemBody-only keys survive
        temporary MQTT disconnects. It must never overwrite a value a
        fresh source already delivered, and an expired cache stops
        filling instead of presenting hours-old state as current.
        """
        cached = self._system_info_cache.get(device_id)
        if not cached:
            return props
        stamped = self._system_info_cache_monotonic.get(device_id)
        if (
            stamped is None
            or time.monotonic() - stamped > SYSTEM_INFO_CACHE_MAX_AGE_SEC
        ):
            return props
        filled = dict(props)
        for key, value in cached.items():
            if is_blank(filled.get(key)) and not is_blank(value):
                filled[key] = value
        return filled

    @staticmethod
    def _find_dict_with_any_key(
        obj: object,
        keys: frozenset[str],
    ) -> dict[str, Any] | None:
        """Find the first nested dict containing any of the requested keys."""
        return find_dict_with_any_key(obj, keys)

    def _has_activation_contradicting_payload(self, entry: dict[str, Any]) -> bool:
        """Return true when populated data contradicts cloud activated=0."""
        evidence_keys = (
            PAYLOAD_PROPERTIES,
            PAYLOAD_HTTP_PROPERTIES,
            PAYLOAD_DEVICE_STATISTIC,
            APP_SECTION_TODAY_ENERGY,
        )
        if any(
            isinstance(entry.get(key), dict) and entry[key] for key in evidence_keys
        ):
            return True
        for prefix in (
            APP_SECTION_PV_STAT,
            APP_SECTION_BATTERY_STAT,
            APP_SECTION_HOME_STAT,
            APP_SECTION_CT_STAT,
            APP_SECTION_EPS_STAT,
            APP_SECTION_PV_TRENDS,
            APP_SECTION_HOME_TRENDS,
            APP_SECTION_BATTERY_TRENDS,
        ):
            for date_type in APP_PERIOD_DATE_TYPES:
                section = self._app_period_section(prefix, date_type)
                section_payload = entry.get(section)
                if isinstance(section_payload, dict) and section_payload:
                    return True
        return False

    # ------------------------------------------------------------------
    # Subdevice & battery-pack management
    # ------------------------------------------------------------------

    @classmethod
    def _is_subdevice_payload(
        cls,
        payload: dict[str, Any],
        body: dict[str, Any],
    ) -> bool:
        """Identify MQTT accessory payloads mixed into the app device topic."""
        action_id = first_nonblank_int(payload.get(FIELD_ACTION_ID))
        if action_id is not None:
            payload = {**payload, FIELD_ACTION_ID: action_id}
        return is_subdevice_payload(
            payload,
            body,
            cls._SUBDEVICE_HINT_KEYS,
            cls._BATTERY_PACK_HINT_KEYS,
            cls._SUBDEVICE_DEV_TYPE_STRINGS,
        )

    @staticmethod
    def _is_known_battery_pack_frame(
        current: dict[str, Any],
        body: dict[str, Any],
        head_serials: set[str] | frozenset[str] = frozenset(),
    ) -> bool:
        """Recognize sparse cmd 107 pack frames ``{deviceSn, cellTemp}``.

        A serial already in the pack list is a pack. After a restart the list
        can still be empty; a serial that is not the head unit's own serial is
        then a pack as well, otherwise its ``cellTemp`` overwrote the main
        battery temperature and the pack lost its value.
        """
        serial = battery_pack_serial(body)
        if serial is None or FIELD_CELL_TEMP not in body:
            return False
        packs = current.get(PAYLOAD_BATTERY_PACKS)
        if isinstance(packs, list) and any(
            isinstance(pack, dict) and battery_pack_serial(pack) == serial
            for pack in packs
        ):
            return True
        return bool(head_serials) and serial not in head_serials

    def _is_battery_pack_temperature_frame(
        self,
        device_id: str | None,
        current: dict[str, Any],
        body: dict[str, Any],
    ) -> bool:
        """Classify ``{deviceSn, cellTemp}`` frames; head serials only on demand."""
        if battery_pack_serial(body) is None or FIELD_CELL_TEMP not in body:
            return False
        if self._is_known_battery_pack_frame(current, body):
            return True
        return self._is_known_battery_pack_frame(
            current,
            body,
            self._head_unit_serials(device_id, current),
        )

    @classmethod
    def _battery_packs_from_source(cls, source: object) -> list[dict[str, Any]] | None:
        """Extract up to five add-on battery pack payloads from known shapes."""
        return battery_packs_from_source(
            source,
            cls._CT_METER_KEYS,
            cls._BATTERY_PACK_HINT_KEYS,
        )

    def _battery_packs_need_query(self, payload: dict[str, Any]) -> bool:
        """Return True when add-on packs exist or are expected.

        The Android app polls BatteryPackSub over MQTT. The HTTP
        battery-pack endpoint can return data:null for this product/account,
        so stopping the MQTT query after the first SOC value leaves addon
        batteries stale.
        """
        return battery_packs_need_query(
            payload,
            rejection_callback=self.record_schema_rejection,
        )

    def _filter_accessory_items(
        self,
        context: _SubdeviceMergeContext,
        bucket: str,
        items: list[dict[str, Any]],
        serial_fn: Callable[[dict[str, Any]], str | None],
    ) -> list[dict[str, Any]]:
        """Apply per-field source freshness to one accessory list."""
        current_bucket = context.updated.get(bucket, [])
        current_by_identity: dict[str, dict[str, Any]] = {}
        if isinstance(current_bucket, list):
            for index, item in enumerate(current_bucket, start=1):
                if isinstance(item, dict):
                    identity = serial_fn(item) or f"index_{index}"
                    current_by_identity[identity] = item
        filtered: list[dict[str, Any]] = []
        for index, item in enumerate(items, start=1):
            identity = serial_fn(item) or f"index_{index}"
            accepted = self._accessory_updates_for_source(
                context.device_id,
                bucket,
                identity,
                item,
                source=context.source_transport,
                current=current_by_identity.get(identity) or {},
                observed_at=context.observed_at,
            )
            if accepted:
                filtered.append(accepted)
        return filtered

    def _merge_battery_pack_updates(
        self,
        context: _SubdeviceMergeContext,
        packs: list[dict[str, Any]],
        *,
        allow_positional_matching: bool = True,
    ) -> None:
        """Merge battery packs while excluding the parent head unit."""
        packs = self._drop_head_unit_packs(
            packs,
            context.device_id,
            context.updated,
        )
        packs = self._filter_accessory_items(
            context,
            PAYLOAD_BATTERY_PACKS,
            packs,
            battery_pack_serial,
        )
        if not packs:
            return
        context.updated[PAYLOAD_BATTERY_PACKS] = self._merge_battery_pack_lists(
            context.updated.get(PAYLOAD_BATTERY_PACKS),
            packs,
            allow_positional_matching=allow_positional_matching,
        )
        if context.device_id is None:
            context.device_id = self._resolve_device_id_from_payload(context.updated)
        context.touched = True

    def _merge_ct_accessory_update(
        self,
        context: _SubdeviceMergeContext,
        source: dict[str, Any],
    ) -> None:
        """Merge CT data with transport-specific units and freshness."""
        ct = self._find_dict_with_any_key(source, self._CT_METER_KEYS)
        if not ct:
            return
        ct = {
            **ct,
            SUBDEVICE_FIELD_LAST_SEEN_AT: datetime.now(UTC).isoformat(),
        }
        nested = ct.get(FIELD_ACC_CT_BODY)
        if isinstance(nested, dict):
            ct = merge_present_dict_values(ct, nested)
        if context.source_transport in {
            TransportSource.BLE,
            TransportSource.LOCAL_MQTT,
        }:
            ct = normalize_jackery_ct_energy_units(ct)
        ct = self._accessory_updates_for_source(
            context.device_id,
            PAYLOAD_CT_METER,
            "ct",
            ct,
            source=context.source_transport,
            current=context.updated.get(PAYLOAD_CT_METER),
            observed_at=context.observed_at,
        )
        current = context.updated.get(PAYLOAD_CT_METER)
        context.updated[PAYLOAD_CT_METER] = (
            merge_present_dict_values(current, ct)
            if isinstance(current, dict)
            else dict(ct)
        )
        if (
            ct
            and context.source_transport is not TransportSource.HTTP
            and context.device_id is not None
        ):
            received = getattr(self, "_live_ct_received_monotonic", None)
            if received is None:
                received = self._live_ct_received_monotonic = {}
            received[context.device_id] = time.monotonic()
        context.touched = True

    def _merge_smart_plug_updates(
        self,
        context: _SubdeviceMergeContext,
        source: dict[str, Any],
    ) -> None:
        """Merge smart-plug list updates by stable serial."""
        items = source.get(FIELD_PLUGS)
        if not isinstance(items, list):
            return
        plugs = self._filter_accessory_items(
            context,
            PAYLOAD_SMART_PLUGS,
            [item for item in items if isinstance(item, dict)],
            subdevice_serial,
        )
        if plugs:
            self._merge_subdevice_bucket(
                context.updated,
                PAYLOAD_SMART_PLUGS,
                plugs,
                self._merge_smart_plug_lists,
            )
            context.touched = True

    def _merge_meter_head_updates(
        self,
        context: _SubdeviceMergeContext,
        source: dict[str, Any],
    ) -> None:
        """Merge meter-head list updates by stable serial."""
        items = source.get(FIELD_COLLECTORS)
        if not isinstance(items, list):
            return
        heads = self._filter_accessory_items(
            context,
            PAYLOAD_METER_HEADS,
            [item for item in items if isinstance(item, dict)],
            subdevice_serial,
        )
        if heads:
            self._merge_subdevice_bucket(
                context.updated,
                PAYLOAD_METER_HEADS,
                heads,
                self._merge_subdevice_lists_by_sn,
            )
            context.touched = True

    def _merge_circuit_updates(
        self,
        context: _SubdeviceMergeContext,
        source: dict[str, Any],
    ) -> None:
        """Merge circuit list updates by circuit identity."""
        items = source.get(FIELD_CIR)
        if not isinstance(items, list):
            return
        circuits = self._filter_accessory_items(
            context,
            PAYLOAD_CIRCUIT_PROPERTY,
            [item for item in items if isinstance(item, dict)],
            circuit_id,
        )
        if circuits:
            self._merge_subdevice_bucket(
                context.updated,
                PAYLOAD_CIRCUIT_PROPERTY,
                circuits,
                merge_circuits,
            )
            context.touched = True

    def _merge_nested_subdevice_updates(
        self,
        context: _SubdeviceMergeContext,
        source: dict[str, Any],
        *,
        allow_positional_matching: bool = True,
    ) -> None:
        """Split nested battery packs from regular subdevices and merge both."""
        items = source.get(FIELD_SUB_DEVICE)
        if not isinstance(items, list):
            return
        packs: list[dict[str, Any]] = []
        subdevices: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            item_packs = self._battery_packs_from_source(item)
            if item_packs:
                packs.extend(item_packs)
            else:
                subdevices.append(item)
        if packs:
            self._merge_battery_pack_updates(
                context, packs, allow_positional_matching=allow_positional_matching
            )
        subdevices = self._filter_accessory_items(
            context,
            PAYLOAD_SUBDEVICES,
            subdevices,
            sub_device_serial,
        )
        if subdevices:
            self._merge_subdevice_bucket(
                context.updated,
                PAYLOAD_SUBDEVICES,
                subdevices,
                merge_sub_devices,
            )
            context.touched = True

    def _merge_subdevice_main_mirror(
        self,
        context: _SubdeviceMergeContext,
        source: dict[str, Any],
    ) -> None:
        """Mirror documented main-device fields from a subdevice frame."""
        mirror = {
            key: value
            for key, value in source.items()
            if key in self._SUBDEVICE_MAIN_MIRROR_KEYS
        }
        if not mirror:
            return
        if context.device_id is None:
            properties = self._merge_main_properties(
                context.updated.get(PAYLOAD_PROPERTIES) or {},
                mirror,
            )
        else:
            properties = self._merge_main_properties_for_device(
                context.device_id,
                context.updated.get(PAYLOAD_PROPERTIES) or {},
                mirror,
                source=context.source_transport,
                observed_at=context.observed_at,
            )
        context.updated[PAYLOAD_PROPERTIES] = properties
        context.touched = True

    def _merge_subdevice_data(
        self,
        updated: dict[str, Any],
        source: dict[str, Any],
        *,
        device_id: str | None = None,
        source_transport: TransportSource = TransportSource.CLOUD_MQTT,
        observed_at: datetime | None = None,
    ) -> bool:
        """Route accessory data to accessory sections instead of main props."""
        context = _SubdeviceMergeContext(
            updated=updated,
            device_id=device_id,
            source_transport=source_transport,
            observed_at=observed_at,
        )

        allow_positional_matching = len(battery_pack_source_lists(source)) <= 1
        packs = self._battery_packs_from_source(source)
        if packs:
            self._merge_battery_pack_updates(
                context,
                packs,
                allow_positional_matching=allow_positional_matching,
            )

        self._merge_ct_accessory_update(context, source)

        self._merge_smart_plug_updates(context, source)

        self._merge_meter_head_updates(context, source)

        self._merge_circuit_updates(context, source)

        self._merge_nested_subdevice_updates(
            context, source, allow_positional_matching=allow_positional_matching
        )

        self._merge_subdevice_main_mirror(context, source)
        return context.touched

    @staticmethod
    def _merge_subdevice_bucket(
        updated: dict[str, Any],
        bucket: str,
        update_dicts: list[dict[str, Any]],
        merge_fn: Callable[[Any, list[dict[str, Any]]], list[dict[str, Any]]],
    ) -> None:
        """Merge partial accessory telemetry without deleting other sources."""
        updated[bucket] = merge_fn(updated.get(bucket), update_dicts)

    @staticmethod
    def _normalize_live_property_payload(
        source: dict[str, Any],
        *,
        combine_data: bool = False,
    ) -> dict[str, Any]:
        """Normalize live properties before merging into coordinator data."""
        return normalize_live_property_payload(source, combine_data=combine_data)

    @classmethod
    def _merge_battery_pack_lists(
        cls,
        current: object,
        updates: list[dict[str, Any]],
        *,
        allow_positional_matching: bool = True,
    ) -> list[dict[str, Any]]:
        """Merge incremental pack telemetry without dropping static fields.

        Jackery's MQTT sub-device packets often contain only inPw/outPw plus
        deviceSn. Replacing the full pack list with those packets removes
        fields learned from HTTP/OTA (version, SOC, temperature). Keep known
        fields and overlay the latest non-null telemetry by SN, falling back
        to list position.
        """
        return merge_battery_pack_lists(
            current, updates, allow_positional_matching=allow_positional_matching
        )

    def _head_unit_serials(
        self,
        device_id: str | None,
        payload: dict[str, Any],
    ) -> set[str]:
        """Collect every serial that identifies the main device (head unit).

        The head unit is not an add-on battery pack. Its serial is known from
        HTTP discovery/device metadata, so it is the reliable discriminator when
        a live frame only carries ``deviceSn`` + battery-ish keys.
        """
        sources: list[Any] = [
            payload.get(PAYLOAD_DEVICE),
            payload.get(PAYLOAD_DISCOVERY),
        ]
        if device_id is not None:
            index_entry = self._device_index.get(device_id) or {}
            sources.append(index_entry.get(PAYLOAD_DEVICE_META))
            data_entry = (self.data or {}).get(device_id) or {}
            sources.extend((
                data_entry.get(PAYLOAD_DEVICE),
                data_entry.get(PAYLOAD_DISCOVERY),
            ))
        serials: set[str] = set()
        for source in sources:
            if not isinstance(source, dict):
                continue
            for key in (FIELD_DEVICE_SN, FIELD_DEV_SN, FIELD_SN):
                value = source.get(key)
                if value:
                    serials.add(str(value))
        return serials

    def _drop_head_unit_packs(
        self,
        packs: list[dict[str, Any]],
        device_id: str | None,
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Remove the head unit from an add-on battery-pack list.

        Its own battery values are exposed on the main device (main-battery SOC
        and cell temperature); keeping it here produced a duplicate
        "additional battery" device whose entities never received values.
        """
        serials = self._head_unit_serials(device_id, payload)
        if not serials:
            return packs
        # Some multi-pack MQTT frames repeat the parent serial on every row.
        # Their ordered rows are packs, not copies of the head unit.
        if len(packs) > 1 and all(
            battery_pack_serial(pack) in serials for pack in packs
        ):
            return [
                {
                    key: value
                    for key, value in pack.items()
                    if key not in {FIELD_DEVICE_SN, FIELD_DEV_SN, FIELD_SN}
                }
                for pack in packs
            ]
        kept = [
            pack
            for pack in packs
            if str(battery_pack_serial(pack) or "") not in serials
        ]
        if len(kept) != len(packs):
            _LOGGER.debug(
                "Jackery: dropped head unit from battery-pack list for %s "
                "(main serials: %s)",
                device_id,
                sorted(serials),
            )
        return kept

    @classmethod
    def _merge_subdevice_lists_by_sn(
        cls,
        current: object,
        updates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Merge generic subdevice telemetry by ``deviceSn`` when available."""
        return merge_subdevice_lists_by_sn(current, updates)

    @classmethod
    def _merge_smart_plug_lists(
        cls,
        current: object,
        updates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Merge incremental smart-plug telemetry by ``deviceSn``.

        Mirrors the battery-pack merge contract but without the 5-pack cap
        and without stale-eviction (plug presence is driven by the system
        accessories list, not by silence). Plug payloads from
        ``UploadSubDeviceGroupProperty`` (cmd=110, actionId=3032) carry
        ``switchSta``, ``sysSwitch``, ``inPw``, ``outPw``, ``socketPri``,
        ``wip``, ``deviceSn`` and friends per PlugSub.smali. Keep older
        fields when an incremental packet only refreshes power values.
        """
        return merge_smart_plug_lists(current, updates)

    @staticmethod
    def _resolve_device_id_from_payload(payload: dict[str, Any]) -> str | None:
        """Pick the parent device id from a coordinator payload slice."""
        return resolve_device_id_from_payload(payload)

    @callback
    def set_battery_pack_identity_override(
        self,
        parent_device_id: str,
        pack_index: int,
        serial: str | None,
    ) -> None:
        """Freeze one pack's registry identity for this coordinator session."""
        self._battery_pack_identity_overrides[parent_device_id, pack_index] = (
            battery_pack_serial({FIELD_DEVICE_SN: serial})
        )

    def battery_pack_identity_serial(
        self,
        parent_device_id: str,
        pack_index: int,
    ) -> str | None:
        """Return the frozen or currently observed serial for one pack index."""
        identity = (parent_device_id, pack_index)
        if identity in self._battery_pack_identity_overrides:
            return self._battery_pack_identity_overrides[identity]
        serial = self.battery_pack_observed_serial(parent_device_id, pack_index)
        if serial is None:
            return None
        payload = (self.data or {}).get(parent_device_id)
        if not isinstance(payload, dict):
            return None
        packs = payload.get(PAYLOAD_BATTERY_PACKS)
        if not isinstance(packs, list) or not packs:
            packs = subdevice_accessories(
                payload, dev_type=SUBDEVICE_DEV_TYPE_BATTERY_PACK
            )
        ordered = sorted_battery_pack_payloads(packs)
        serial_key = stable_subdevice_key("battery_pack", serial, pack_index)
        if any(
            frozen_parent_id == parent_device_id
            and frozen_index != pack_index
            and frozen_serial is not None
            and stable_subdevice_key("battery_pack", frozen_serial, frozen_index)
            == serial_key
            for (
                frozen_parent_id,
                frozen_index,
            ), frozen_serial in self._battery_pack_identity_overrides.items()
        ):
            return None
        matching_serials = sum(
            stable_subdevice_key(
                "battery_pack",
                battery_pack_serial(pack),
                index,
            )
            == serial_key
            for index, pack in enumerate(ordered, start=1)
            if battery_pack_serial(pack) is not None
        )
        return serial if matching_serials == 1 else None

    def battery_pack_observed_serial(
        self,
        parent_device_id: str,
        pack_index: int,
    ) -> str | None:
        """Return the current payload serial without applying registry overrides."""
        if pack_index < 1:
            return None
        payload = (self.data or {}).get(parent_device_id)
        if not isinstance(payload, dict):
            return None
        packs = payload.get(PAYLOAD_BATTERY_PACKS)
        if not isinstance(packs, list) or not packs:
            packs = subdevice_accessories(
                payload, dev_type=SUBDEVICE_DEV_TYPE_BATTERY_PACK
            )
        ordered = sorted_battery_pack_payloads(packs)
        try:
            return battery_pack_serial(ordered[pack_index - 1])
        except IndexError:
            return None

    async def _async_enrich_battery_pack_ota(
        self,
        device_id: str,
        packs: list[dict[str, Any]],
        main_device_sn: str | None,
        *,
        fetch_missing: bool = True,
    ) -> bool:
        """Attach per-pack OTA metadata for packs learned through MQTT.

        Jackery exposes addon battery live data via MQTT BatteryPackSub, but
        firmware versions are read through /v1/device/ota/list by deviceSn.
        """
        if not packs:
            return False

        per_dev = self._slow_cache.setdefault(f"dev:{device_id}", {})
        now = time.monotonic()
        tasks: list[Any] = []
        task_meta: list[tuple[int, str, str]] = []
        changed = False

        for idx, pack in enumerate(packs[:5]):
            pack_sn = (
                pack.get(FIELD_DEVICE_SN)
                or pack.get(FIELD_DEV_SN)
                or pack.get(FIELD_SN)
            )
            if not pack_sn:
                continue
            pack_sn = str(pack_sn)
            if main_device_sn and pack_sn == str(main_device_sn):
                continue

            cache_key = f"pack_ota:{pack_sn}"
            cached = per_dev.get(cache_key)
            if cached and now - cached[0] < self._price_config_interval_sec:
                cached_ota = cached[1]
                if isinstance(cached_ota, dict):
                    before = dict(packs[idx])
                    self._merge_pack_ota(packs[idx], cached_ota)
                    changed = changed or packs[idx] != before
                continue

            if not fetch_missing:
                continue
            tasks.append(self.api.async_get_ota_info(pack_sn))
            task_meta.append((idx, pack_sn, cache_key))

        if not tasks:
            return changed

        results = await asyncio.gather(*tasks, return_exceptions=True)
        for (idx, pack_sn, cache_key), res in zip(task_meta, results, strict=False):
            if isinstance(res, JackeryAuthError):
                _LOGGER.debug(
                    "Jackery battery-pack OTA metadata auth-rejected for %s; "
                    "using cached/default OTA metadata while live HTTP polling "
                    "remains authoritative: %s",
                    pack_sn,
                    exception_debug_message(res),
                )
                per_dev[cache_key] = (now, {})
                continue
            if isinstance(res, Exception):
                _LOGGER.debug("Pack OTA fetch failed for %s: %s", pack_sn, res)
                per_dev[cache_key] = (now, {})
                continue
            if not isinstance(res, dict) or not res:
                per_dev[cache_key] = (now, {})
                continue
            per_dev[cache_key] = (now, res)
            before = dict(packs[idx])
            self._merge_pack_ota(packs[idx], res)
            changed = changed or packs[idx] != before
        return changed

    def _battery_pack_ota_fetch_due(self, device_id: str) -> bool:
        """Return True when at least one known pack serial needs OTA refresh."""
        payload = (self.data or {}).get(device_id) or {}
        packs = payload.get(PAYLOAD_BATTERY_PACKS)
        if not isinstance(packs, list):
            return False
        main_device_sn = self._resolve_device_sn(device_id)
        per_dev = self._slow_cache.setdefault(f"dev:{device_id}", {})
        now = time.monotonic()
        for pack in packs[:5]:
            if not isinstance(pack, dict):
                continue
            pack_sn = (
                pack.get(FIELD_DEVICE_SN)
                or pack.get(FIELD_DEV_SN)
                or pack.get(FIELD_SN)
            )
            if not pack_sn:
                continue
            pack_sn = str(pack_sn)
            if main_device_sn and pack_sn == str(main_device_sn):
                continue
            cached = per_dev.get(f"pack_ota:{pack_sn}")
            if cached is None or now - cached[0] >= self._price_config_interval_sec:
                return True
        return False

    def _device_enrichment_cache_stale(self, device_id: str) -> bool:
        """Return True when a supplementary L5 enrichment cache went stale.

        Covers the smart-plug / meter-head socket-statistic caches (TTL =
        slow-metric interval). The critical path serves these ``stale_ok=True``;
        this signal
        lets the background pass re-fetch them off the critical path so the
        stale value is not served indefinitely. Cold enrichment caches are
        seeded with expired empty values on the critical path, so the first real
        fetch also happens in the background.
        """
        now = time.monotonic()
        for suffix, ttl_sec in (
            (":smart_plug", self._slow_metrics_interval_sec),
            (":meter_head", self._slow_metrics_interval_sec),
        ):
            per_dev = self._slow_cache.get(f"dev:{device_id}{suffix}")
            if not per_dev:
                continue
            if any(now - ts >= ttl_sec for ts, _ in per_dev.values()):
                return True
        return False

    def _schedule_battery_pack_ota_enrichment(self, device_id: str) -> None:
        """Refresh per-pack OTA metadata without blocking the poll cycle."""
        if self._shutdown_started:
            return
        if not self._battery_pack_ota_fetch_due(device_id):
            return
        task = self._battery_pack_ota_tasks.get(device_id)
        if task is not None and not task.done():
            return
        self._battery_pack_ota_tasks[device_id] = self._create_entry_background_task(
            self._async_refresh_battery_pack_ota(device_id),
            name=f"{DOMAIN}_battery_pack_ota_{device_id}",
        )

    async def _async_refresh_battery_pack_ota(self, device_id: str) -> None:
        """Fetch per-pack OTA metadata and push a partial coordinator update."""
        try:  # ruff: ignore[too-many-statements-in-try-clause]  # One partial-update transaction shares one failure boundary.
            payload = (self.data or {}).get(device_id) or {}
            packs = payload.get(PAYLOAD_BATTERY_PACKS)
            if not isinstance(packs, list) or not packs:
                return
            working_packs = [dict(pack) for pack in packs if isinstance(pack, dict)]
            if not working_packs:
                return
            changed = await self._async_enrich_battery_pack_ota(
                device_id,
                working_packs,
                self._resolve_device_sn(device_id),
                fetch_missing=True,
            )
            if not changed or not self.data or device_id not in self.data:
                return
            new_data = dict(self.data)
            entry = dict(new_data[device_id])
            entry[PAYLOAD_BATTERY_PACKS] = self._merge_battery_pack_ota_lists(
                entry.get(PAYLOAD_BATTERY_PACKS),
                working_packs,
            )
            new_data[device_id] = entry
            self._push_partial_update(new_data)
        except ConfigEntryAuthFailed as err:
            self.defer_background_auth_failure(err)
        except BACKGROUND_TASK_ERRORS as err:
            _LOGGER.debug("Jackery pack OTA background refresh failed: %s", err)
        finally:
            current = self._battery_pack_ota_tasks.get(device_id)
            if current is asyncio.current_task():
                self._battery_pack_ota_tasks.pop(device_id, None)

    @staticmethod
    def _merge_pack_ota(pack: dict[str, Any], ota: dict[str, Any]) -> None:
        """Merge OTA metadata fields into a battery pack dict in-place."""
        merge_pack_ota(pack, ota)

    @staticmethod
    def _merge_battery_pack_ota_lists(
        current: object,
        ota_updates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Merge static OTA fields into packs without touching last-seen state."""
        return merge_battery_pack_ota_lists(current, ota_updates)

    @classmethod
    def _smart_meter_accessory_device_id(cls, source: dict[str, Any]) -> str | None:
        """Return the app's subDeviceId for CT statistic endpoints."""
        return smart_meter_accessory_device_id(source)

    @classmethod
    def has_smart_meter_accessory(cls, payload: dict[str, Any]) -> bool:
        """Return True when discovery metadata contains a CT/smart meter accessory."""
        return has_smart_meter_accessory(payload)

    @classmethod
    def _has_meter_head_accessory(cls, payload: dict[str, Any]) -> bool:
        """Return True when discovery or a prior MQTT reply mentions a meter head."""
        return has_meter_head_accessory(payload)

    @classmethod
    def _has_smart_plug_accessory(cls, payload: dict[str, Any]) -> bool:
        """Return True when discovery or a prior MQTT reply mentions a smart plug.

        Used by ``_async_query_subdevices_for_missing`` to gate the
        ``READ_SUB_DEVICE_SOCKET`` query so accounts without plugs do not
        emit a useless MQTT publish on every cycle. Sources scanned, in order:

        - ``accessories`` entries with ``devType == SUBDEVICE_DEV_TYPE_SOCKET``
          (the Jackery app's ``HomeSubDeviceType.SOCKET`` ordinal)
        - Cached ``smart_plugs`` payload bucket from a previous MQTT reply
        """
        return has_smart_plug_accessory(payload)

    @classmethod
    def _subdevice_identity_values(cls, item: Mapping[str, Any]) -> set[str]:
        """Return matching identities used across system-list and Shelly APIs."""
        return subdevice_identity_values(item)

    @classmethod
    def _entry_subdevice_candidates(
        cls,
        entry: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Return known accessory dictionaries for one coordinator entry."""
        return entry_subdevice_candidates(entry)

    @classmethod
    def _shelly_cloud_device_matches_entry(
        cls,
        entry: dict[str, Any],
        shelly_device: Mapping[str, Any],
    ) -> bool:
        """Return True when a Shelly Cloud device belongs to the entry."""
        return shelly_cloud_device_matches_entry(entry, shelly_device)

    def _merge_shelly_cloud_item(
        self,
        entry: dict[str, Any],
        source: Mapping[str, Any],
        *,
        fill_only: bool = False,
    ) -> bool:
        """Merge a Shelly Cloud device/realtime payload into CT or socket buckets."""
        return merge_shelly_cloud_item(
            entry,
            source,
            rejection_callback=self.record_schema_rejection,
            fill_only=fill_only,
        )

    @classmethod
    def _subdevice_stat_id(
        cls,
        payload: dict[str, Any],
        subdevice: dict[str, Any],
        *,
        dev_type: int,
    ) -> str | None:
        """Resolve the accessory id needed by app statistic endpoints.

        MQTT subdevice bodies are keyed by serial number while app HTTP
        statistic endpoints use the accessory's cloud device id. Discovery
        usually carries both, so match by serial first and fall back to the
        single accessory of that type when there is no ambiguity.
        """
        return subdevice_stat_id(payload, subdevice, dev_type=dev_type)

    def _local_timezone(self) -> tzinfo:
        """Return the Home Assistant local timezone for app-period math."""
        timezone = dt_util.get_time_zone(self.hass.config.time_zone)
        return timezone or dt_util.DEFAULT_TIME_ZONE

    def _local_now(self) -> datetime:
        """Return Home Assistant local wall-clock time."""
        return dt_util.now(self._local_timezone())

    def _local_today(self) -> date:
        """Return Home Assistant local date for app period requests."""
        return self._local_now().date()

    def _trend_query_kwargs(self, date_type: str) -> dict[str, str]:
        """Return Jackery-app style trend query kwargs.

        PROTOCOL.md §2 requires explicit app ranges:
        day=today, week=Monday..Sunday, month=first..last, year=Jan 1..Dec 31.
        Using today..today with ``dateType=month/year`` can return partial
        day-like totals on some accounts.
        """
        return app_period_request_kwargs(date_type, today=self._local_today())

    @staticmethod
    def _app_period_section(prefix: str, date_type: str) -> str:
        """Return the normalized payload key for documented app period sections."""
        return app_period_section(prefix, date_type)

    @staticmethod
    def _reconcile_compact_today_local_energy(
        entry: dict[str, Any],
        compact: dict[str, Any],
        provenance: dict[str, Any],
    ) -> bool:
        """Apply documented local lifetime-delta fallbacks to compact totals."""
        local_source = entry.get(PAYLOAD_LOCAL_DAILY_ENERGY)
        local = local_source if isinstance(local_source, dict) else {}
        changed = False
        for compact_key, local_key in (
            (APP_STAT_TODAY_SOLAR_ENERGY, APP_DEVICE_STAT_PV_ENERGY),
            (APP_STAT_TODAY_GRID_IMPORT_ENERGY, APP_DEVICE_STAT_ONGRID_INPUT),
            (APP_STAT_TODAY_BATTERY_ENERGY, APP_DEVICE_STAT_BATTERY_DISCHARGE),
        ):
            local_units = safe_float(local.get(local_key))
            candidate = (
                None
                if local_units is None
                else local_units / JACKERY_LIVE_ENERGY_UNITS_PER_KWH
            )
            current = safe_float(compact.get(compact_key))
            # A present local PV counter at zero is an observed overnight
            # day total, not a missing cloud value. Keep this narrow: other
            # compact counters retain the stricter positive-delta rule.
            observed_zero_solar = (
                compact_key == APP_STAT_TODAY_SOLAR_ENERGY
                and current in {None, 0}
                and candidate == 0
            )
            current_provenance = provenance.get(compact_key)
            provenance_local_key = (
                current_provenance.get("source_key")
                if isinstance(current_provenance, dict)
                else None
            )
            live_properties = entry.get(PAYLOAD_PROPERTIES)
            local_live_confirmed = (
                isinstance(provenance_local_key, str)
                and isinstance(live_properties, dict)
                and live_properties.get(provenance_local_key) is not None
            )
            device_stat_without_live_confirmation = (
                isinstance(current_provenance, dict)
                and current_provenance.get("source_section") == PAYLOAD_DEVICE_STATISTIC
                and not local_live_confirmed
            )
            if not device_stat_without_live_confirmation and (
                local_period_total_supersedes_cloud(current, candidate)
                or observed_zero_solar
            ):
                compact[compact_key] = candidate
                provenance[compact_key] = {
                    "source_section": PAYLOAD_LOCAL_DAILY_ENERGY,
                    "source_key": local_key,
                    "fallback": "local_lifetime_delta",
                }
                changed = True
        return changed

    @staticmethod
    def _positive_today_http_candidate(
        entry: dict[str, Any],
        candidates: tuple[tuple[str, str], ...],
    ) -> tuple[float, str, str] | None:
        """Return the first positive documented HTTP day-total candidate."""
        for section_key, stat_key in candidates:
            source = entry.get(section_key)
            if not isinstance(source, dict):
                continue
            value = safe_float(source.get(stat_key))
            if value is not None and value > 0:
                return value, section_key, stat_key
        return None

    @staticmethod
    def _corroborated_today_http_zero_candidate(
        entry: dict[str, Any],
        candidates: tuple[tuple[str, str], ...],
    ) -> tuple[float, str, str] | None:
        """Return zero only when two independent HTTP/App sections report it."""
        observations: list[tuple[float, str, str]] = []
        for section_key, stat_key in candidates:
            source = entry.get(section_key)
            if not isinstance(source, dict):
                continue
            value = safe_float(source.get(stat_key))
            if value == 0:
                observations.append((value, section_key, stat_key))
        return (
            observations[0]
            if len(observations) >= _MIN_CORROBORATING_OBSERVATIONS
            else None
        )

    @staticmethod
    def _reconcile_compact_today_http_energy(
        entry: dict[str, Any],
        compact: dict[str, Any],
        provenance: dict[str, Any],
    ) -> bool:
        """Restore HTTP/App day totals only when they supersede local deltas."""
        changed = False
        for compact_key, candidates in (
            (
                APP_STAT_TODAY_SOLAR_ENERGY,
                (
                    (PAYLOAD_STATISTIC, APP_STAT_TODAY_GENERATION),
                    (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_PV_ENERGY),
                    (
                        f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}",
                        APP_STAT_TOTAL_SOLAR_ENERGY,
                    ),
                ),
            ),
            (
                APP_STAT_TODAY_BATTERY_ENERGY,
                (
                    (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_BATTERY_DISCHARGE),
                    (PAYLOAD_STATISTIC, APP_STAT_TODAY_BATTERY_DISCHARGE),
                    (
                        f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}",
                        APP_STAT_TOTAL_DISCHARGE,
                    ),
                ),
            ),
            (
                APP_STAT_TODAY_GRID_IMPORT_ENERGY,
                (
                    (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_ONGRID_INPUT),
                    (
                        f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}",
                        APP_STAT_TOTAL_IN_GRID_ENERGY,
                    ),
                ),
            ),
        ):
            current_provenance = provenance.get(compact_key)
            local_provenance = (
                isinstance(current_provenance, dict)
                and current_provenance.get("source_section")
                == PAYLOAD_LOCAL_DAILY_ENERGY
            )
            candidate = JackerySolarVaultCoordinator._positive_today_http_candidate(
                entry,
                candidates,
            )
            if candidate is None:
                zero_candidate_fn = (
                    JackerySolarVaultCoordinator._corroborated_today_http_zero_candidate
                )
                zero_candidate = zero_candidate_fn(
                    entry,
                    candidates,
                )
                current = safe_float(compact.get(compact_key))
                if zero_candidate is None or (current is not None and current >= 0):
                    continue
                value, source_section, source_key = zero_candidate
                compact[compact_key] = value
                provenance[compact_key] = {
                    "source_section": source_section,
                    "source_key": source_key,
                    "fallback": "corroborated_http_day_zero",
                }
                changed = True
                continue
            value, source_section, source_key = candidate
            current = safe_float(compact.get(compact_key))
            if local_provenance:
                local_provenance_data = cast("dict[str, Any]", current_provenance)
                local_key = local_provenance_data.get("source_key")
                live_properties = entry.get(PAYLOAD_PROPERTIES)
                local_live_confirmed = (
                    isinstance(local_key, str)
                    and isinstance(live_properties, dict)
                    and live_properties.get(local_key) is not None
                )
                if local_live_confirmed and not local_period_total_supersedes_cloud(
                    current, value
                ):
                    continue
                if (
                    not local_live_confirmed
                    and current is not None
                    and current >= value
                    and current < value * JACKERY_LIVE_ENERGY_UNITS_PER_KWH
                ):
                    # A modest local lead is normal within the open day. Only
                    # the exact raw-unit-scale class of mismatch may be lowered
                    # without a current lifetime-counter corroboration.
                    continue
            elif current is not None and current >= value:
                continue
            compact[compact_key] = value
            provenance[compact_key] = {
                "source_section": source_section,
                "source_key": source_key,
                "fallback": "documented_http_day_total",
            }
            changed = True
        return changed

    @staticmethod
    def _reconcile_compact_today_home_energy(
        entry: dict[str, Any],
        compact: dict[str, Any],
        provenance: dict[str, Any],
        *,
        today: date,
    ) -> bool:
        """Apply documented HTTP day/month home-trend fallbacks."""
        changed = False
        home_source = entry.get(PAYLOAD_HOME_TRENDS)
        home_candidate = (
            safe_float(home_source.get(APP_STAT_TOTAL_HOME_ENERGY))
            if isinstance(home_source, dict)
            else None
        )
        current = safe_float(compact.get(APP_STAT_TODAY_HOME_LOAD_ENERGY))
        if (
            home_candidate is not None
            and home_candidate > 0
            and (current is None or home_candidate > current)
        ):
            compact[APP_STAT_TODAY_HOME_LOAD_ENERGY] = home_candidate
            provenance[APP_STAT_TODAY_HOME_LOAD_ENERGY] = {
                "source_section": PAYLOAD_HOME_TRENDS,
                "source_key": APP_STAT_TOTAL_HOME_ENERGY,
                "fallback": "documented_http_fallback",
            }
            changed = True

        month_section = app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_MONTH)
        month_source = entry.get(month_section)
        month_candidate = next(
            (
                point.value
                for point in trend_series_points(
                    month_source if isinstance(month_source, dict) else {},
                    month_section,
                    APP_STAT_TOTAL_HOME_ENERGY,
                    today=today,
                )
                if point.start_date == today
            ),
            None,
        )
        current = safe_float(compact.get(APP_STAT_TODAY_HOME_LOAD_ENERGY))
        if (
            month_candidate is not None
            and month_candidate > 0
            and (current is None or month_candidate > current)
        ):
            compact[APP_STAT_TODAY_HOME_LOAD_ENERGY] = month_candidate
            provenance[APP_STAT_TODAY_HOME_LOAD_ENERGY] = {
                "source_section": month_section,
                "source_key": APP_STAT_TOTAL_HOME_ENERGY,
                "fallback": "current_month_bucket",
            }
            changed = True
        return changed

    @staticmethod
    def _reconcile_compact_today_energy(
        entry: dict[str, Any],
        *,
        today: date,
    ) -> None:
        """Reconcile direct compact-day observations with documented fresher sources.

        App 2.4.0 can return zero placeholders from ``device/stat/today`` while
        its same-cycle trend or lifetime-delta DTO already contains the current
        day total. ``SENSOR_SOURCE_PATHS.md`` maps ``dh`` to the HTTP day/month
        home trends and maps ``ds``/``dg``/``de`` to the corresponding local
        lifetime-counter deltas. Direct positive values remain observed. Zero is
        published only after a
        second independent documented source confirms the same zero; a strictly
        greater positive candidate may supersede either value and a fresher
        compact scalar is never reduced.
        """
        compact_source = entry.get(APP_SECTION_TODAY_ENERGY)
        compact = dict(compact_source) if isinstance(compact_source, dict) else {}
        provenance_source = compact.get(APP_TODAY_ENERGY_SOURCE_META)
        provenance = (
            dict(provenance_source) if isinstance(provenance_source, dict) else {}
        )
        zero_confirmations: dict[str, tuple[tuple[str, str], ...]] = {
            APP_STAT_TODAY_SOLAR_ENERGY: (
                (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_PV_ENERGY),
                (PAYLOAD_STATISTIC, APP_STAT_TODAY_GENERATION),
                (PAYLOAD_LOCAL_DAILY_ENERGY, APP_DEVICE_STAT_PV_ENERGY),
                (
                    f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}",
                    APP_STAT_TOTAL_SOLAR_ENERGY,
                ),
            ),
            APP_STAT_TODAY_GRID_IMPORT_ENERGY: (
                (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_ONGRID_INPUT),
                (PAYLOAD_LOCAL_DAILY_ENERGY, APP_DEVICE_STAT_ONGRID_INPUT),
                (
                    f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}",
                    APP_STAT_TOTAL_IN_GRID_ENERGY,
                ),
            ),
            APP_STAT_TODAY_HOME_LOAD_ENERGY: (
                (PAYLOAD_HOME_TRENDS, APP_STAT_TOTAL_HOME_ENERGY),
                (
                    f"{APP_SECTION_HOME_STAT}_{DATE_TYPE_DAY}",
                    APP_STAT_TOTAL_HOME_ENERGY,
                ),
            ),
            APP_STAT_TODAY_BATTERY_ENERGY: (
                (PAYLOAD_DEVICE_STATISTIC, APP_DEVICE_STAT_BATTERY_DISCHARGE),
                (PAYLOAD_STATISTIC, APP_STAT_TODAY_BATTERY_DISCHARGE),
                (PAYLOAD_LOCAL_DAILY_ENERGY, APP_DEVICE_STAT_BATTERY_DISCHARGE),
                (
                    f"{APP_SECTION_BATTERY_STAT}_{DATE_TYPE_DAY}",
                    APP_STAT_TOTAL_DISCHARGE,
                ),
            ),
        }
        changed = False
        for stat_key, confirmation_sources in zero_confirmations.items():
            compact_value = safe_float(compact.get(stat_key))
            if (
                compact_value is None
                or compact_value < 0
                or isinstance(provenance.get(stat_key), dict)
            ):
                continue
            zero_confirmed = compact_value > 0 or any(
                isinstance((source := entry.get(section_key)), dict)
                and safe_float(source.get(source_key)) == 0
                for section_key, source_key in confirmation_sources
            )
            if not zero_confirmed:
                continue
            provenance[stat_key] = {
                "source_section": APP_SECTION_TODAY_ENERGY,
                "source_key": stat_key,
                "fallback": "direct_http_today_total",
            }
            changed = True
        changed |= JackerySolarVaultCoordinator._reconcile_compact_today_http_energy(
            entry,
            compact,
            provenance,
        )
        changed |= JackerySolarVaultCoordinator._reconcile_compact_today_local_energy(
            entry,
            compact,
            provenance,
        )
        changed |= JackerySolarVaultCoordinator._reconcile_compact_today_home_energy(
            entry,
            compact,
            provenance,
            today=today,
        )
        if changed:
            compact[APP_TODAY_ENERGY_SOURCE_META] = provenance
            entry[APP_SECTION_TODAY_ENERGY] = compact

    def _needs_year_month_backfill(
        self,
        payload: dict[str, Any],
        prefix: str,
        stat_keys: tuple[str, ...],
        *,
        today: date,
    ) -> bool:
        """Return whether a year section needs historical month fetches."""
        section = self._app_period_section(prefix, DATE_TYPE_YEAR)
        source = payload.get(section)
        if not isinstance(source, dict):
            return False
        return year_payload_appears_current_month_only(
            source,
            section,
            stat_keys,
            current_month=today.month,
        ) or year_payload_omits_earlier_months(
            source,
            section,
            stat_keys,
            current_month=today.month,
        )

    def _apply_local_property_patch(
        self,
        device_id: str,
        updates: dict[str, Any],
    ) -> None:
        if not updates or not self.data or device_id not in self.data:
            return
        clean_updates = sanitize_main_properties(updates)
        active = self._active_property_overrides(device_id)
        active.update(clean_updates)
        self._property_overrides[device_id] = (time.monotonic(), active)
        new_data = dict(self.data)
        entry = dict(new_data[device_id])
        props = sanitize_main_properties(entry.get(PAYLOAD_PROPERTIES) or {})
        props = merge_dict_values(props, clean_updates)
        entry[PAYLOAD_PROPERTIES] = props
        new_data[device_id] = entry
        self._push_partial_update(new_data)

    def _apply_local_system_patch(
        self,
        device_id: str,
        updates: dict[str, Any],
    ) -> None:
        """Mirror app system metadata writes into coordinator data."""
        if not updates or not self.data or device_id not in self.data:
            return
        self._patch_device_index_system_meta(device_id, updates)
        new_data = dict(self.data)
        entry = dict(new_data[device_id])
        system = dict(entry.get(PAYLOAD_SYSTEM) or {})
        system.update(updates)
        entry[PAYLOAD_SYSTEM] = system
        system_meta = dict(entry.get(PAYLOAD_SYSTEM_META) or {})
        if system_meta:
            system_meta.update(updates)
            entry[PAYLOAD_SYSTEM_META] = system_meta
        new_data[device_id] = entry
        self._push_partial_update(new_data)

    def _patch_device_index_system_meta(
        self,
        device_id: str,
        updates: dict[str, Any],
    ) -> None:
        """Persist accepted live system fields in the HTTP rebuild baseline."""
        index = self._device_index.get(device_id)
        if not isinstance(index, dict) or not updates:
            return
        system_meta = dict(index.get(PAYLOAD_SYSTEM_META) or {})
        system_meta.update(updates)
        index[PAYLOAD_SYSTEM_META] = system_meta

    def _apply_local_system_name_patch(self, system_id: str, new_name: str) -> None:
        """Mirror a system rename into every matching coordinator payload."""
        if not self.data:
            return
        updates: dict[str, dict[str, Any]] = {}
        for device_id, entry in self.data.items():
            matched = False
            next_entry = dict(entry)
            for section_name in (PAYLOAD_SYSTEM, PAYLOAD_SYSTEM_META):
                section = next_entry.get(section_name)
                if not isinstance(section, dict):
                    continue
                section_id = section.get(FIELD_ID) or section.get(FIELD_SYSTEM_ID)
                if str(section_id or "") != str(system_id):
                    continue
                next_section = dict(section)
                next_section[FIELD_SYSTEM_NAME] = new_name
                next_entry[section_name] = next_section
                matched = True
            if matched:
                updates[device_id] = next_entry
        if updates:
            new_data = dict(self.data)
            new_data.update(updates)
            self._push_partial_update(new_data)

    def _apply_local_device_name_patch(self, device_id: str, new_name: str) -> None:
        """Mirror a device rename into coordinator metadata and live payload."""
        if not self.data or device_id not in self.data:
            return
        index = self._device_index.get(device_id)
        if isinstance(index, dict):
            meta = dict(index.get(PAYLOAD_DEVICE_META) or {})
            if meta:
                meta[FIELD_DEVICE_NAME] = new_name
                index[PAYLOAD_DEVICE_META] = meta

        entry = dict(self.data[device_id])
        for section_name in (
            PAYLOAD_DEVICE,
            PAYLOAD_DISCOVERY,
            PAYLOAD_SYSTEM,
            PAYLOAD_SYSTEM_META,
        ):
            section = entry.get(section_name)
            if not isinstance(section, dict):
                continue
            next_section = dict(section)
            next_section[FIELD_DEVICE_NAME] = new_name
            entry[section_name] = next_section
        props = sanitize_main_properties(entry.get(PAYLOAD_PROPERTIES) or {})
        props[FIELD_WNAME] = new_name
        entry[PAYLOAD_PROPERTIES] = props
        new_data = dict(self.data)
        new_data[device_id] = entry
        self._push_partial_update(new_data)

    def _invalidate_system_cache(self, system_id: str | None, *cache_keys: str) -> None:
        """Drop stale slow-cache entries after write endpoints."""
        if not system_id:
            return
        per_system = self._slow_cache.get(str(system_id))
        if not per_system:
            return
        for cache_key in cache_keys:
            per_system.pop(cache_key, None)

    def _apply_local_price_patch(
        self,
        device_id: str,
        updates: dict[str, Any],
    ) -> None:
        if not updates or not self.data or device_id not in self.data:
            return
        self._price_overrides[device_id] = (time.monotonic(), dict(updates))
        new_data = dict(self.data)
        entry = dict(new_data[device_id])
        price = dict(entry.get(PAYLOAD_PRICE) or {})
        price = merge_present_dict_values(price, updates)
        entry[PAYLOAD_PRICE] = price
        new_data[device_id] = entry
        self._push_partial_update(new_data)

    def _apply_local_weather_plan_patch(
        self,
        device_id: str,
        updates: dict[str, Any],
    ) -> None:
        if not updates or not self.data or device_id not in self.data:
            return
        new_data = dict(self.data)
        entry = dict(new_data[device_id])
        weather = dict(entry.get(PAYLOAD_WEATHER_PLAN) or {})
        weather = merge_present_dict_values(weather, updates)
        entry[PAYLOAD_WEATHER_PLAN] = weather
        new_data[device_id] = entry
        self._push_partial_update(new_data)

    def _schedule_ble_partial_update(
        self,
        device_id: str,
        updated_payload: dict[str, Any],
        *,
        observed_at: datetime | None = None,
    ) -> bool:
        """Commit every accepted BLE frame immediately through the coordinator."""
        allow_shutdown_drain = bool(getattr(self, "_ble_shutdown_drain_active", False))
        if self._shutdown_started and not allow_shutdown_drain:
            return False
        current = (self.data or {}).get(device_id)
        if isinstance(current, dict) and current == updated_payload:
            return False
        partial_update = changed_dict_values(
            current if isinstance(current, dict) else {},
            updated_payload,
        )
        if not partial_update or not _has_non_freshness_change(partial_update):
            return False
        return self._push_partial_update(
            {device_id: partial_update},
            source=TransportSource.BLE,
            observed_at=observed_at,
            allow_during_shutdown=allow_shutdown_drain,
        )

    def _transport_partial_update_base(
        self,
        device_id: str,
    ) -> dict[str, Any] | None:
        """Return a committed or cache-derived base for any Layer-5 ingest."""
        current = (self.data or {}).get(device_id)
        if isinstance(current, dict):
            return current
        cached = self._device_index.get(device_id)
        if not isinstance(cached, dict):
            return None
        device_meta = cached.get(PAYLOAD_DEVICE_META)
        system_meta = cached.get(PAYLOAD_SYSTEM_META)
        return {
            PAYLOAD_DEVICE: {},
            PAYLOAD_PROPERTIES: {},
            PAYLOAD_HTTP_PROPERTIES: {},
            PAYLOAD_SYSTEM: (
                copy.deepcopy(system_meta) if isinstance(system_meta, dict) else {}
            ),
            PAYLOAD_DISCOVERY: (
                copy.deepcopy(device_meta) if isinstance(device_meta, dict) else {}
            ),
        }

    def _ble_partial_update_base(self, device_id: str) -> dict[str, Any] | None:
        """Return the latest committed or cached discovery state for BLE ingest."""
        return self._transport_partial_update_base(device_id)

    def _endpoint_backoff_active(self, key: str, now_monotonic: float) -> bool:
        """Return True when the endpoint key is currently in backoff."""
        state = self._endpoint_backoff.get(key)
        if not isinstance(state, dict):
            return False
        if self._endpoint_backoff_is_energy_key(key) and not state.get("unsupported"):
            return False
        until = safe_float(state.get("until")) or 0.0
        return until > now_monotonic

    def _endpoint_backoff_active_count(self, now_monotonic: float | None = None) -> int:
        """Return the number of slow HTTP endpoint keys currently in backoff."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        active_count = 0
        for key, state in self._endpoint_backoff.items():
            if self._endpoint_backoff_is_energy_key(key):
                continue
            until = safe_float(state.get("until")) or 0.0
            if until > now:
                active_count += 1
        return active_count

    def _slow_cache_slot_refresh_due(
        self,
        cache: dict[str, tuple[float, Any]],
        cache_key: str,
        ttl_sec: int,
        *,
        now: float,
        backoff_key: str | None = None,
    ) -> bool:
        """Return whether one owned cache slot may perform a network refresh."""
        if backoff_key and self._endpoint_backoff_active(backoff_key, now):
            return False
        entry = cache.get(cache_key)
        if entry is None:
            return True
        timestamp = safe_float(entry[0]) or 0.0
        return timestamp <= 0.0 or now - timestamp >= ttl_sec

    def _system_slow_cache_refresh_specs(
        self,
        system_id: str,
    ) -> tuple[tuple[str, int, str | None], ...]:
        """Return cache keys, TTLs and backoffs owned by the system worker."""
        slow_specs: list[tuple[str, int, str | None]] = [
            (PAYLOAD_STATISTIC, self._slow_metrics_interval_sec, None),
            (PAYLOAD_ALARM, self._slow_metrics_interval_sec, None),
        ]
        for section in (
            APP_SECTION_PV_TRENDS,
            APP_SECTION_HOME_TRENDS,
            APP_SECTION_BATTERY_TRENDS,
        ):
            section_keys = [
                {
                    APP_SECTION_PV_TRENDS: PAYLOAD_PV_TRENDS,
                    APP_SECTION_HOME_TRENDS: PAYLOAD_HOME_TRENDS,
                    APP_SECTION_BATTERY_TRENDS: PAYLOAD_BATTERY_TRENDS,
                }[section],
                *(
                    self._app_period_section(section, date_type)
                    for date_type in (DATE_TYPE_WEEK, DATE_TYPE_MONTH, DATE_TYPE_YEAR)
                ),
            ]
            for cache_key in section_keys:
                backoff_key = (
                    f"sys:{system_id}:pv_trends:{cache_key}"
                    if section == APP_SECTION_PV_TRENDS
                    else None
                )
                slow_specs.append((
                    cache_key,
                    self._slow_metrics_interval_sec,
                    backoff_key,
                ))
        slow_specs.extend((
            (
                PAYLOAD_DYNAMIC_PRICE,
                self._price_config_interval_sec,
                f"dynamic_price:{system_id}",
            ),
            (PAYLOAD_PRICE, self._price_config_interval_sec, None),
            (PAYLOAD_PRICE_SOURCES, self._price_config_interval_sec, None),
            (
                PAYLOAD_PRICE_HISTORY_CONFIG,
                self._price_config_interval_sec,
                None,
            ),
        ))
        return tuple(slow_specs)

    def _system_slow_cache_refresh_due(
        self,
        system_id: str,
        *,
        now: float | None = None,
    ) -> bool:
        """Return whether any system-worker-owned cache slot is due."""
        checked_at = time.monotonic() if now is None else now
        cache = self._slow_cache.get(system_id, {})
        return any(
            self._slow_cache_slot_refresh_due(
                cache,
                cache_key,
                ttl_sec,
                now=checked_at,
                backoff_key=backoff_key,
            )
            for cache_key, ttl_sec, backoff_key in (
                self._system_slow_cache_refresh_specs(system_id)
            )
        )

    def _device_slow_cache_refresh_specs(
        self,
        device_id: str,
        *,
        device_sn: str | None,
        system_id: str | None,
    ) -> tuple[tuple[str, int, str | None], ...]:
        """Return cache keys, TTLs and backoffs owned by the device worker."""
        per_device_key = f"dev:{device_id}"
        specs: list[tuple[str, int, str | None]] = [
            (PAYLOAD_DEVICE_STATISTIC, self._slow_metrics_interval_sec, None),
            (PAYLOAD_LOCATION, self._price_config_interval_sec, None),
        ]
        section_specs = (
            (APP_SECTION_PV_STAT, "pv_stat", bool(system_id)),
            (APP_SECTION_BATTERY_STAT, "battery_stat", True),
            (APP_SECTION_HOME_STAT, "home_stat", True),
            (APP_SECTION_CT_STAT, "ct_stat", True),
            (APP_SECTION_EPS_STAT, "eps_stat", True),
            (APP_SECTION_SYMMETRY_STAT, "symmetry_stat", True),
        )
        for section, backoff_suffix, enabled in section_specs:
            if not enabled:
                continue
            specs.extend(
                (
                    self._app_period_section(section, date_type),
                    self._slow_metrics_interval_sec,
                    f"{per_device_key}:{backoff_suffix}:{date_type}",
                )
                for date_type in APP_PERIOD_DATE_TYPES
            )
        if device_sn:
            specs.extend((
                (PAYLOAD_OTA, self._price_config_interval_sec, None),
                (PAYLOAD_BATTERY_PACKS, self._slow_metrics_interval_sec, None),
                (
                    APP_SECTION_TODAY_ENERGY,
                    self._slow_metrics_interval_sec,
                    f"{per_device_key}:today_energy",
                ),
            ))
        return tuple(specs)

    def _device_slow_cache_refresh_due(
        self,
        device_id: str,
        *,
        device_sn: str | None,
        system_id: str | None,
        now: float | None = None,
    ) -> bool:
        """Return whether any device-worker-owned cache slot is due."""
        checked_at = time.monotonic() if now is None else now
        cache = self._slow_cache.get(f"dev:{device_id}", {})
        return any(
            self._slow_cache_slot_refresh_due(
                cache,
                cache_key,
                ttl_sec,
                now=checked_at,
                backoff_key=backoff_key,
            )
            for cache_key, ttl_sec, backoff_key in (
                self._device_slow_cache_refresh_specs(
                    device_id,
                    device_sn=device_sn,
                    system_id=system_id,
                )
            )
        )

    @staticmethod
    def _endpoint_backoff_is_energy_key(key: str) -> bool:
        """Return True for stat/energy endpoint keys that must not be backed off."""
        return any(part in key for part in _ENDPOINT_BACKOFF_ENERGY_KEY_PARTS)

    @staticmethod
    def _endpoint_backoff_delays_for_key(
        key: str,
        code: int | None = None,
    ) -> tuple[int, ...]:
        """Return the retry ladder for an endpoint-backoff key.

        Energy/stat keys use a short ladder capped at two minutes so they retry
        regularly. A ``code=10600`` verdict ("device does not serve this
        endpoint") saturates at the long window immediately instead of walking
        the escalating diagnostic ladder. DNS failures use a moderate ladder.
        Everything else keeps that ladder.
        """
        if code == _ENDPOINT_UNSUPPORTED_API_CODE:
            return _ENDPOINT_BACKOFF_UNSUPPORTED_DELAYS_SEC
        if JackerySolarVaultCoordinator._endpoint_backoff_is_energy_key(key):
            return _ENDPOINT_BACKOFF_ENERGY_DELAYS_SEC
        if code == _ENDPOINT_BACKOFF_TIMEOUT_CODE:
            return _ENDPOINT_BACKOFF_TIMEOUT_DELAYS_SEC
        # DNS failures get their own ladder (code is checked via error message)
        if "dns" in key.lower():
            return _ENDPOINT_BACKOFF_DNS_DELAYS_SEC
        return _ENDPOINT_BACKOFF_DELAYS_SEC

    @staticmethod
    def _is_backoffable_timeout(backoff_key: str | None, err: JackeryError) -> bool:
        """Return True for a Shelly-realtime endpoint that timed out.

        Timeouts carry no cloud error code, so ``_endpoint_backoff_note_failure``
        never records them. Scope a timeout backoff strictly to the Shelly
        realtime enrichment key so a persistently unreachable third-party device
        stops being re-polled every cycle; the primary HTTP path and every other
        enrichment cache keep their normal retry cadence.
        """
        if (
            backoff_key is not None
            and backoff_key.startswith(_SHELLY_REALTIME_BACKOFF_PREFIX)
            and isinstance(err.__cause__, TimeoutError)
        ):
            return True

        # Also back off for DNS resolution failures on the Jackery cloud endpoint.
        # These are transient network issues that should not be hammered every cycle.
        if (
            backoff_key is not None
            and "dns" in str(err).lower()
            and isinstance(err.__cause__, Exception)
        ):
            cause_name = type(err.__cause__).__name__
            return "DNS" in cause_name or "ClientConnectorDNSError" in cause_name

        return False

    def _endpoint_backoff_note_failure(self, key: str, err: JackeryError) -> bool:
        """Record backoff state for known persistent cloud endpoint failures."""
        err_message = str(err)
        code_match = re.search(r"\bcode=(\d+)\b", err_message)
        code: int | None = None
        if code_match is not None:
            try:
                code = int(code_match.group(1))
            except (TypeError, ValueError):  # fmt: skip
                code = None

        # Handle DNS resolution failures — they don't have a cloud error code
        # but should trigger backoff based on the error message.
        is_dns_failure = code is None and (
            "dns" in err_message.lower()
            or "ClientConnectorDNSError" in err_message
            or (
                isinstance(err.__cause__, Exception)
                and "DNS" in type(err.__cause__).__name__
            )
        )
        if is_dns_failure:
            code = -2  # sentinel for DNS failures

        if code is None or (
            code not in _ENDPOINT_BACKOFF_CODES and code not in {-1, -2}
        ):
            return False
        failure_code = code
        now_monotonic = time.monotonic()
        previous = self._endpoint_backoff.get(key)
        previous_level = -1
        if isinstance(previous, dict):
            previous_level_raw = safe_float(previous.get("level"))
            previous_level = (
                int(previous_level_raw) if previous_level_raw is not None else -1
            )
            previous_code_raw = safe_float(previous.get("code"))
            previous_code = (
                int(previous_code_raw) if previous_code_raw is not None else 0
            )
        else:
            previous_code = 0
        delays = self._endpoint_backoff_delays_for_key(key, failure_code)
        if previous_code == failure_code and previous_level >= 0:
            level = min(previous_level + 1, len(delays) - 1)
        else:
            level = 0
        delay_sec = delays[level]
        unsupported = failure_code == _ENDPOINT_UNSUPPORTED_API_CODE
        self._endpoint_backoff[key] = {
            "code": failure_code,
            "level": level,
            "until": now_monotonic + delay_sec,
            # Surfaced in diagnostics so an operator can tell "the cloud says
            # this device never serves that endpoint" apart from "this endpoint
            # is currently failing".
            "unsupported": unsupported,
        }
        if previous is None:
            _LOGGER.debug(
                "Jackery endpoint backoff entered for %s (code=%d, delay=%ss%s)",
                key,
                failure_code,
                delay_sec,
                ", endpoint reported unsupported for this device"
                if unsupported
                else "",
            )
        return True

    def _endpoint_backoff_note_timeout(self, key: str) -> None:
        """Open or escalate a backoff window for a repeatedly timing-out key.

        Timeouts have no cloud code, so this tracks them with a dedicated ladder
        and a sentinel code, escalating like the code-based backoff. Recovery
        clears the window through the shared ``_endpoint_backoff_note_success``.
        """
        now_monotonic = time.monotonic()
        previous = self._endpoint_backoff.get(key)
        previous_level = -1
        if (
            isinstance(previous, dict)
            and int(safe_float(previous.get("code")) or 0)
            == _ENDPOINT_BACKOFF_TIMEOUT_CODE
        ):
            previous_level_raw = safe_float(previous.get("level"))
            previous_level = (
                int(previous_level_raw) if previous_level_raw is not None else -1
            )
        delays = _ENDPOINT_BACKOFF_TIMEOUT_DELAYS_SEC
        level = min(previous_level + 1, len(delays) - 1) if previous_level >= 0 else 0
        delay_sec = delays[level]
        self._endpoint_backoff[key] = {
            "code": _ENDPOINT_BACKOFF_TIMEOUT_CODE,
            "level": level,
            "until": now_monotonic + delay_sec,
        }
        if previous is None:
            _LOGGER.debug(
                "Jackery endpoint backoff entered for %s (timeout, delay=%ss)",
                key,
                delay_sec,
            )

    def _endpoint_backoff_note_success(self, key: str) -> None:
        """Clear endpoint backoff state after a successful fetch."""
        state = self._endpoint_backoff.pop(key, None)
        if isinstance(state, dict):
            code = int(safe_float(state.get("code")) or 0)
            _LOGGER.debug(
                "Jackery endpoint backoff recovered for %s (code=%d)",
                key,
                code,
            )

    def endpoint_backoff_diagnostics(self) -> dict[str, Any]:
        """Return active endpoint-backoff windows for diagnostics."""
        now_monotonic = time.monotonic()
        active: dict[str, dict[str, Any]] = {}
        unsupported_keys: list[str] = []
        for key, state in self._endpoint_backoff.items():
            is_unsupported = bool(state.get("unsupported"))
            if self._endpoint_backoff_is_energy_key(key) and not is_unsupported:
                continue
            until = safe_float(state.get("until")) or 0.0
            remaining_raw = until - now_monotonic
            if remaining_raw <= 0:
                continue
            remaining = int(remaining_raw)
            if is_unsupported:
                unsupported_keys.append(key)
            active[key] = {
                "code": int(safe_float(state.get("code")) or 0),
                "level": int(safe_float(state.get("level")) or 0),
                "remaining_seconds": remaining,
                "unsupported": is_unsupported,
            }
        return {
            "active_count": len(active),
            "active": active,
            "delay_seconds": list(_ENDPOINT_BACKOFF_DELAYS_SEC),
            # Endpoints the cloud reported as not served by this device
            # (code=10600). These are expected to stay listed; they are not a
            # fault and do not escalate.
            "unsupported_count": len(unsupported_keys),
            "unsupported_delay_seconds": list(_ENDPOINT_BACKOFF_UNSUPPORTED_DELAYS_SEC),
        }

    def _merge_partial_device_update(
        self,
        device_id: str,
        current: dict[str, Any],
        incoming: dict[str, Any],
        *,
        source: TransportSource | None = None,
        observed_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Merge one partial update; live BLE/MQTT values win for live keys.

        AGENTS.md §1.2: local transports are preferred for live values.
        """
        merged = merge_present_dict_values(current, incoming)
        incoming_verified_days = incoming.get(PAYLOAD_VERIFIED_DAY_STATISTICS)
        if isinstance(incoming_verified_days, dict):
            # This section is already a complete, current-week-bounded view.
            # Replacing it prevents recursive partial merging from retaining
            # dates from a previous week indefinitely.
            merged[PAYLOAD_VERIFIED_DAY_STATISTICS] = copy.deepcopy(
                incoming_verified_days,
            )
        merged_verified_days = merged.get(PAYLOAD_VERIFIED_DAY_STATISTICS)
        if isinstance(merged_verified_days, dict):
            merged[PAYLOAD_VERIFIED_DAY_STATISTICS] = (
                self._completed_verified_day_statistics(merged_verified_days)
            )
        current_props = current.get(PAYLOAD_PROPERTIES)
        incoming_props = incoming.get(PAYLOAD_PROPERTIES)
        current_http_props = current.get(PAYLOAD_HTTP_PROPERTIES)
        incoming_http_props = incoming.get(PAYLOAD_HTTP_PROPERTIES)

        raw_http_props: dict[str, Any] = {}
        if isinstance(current_http_props, dict):
            raw_http_props = current_http_props
        if isinstance(incoming_http_props, dict):
            raw_http_props = merge_present_dict_values(
                raw_http_props,
                incoming_http_props,
            )
        if isinstance(current_http_props, dict) or isinstance(
            incoming_http_props,
            dict,
        ):
            merged[PAYLOAD_HTTP_PROPERTIES] = sanitize_main_properties(
                raw_http_props,
            )

        if not isinstance(current_props, dict) and not isinstance(
            incoming_props,
            dict,
        ):
            return merged

        guarded_props = sanitize_main_properties(
            current_props if isinstance(current_props, dict) else {},
        )
        clean_incoming_props = sanitize_main_properties(
            incoming_props if isinstance(incoming_props, dict) else {},
        )
        property_delta = changed_dict_values(guarded_props, clean_incoming_props)
        if not property_delta:
            # Slow/background refreshes carry a complete device payload even
            # when only a statistic section changed. Re-ingesting unchanged
            # properties would relabel fresh Layer-5 provenance as HTTP.
            merged[PAYLOAD_PROPERTIES] = guarded_props
            return merged
        resolved_source = source or TransportSource.CLOUD_MQTT
        mqtt_last = incoming.get(PAYLOAD_MQTT_LAST)
        mqtt_source = mqtt_last.get("source") if isinstance(mqtt_last, dict) else None
        if source is None and isinstance(mqtt_source, str):
            try:
                resolved_source = TransportSource(mqtt_source)
            except ValueError:
                _LOGGER.warning(
                    "Jackery: unknown transport source %r in mqtt_last; "
                    "falling back to %s",
                    mqtt_source,
                    resolved_source.value,
                )
        elif source is None and isinstance(incoming_http_props, dict):
            resolved_source = TransportSource.HTTP
        if observed_at is None and isinstance(mqtt_last, dict):
            observed_at = mqtt_payload_observed_at(
                mqtt_last, self.record_timestamp_skew_rejection
            )
        merged[PAYLOAD_PROPERTIES] = self._merge_main_properties_for_device(
            device_id,
            guarded_props,
            property_delta,
            source=resolved_source,
            observed_at=observed_at,
        )
        return merged

    def _completed_verified_day_statistics(
        self,
        value: object,
    ) -> dict[str, Any]:
        """Retain completed evidence for the current year and crossing week."""
        if not isinstance(value, dict):
            return {}
        today = self._local_today()
        window_start = min(
            today.replace(month=1, day=1),
            today - timedelta(days=today.weekday()),
        )
        return {
            day_key: day_value
            for day_key, day_value in value.items()
            if window_start.isoformat() <= day_key < today.isoformat()
            and isinstance(day_value, dict)
        }

    def _preserved_fast_payload_value(self, key: str, value: object) -> object:
        """Normalize one payload carried across a full HTTP rebuild."""
        if key == PAYLOAD_VERIFIED_DAY_STATISTICS:
            return self._completed_verified_day_statistics(value)
        return value

    def _merge_concurrent_coordinator_updates(
        self,
        baseline: dict[str, dict[str, Any]],
        result: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Reapply pushes received while an HTTP refresh was awaiting I/O."""
        current_data: Mapping[str, object] = self.data or {}
        merged = dict(result)
        reapplied = 0
        for device_id, current in current_data.items():
            if not isinstance(current, dict):
                continue
            previous = baseline.get(device_id)
            delta = (
                changed_dict_values(previous, current)
                if isinstance(previous, dict)
                else copy.deepcopy(current)
            )
            if not delta:
                continue
            property_delta = delta.get(PAYLOAD_PROPERTIES)
            target = merged.get(device_id)
            replayed = target if isinstance(target, dict) else {}
            non_property_delta = {
                key: value for key, value in delta.items() if key != PAYLOAD_PROPERTIES
            }
            if non_property_delta:
                replayed = self._merge_partial_device_update(
                    device_id,
                    replayed,
                    non_property_delta,
                )
            if isinstance(property_delta, dict):
                # A single HTTP await can overlap frames from several Layer-5
                # peers. Replay each top-level live field with its own retained
                # source/timestamp; collapsing the whole delta to one metadata
                # tuple loses ordering as soon as BLE and MQTT both contributed.
                for field, value in property_delta.items():
                    source, observed_at = self._concurrent_property_delta_metadata(
                        device_id,
                        {field: value},
                    )
                    replayed = self._merge_partial_device_update(
                        device_id,
                        replayed,
                        {PAYLOAD_PROPERTIES: {field: value}},
                        source=source,
                        observed_at=observed_at,
                    )
            merged[device_id] = replayed
            reapplied += 1
        if reapplied:
            _LOGGER.debug(
                "Jackery: reapplied concurrent live updates for %d device(s) "
                "after HTTP refresh",
                reapplied,
            )
        return merged

    def _concurrent_property_delta_metadata(
        self,
        device_id: str,
        property_delta: Mapping[str, Any],
    ) -> tuple[TransportSource | None, datetime | None]:
        """Return retained source metadata for a concurrent property delta."""
        source_state = getattr(self, "_property_source_state", None)
        device_state = (
            source_state.get(device_id) if isinstance(source_state, dict) else None
        )
        if not isinstance(device_state, dict):
            return None, None

        source: TransportSource | None = None
        observed_at: datetime | None = None
        for field in property_delta:
            provenance = device_state.get(field)
            if provenance is None:
                return None, None
            field_source = getattr(provenance, "source", None)
            if not isinstance(field_source, TransportSource):
                return None, None
            field_observed_at = getattr(provenance, "observed_at", None)
            if field_observed_at is not None and not isinstance(
                field_observed_at,
                datetime,
            ):
                return None, None
            if source is None:
                source = field_source
                observed_at = field_observed_at
                continue
            if source != field_source or observed_at != field_observed_at:
                return None, None
        return source, observed_at

    def _push_partial_update(
        self,
        new_data: dict[str, dict[str, Any]],
        *,
        source: TransportSource | None = None,
        observed_at: datetime | None = None,
        allow_during_shutdown: bool = False,
    ) -> bool:
        """Push updated coordinator data through HA's coordinator mechanism."""
        if self._shutdown_started and not (
            allow_during_shutdown
            and source is TransportSource.BLE
            and getattr(self, "_ble_shutdown_drain_active", False)
        ):
            return False
        current_data = self.data or {}
        merged: dict[str, dict[str, Any]] = dict(current_data)
        for device_id, incoming in new_data.items():
            current = merged.get(device_id)
            merged[device_id] = self._merge_partial_device_update(
                device_id,
                current if isinstance(current, dict) else {},
                incoming,
                source=source,
                observed_at=observed_at,
            )

        if self.data == merged:
            return False
        if self._device_registry_observer is not None:
            self._device_registry_observer(merged)
        self.data = merged
        self.last_update_success = True
        self.last_update_exception = None
        if self._listeners:
            self.async_update_listeners()
        return True

    # ------------------------------------------------------------------
    # Background queries & device commands
    # ------------------------------------------------------------------

    async def _async_query_system_info_for_missing(
        self,
        *,
        force: bool = False,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
        snapshot: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Query app-style system config when HTTP properties omit it."""
        # These read queries can use BLE without ACK-waiting. Keep the gate
        # closed only when neither a usable BLE writer nor cloud MQTT exists.
        mqtt_ready = self._mqtt is not None and self._mqtt.is_connected
        ble_ready = (
            allow_ble and self._ble_listener is not None and self._ble_writes_enabled()
        )
        if not ensure_mqtt and not mqtt_ready and not ble_ready:
            return
        data = snapshot if snapshot is not None else (self.data or {})
        if not data:
            return
        transport_kwargs = {"ensure_mqtt": ensure_mqtt}
        if not allow_ble:
            transport_kwargs["allow_ble"] = False

        now = time.monotonic()
        for device_id, payload in data.items():
            props = payload.get(PAYLOAD_PROPERTIES) or {}
            last_query = self._last_system_info_query.get(device_id, 0.0)
            periodic_due = (now - last_query) >= self._system_info_query_interval_sec
            has_all = all(props.get(key) is not None for key in self._SYSTEM_INFO_KEYS)
            should_query_combine = (
                force
                or periodic_due
                or self._cloud_mqtt_action_needs_retry(
                    device_id,
                    ACTION_ID_QUERY_COMBINE_DATA,
                )
                or not has_all
            )
            should_query_device_info = (
                force
                or periodic_due
                or self._cloud_mqtt_action_needs_retry(
                    device_id,
                    ACTION_ID_QUERY_DEVICE_PROPERTY,
                )
                or not props
            )
            if not should_query_combine and not should_query_device_info:
                continue
            if not force and (now - last_query) < self._system_info_query_interval_sec:
                continue
            self._last_system_info_query[device_id] = now
            if should_query_device_info:
                try:
                    await self.async_query_device_info(
                        device_id,
                        **transport_kwargs,
                    )
                except ConfigEntryAuthFailed:
                    raise
                except (TimeoutError, HomeAssistantError, JackeryError) as err:
                    _LOGGER.debug(
                        "Jackery device-info query failed for %s: %s",
                        device_id,
                        err,
                    )
            if should_query_combine:
                try:
                    await self.async_query_system_info(
                        device_id,
                        **transport_kwargs,
                    )
                except ConfigEntryAuthFailed:
                    raise
                except (TimeoutError, HomeAssistantError, JackeryError) as err:
                    _LOGGER.debug(
                        "Jackery system-info query failed for %s: %s",
                        device_id,
                        err,
                    )

    async def _async_query_weather_plan_for_missing(
        self,
        *,
        force: bool = False,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
        snapshot: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Query weather/storm plan when lead-time fields are missing."""
        mqtt_ready = self._mqtt is not None and self._mqtt.is_connected
        if (not allow_ble or self._ble_listener is None) and not mqtt_ready:
            return
        data = snapshot if snapshot is not None else (self.data or {})
        if not data:
            return
        transport_kwargs = {"ensure_mqtt": ensure_mqtt}
        if not allow_ble:
            transport_kwargs["allow_ble"] = False

        now = time.monotonic()
        for device_id, payload in data.items():
            props = payload.get(PAYLOAD_PROPERTIES) or {}
            weather = payload.get(PAYLOAD_WEATHER_PLAN) or {}
            last_query = self._last_weather_plan_query.get(device_id, 0.0)
            periodic_due = (now - last_query) >= self._weather_plan_query_interval_sec
            has_minutes = (
                props.get(FIELD_WPC) is not None
                or props.get(FIELD_MINS_INTERVAL) is not None
                or weather.get(FIELD_WPC) is not None
                or weather.get(FIELD_MINS_INTERVAL) is not None
            )
            if (
                has_minutes
                and not force
                and not periodic_due
                and not self._cloud_mqtt_action_needs_retry(
                    device_id,
                    ACTION_ID_QUERY_WEATHER_PLAN,
                )
            ):
                continue
            if not force and (now - last_query) < self._weather_plan_query_interval_sec:
                continue
            self._last_weather_plan_query[device_id] = now
            try:
                await self.async_query_weather_plan(
                    device_id,
                    **transport_kwargs,
                )
            except ConfigEntryAuthFailed:
                raise
            except (TimeoutError, HomeAssistantError, JackeryError) as err:
                _LOGGER.debug(
                    "Jackery weather-plan query failed for %s: %s",
                    device_id,
                    err,
                )

    @staticmethod
    def _coerce_transport_cmd(cmd: object) -> int:
        """Coerce transport cmd input to an integer.

        Accepts plain ints plus integral numeric strings (e.g. ``"107"``,
        ``"107.0"``). Rejects booleans, NaN/inf and non-integral values.
        """
        if isinstance(cmd, bool):
            # ValueError (not TypeError) on purpose: the callers at the
            # transport boundary catch ValueError for every coercion failure.
            msg = "cmd must be an integer"
            raise ValueError(msg)  # ruff: ignore[type-check-without-type-error]  # Transport callers normalize coercion failures as ValueError.
        if isinstance(cmd, int):
            return cmd
        if isinstance(cmd, float):
            if not math.isfinite(cmd) or not cmd.is_integer():
                msg = "cmd must be an integer"
                raise ValueError(msg)
            return int(cmd)
        if isinstance(cmd, str):
            text = cmd.strip()
            if not text:
                msg = "cmd must be an integer"
                raise ValueError(msg)
            try:
                return int(text, 10)
            except ValueError as err:
                _LOGGER.debug(
                    "cmd %r is not a base-10 integer, trying float parse: %s",
                    text,
                    err,
                )
            try:
                parsed = float(text)
            except ValueError as err:
                _LOGGER.debug("cmd %r is not a parseable float: %s", text, err)
            else:
                if math.isfinite(parsed) and parsed.is_integer():
                    return int(parsed)
            msg = "cmd must be an integer"
            raise ValueError(msg)
        msg = "cmd must be an integer"
        raise ValueError(msg)

    @staticmethod
    def _command_body_for_transport(
        body_fields: dict[str, Any],
        *,
        cmd: object,
    ) -> dict[str, Any]:
        """Build the command body shared by MQTT and BLE command transports."""
        body: dict[str, Any] = dict(body_fields)
        cmd_value = JackerySolarVaultCoordinator._coerce_transport_cmd(cmd)
        if cmd_value > 0:
            body[FIELD_CMD] = cmd_value
        return body

    def _record_independent_cloud_mqtt_result(
        self,
        cloud_attempt: _CloudCommandAttempt,
        succeeded: list[str],
        failures: list[str],
    ) -> None:
        """Log a changed Cloud MQTT failure when another transport succeeded."""
        if (
            cloud_attempt.session_generation
            != self._synchronize_mqtt_session_generation()
            or self._cloud_mqtt_command_attempts.get(cloud_attempt.command_key)
            != cloud_attempt.attempt_id
        ):
            return
        command_key = cloud_attempt.command_key
        if not hasattr(self, "_cloud_mqtt_command_failures"):
            self._cloud_mqtt_command_failures = {}
        if "Cloud MQTT" in succeeded:
            self._cloud_mqtt_command_failures.pop(command_key, None)
            return
        cloud_failure = next(
            (failure for failure in failures if failure.startswith("Cloud MQTT=")),
            None,
        )
        if cloud_failure is None:
            return
        previous_failure = self._cloud_mqtt_command_failures.get(command_key)
        self._cloud_mqtt_command_failures[command_key] = cloud_failure
        if not succeeded:
            # The all-transports-failed branch logs the command error below.
            # Retain this Cloud-specific failure so its own retry decision does
            # not depend on BLE availability or success.
            return
        log = _LOGGER.warning if previous_failure != cloud_failure else _LOGGER.debug
        device_id, action_id, cmd = command_key
        log(
            "Jackery Cloud MQTT command failed independently for %s "
            "actionId=%s cmd=%s: %s; successful transports remain active",
            device_id,
            action_id,
            cmd,
            cloud_failure,
        )

    def _bind_cloud_command_attempt(
        self,
        cloud_attempt: _CloudCommandAttempt,
    ) -> None:
        """Bind an attempt immediately before use of the current MQTT session."""
        cloud_attempt.session_generation = self._synchronize_mqtt_session_generation()
        if not hasattr(self, "_cloud_mqtt_command_attempts"):
            self._cloud_mqtt_command_attempts = {}
        previous_attempt = self._cloud_mqtt_command_attempts.get(
            cloud_attempt.command_key,
            0,
        )
        if cloud_attempt.attempt_id >= previous_attempt:
            self._cloud_mqtt_command_attempts[cloud_attempt.command_key] = (
                cloud_attempt.attempt_id
            )

    def _cloud_mqtt_action_needs_retry(
        self,
        device_id: str,
        action_id: int,
        *,
        require_response: bool = True,
    ) -> bool:
        """Return whether this Cloud action still needs an independent retry."""
        if self._mqtt is None or not self._mqtt.is_connected:
            return False
        publish_failed = any(
            failed_device_id == device_id and failed_action_id == action_id
            for failed_device_id, failed_action_id, _cmd in (
                self._cloud_mqtt_command_failures
            )
        )
        return publish_failed or (
            require_response
            and (device_id, action_id) not in self._mqtt_session_actions_seen
        )

    @staticmethod
    def _collect_command_transport_results(
        operations: list[tuple[str, asyncio.Task[bool]]],
        results: list[Any],
        succeeded: list[str],
        failures: list[str],
    ) -> Exception | None:
        """Collect independent command results without masking cancellation."""
        first_error: Exception | None = None
        for (label, _task), result in zip(operations, results, strict=True):
            if result is True:
                succeeded.append(label)
                continue
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                first_error = first_error or result
                failures.append(f"{label}={type(result).__name__}: {result}")
                continue
            failures.append(f"{label}=unavailable")
        return first_error

    def _record_successful_command_transports(
        self,
        cloud_attempt: _CloudCommandAttempt,
        succeeded: list[str],
        failures: list[str],
    ) -> None:
        """Record and log a command that succeeded on at least one transport."""
        self._record_independent_cloud_mqtt_result(
            cloud_attempt,
            succeeded,
            failures,
        )
        command_key = cloud_attempt.command_key
        device_id, action_id, cmd_value = command_key
        _LOGGER.debug(
            "Jackery command succeeded for %s actionId=%s cmd=%s via %s%s",
            device_id,
            action_id,
            cmd_value,
            ", ".join(succeeded),
            f"; independent failures: {", ".join(failures)}" if failures else "",
        )

    async def _async_finish_independent_command_transports(
        self,
        cloud_attempt: _CloudCommandAttempt,
        operations: list[tuple[str, asyncio.Task[bool]]],
        succeeded: list[str],
        failures: list[str],
    ) -> None:
        """Observe transports that continue after another one succeeded."""
        results = await asyncio.gather(
            *(task for _label, task in operations),
            return_exceptions=True,
        )
        self._collect_command_transport_results(
            operations,
            results,
            succeeded,
            failures,
        )
        self._record_successful_command_transports(
            cloud_attempt,
            succeeded,
            failures,
        )

    def _new_cloud_command_attempt(
        self,
        device_id: str,
        action_id: int,
        cmd_value: int,
    ) -> _CloudCommandAttempt:
        """Create and bind one generation-aware Cloud MQTT command attempt."""
        self._cloud_mqtt_command_attempt_sequence = (
            getattr(self, "_cloud_mqtt_command_attempt_sequence", 0) + 1
        )
        attempt = _CloudCommandAttempt(
            command_key=(device_id, action_id, cmd_value),
            attempt_id=self._cloud_mqtt_command_attempt_sequence,
            session_generation=getattr(self, "_mqtt_session_generation", 0),
        )
        self._bind_cloud_command_attempt(attempt)
        return attempt

    async def _async_send_cloud_command_transport(
        self,
        device_id: str,
        cmd_value: int,
        options: _PublishAllTransportOptions,
        cloud_attempt: _CloudCommandAttempt,
    ) -> bool:
        """Send one command over Cloud MQTT and normalize success."""
        try:
            await self._async_publish_command(
                device_id,
                message_type=options["message_type"],
                action_id=options["action_id"],
                cmd=cmd_value,
                body_fields=options["body_fields"],
                ensure_mqtt=options.get("ensure_mqtt", True),
                cloud_attempt=cloud_attempt,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            # A connect can allocate a new client generation and fail before
            # publish. Attribute that failure to the generation that failed.
            self._bind_cloud_command_attempt(cloud_attempt)
            raise
        return True

    def _command_transport_operations(
        self,
        device_id: str,
        cmd_value: int,
        options: _PublishAllTransportOptions,
        cloud_attempt: _CloudCommandAttempt,
    ) -> list[tuple[str, Coroutine[Any, Any, bool]]]:
        """Build independent BLE and Cloud MQTT command coroutines."""
        action_id = options["action_id"]
        body_fields = options["body_fields"]
        operations: list[tuple[str, Coroutine[Any, Any, bool]]] = []
        ble_supported = (
            not isinstance(action_id, bool)
            and (
                (action_id, cmd_value) in _HOME_BLE_COMMAND_PAIRS
                or PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID.get(action_id) == cmd_value
            )
            and cmd_value not in _BLE_UNSUPPORTED_MSG_TYPES
        )
        if options.get("allow_ble", True) and ble_supported:
            ble_body_fields = options.get("ble_extra_body_fields")
            transport_body = (
                body_fields
                if ble_body_fields is None
                else {**body_fields, **ble_body_fields}
            )
            operations.append((
                "BLE",
                self.async_send_ble_command(
                    device_id,
                    cmd=cmd_value,
                    flags=action_id,
                    body=self._command_body_for_transport(
                        transport_body,
                        cmd=cmd_value,
                    ),
                    wait_for_ack=cmd_value not in _BLE_DATA_RESPONSE_MSG_TYPES,
                    connect_timeout_sec=BLE_COMMAND_CONNECT_TIMEOUT_SEC,
                ),
            ))
        if options.get("ensure_mqtt", True) or (
            self._mqtt is not None and self._mqtt.is_connected
        ):
            operations.append((
                "Cloud MQTT",
                self._async_send_cloud_command_transport(
                    device_id,
                    cmd_value,
                    options,
                    cloud_attempt,
                ),
            ))
        return operations

    def _create_command_task(
        self,
        label: str,
        operation: Coroutine[Any, Any, bool],
        cloud_attempt: _CloudCommandAttempt,
    ) -> asyncio.Task[bool]:
        """Create a tracked command task, falling back for test shells."""
        _device_id, action_id, cmd_value = cloud_attempt.command_key
        task_name = (
            f"{DOMAIN}_command_{action_id}_{cmd_value}_"
            f"{label.lower().replace(" ", "_")}"
        )
        entry = getattr(self, "entry", None)
        if entry is not None:
            return cast(
                "asyncio.Task[bool]",
                entry.async_create_background_task(
                    self.hass,
                    operation,
                    name=task_name,
                    eager_start=False,
                ),
            )
        return cast(
            "asyncio.Task[bool]",
            self.hass.async_create_task(
                operation,
                name=task_name,
                eager_start=False,
            ),
        )

    async def _async_wait_for_command_transport_result(
        self,
        cloud_attempt: _CloudCommandAttempt,
        task_operations: list[tuple[str, asyncio.Task[bool]]],
    ) -> tuple[list[str], list[str], Exception | None]:
        """Wait until one transport succeeds or every transport finishes."""
        pending = {task for _label, task in task_operations}
        succeeded: list[str] = []
        failures: list[str] = []
        first_error: Exception | None = None
        while pending:
            done, pending = await asyncio.wait(
                pending,
                return_when=asyncio.FIRST_COMPLETED,
            )
            completed = [
                (label, task) for label, task in task_operations if task in done
            ]
            results = await asyncio.gather(
                *(task for _label, task in completed),
                return_exceptions=True,
            )
            first_error = first_error or self._collect_command_transport_results(
                completed,
                results,
                succeeded,
                failures,
            )
            if not succeeded:
                continue
            if not pending:
                self._record_successful_command_transports(
                    cloud_attempt,
                    succeeded,
                    failures,
                )
                return succeeded, failures, first_error

            pending_operations = [
                (label, task) for label, task in task_operations if task in pending
            ]
            remainder = self._async_finish_independent_command_transports(
                cloud_attempt,
                pending_operations,
                list(succeeded),
                list(failures),
            )
            _device_id, action_id, cmd_value = cloud_attempt.command_key
            remainder_name = f"{DOMAIN}_command_remainder_{action_id}_{cmd_value}"
            entry = getattr(self, "entry", None)
            if entry is not None:
                entry.async_create_background_task(
                    self.hass,
                    remainder,
                    name=remainder_name,
                    eager_start=False,
                )
            else:
                remainder_task = self.hass.async_create_task(
                    remainder,
                    name=remainder_name,
                    eager_start=False,
                )
                remainder_task.add_done_callback(lambda done: done.exception())
            return succeeded, failures, first_error
        return succeeded, failures, first_error

    @staticmethod
    async def _async_cancel_command_tasks(
        task_operations: list[tuple[str, asyncio.Task[bool]]],
    ) -> None:
        """Cancel and drain every command task owned by one caller."""
        tasks = [task for _label, task in task_operations]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _async_publish_command_ble_first(
        self,
        device_id: str,
        **options: Unpack[_PublishAllTransportOptions],
    ) -> None:
        """Write independently through every supported app command transport.

        BLE and Cloud MQTT are started concurrently. A failure or unavailable
        state on one transport never prevents the other transport from sending;
        the command succeeds when at least one supported transport succeeds.
        The historical method name is retained for call-site compatibility.
        """
        action_id = options["action_id"]
        cmd_value = self._coerce_transport_cmd(options["cmd"])
        ensure_mqtt = options.get("ensure_mqtt", True)
        allow_ble = options.get("allow_ble", True)
        cloud_attempt = self._new_cloud_command_attempt(
            device_id,
            action_id,
            cmd_value,
        )
        operations = self._command_transport_operations(
            device_id,
            cmd_value,
            options,
            cloud_attempt,
        )
        task_operations: list[tuple[str, asyncio.Task[bool]]] = [
            (
                label,
                self._create_command_task(label, operation, cloud_attempt),
            )
            for label, operation in operations
        ]
        try:
            (
                succeeded,
                failures,
                first_error,
            ) = await self._async_wait_for_command_transport_result(
                cloud_attempt,
                task_operations,
            )
        except asyncio.CancelledError:
            await self._async_cancel_command_tasks(task_operations)
            raise

        if succeeded:
            return

        self._record_independent_cloud_mqtt_result(
            cloud_attempt,
            succeeded,
            failures,
        )

        # While the HTTP login session has not been cached yet, Layer 5 has no
        # credentials to work with and every transport necessarily fails. That
        # is a bounded startup warm-up covered by the retry above, not an
        # operational error — do not report it as one.
        credentials_pending = isinstance(
            first_error,
            JackeryMqttCredentialsPendingError,
        )
        _LOGGER.log(
            logging.DEBUG
            if credentials_pending or (not ensure_mqtt and not allow_ble)
            else logging.ERROR,
            "Jackery command failed on every supported app transport for %s "
            "actionId=%s cmd=%s: %s",
            device_id,
            action_id,
            cmd_value,
            "; ".join(failures) or "no transport available",
        )
        if first_error is not None:
            raise first_error
        msg = "No supported Jackery app command transport is available"
        raise HomeAssistantError(msg)

    async def _async_get_mqtt_credentials(
        self,
        ensure_mqtt: bool,
    ) -> dict[str, str]:
        """Return cached MQTT credentials or raise a clear HomeAssistantError.

        Credentials are checked before starting the MQTT client so a missing
        cached login session fails fast instead of leaving a half-initialized
        client behind (``_async_ensure_mqtt`` returns early from connect when
        no cached session exists).
        """
        creds = self.api.get_cached_mqtt_credentials()
        if creds is not None:
            return creds
        del ensure_mqtt
        msg = (
            "Jackery MQTT credentials are not available yet; the HTTP login "
            "session has not been cached"
        )
        raise JackeryMqttCredentialsPendingError(msg)

    async def _async_ensure_mqtt_connected(self, ensure_mqtt: bool) -> None:
        """Ensure a connected MQTT client exists before publishing.

        Layered after the credential check so the "client not initialized"
        path can only be reached with real credentials in hand. The client
        must be *connected*, not merely instantiated.
        """
        if ensure_mqtt and self._mqtt is None:
            # A foreground entity command may run before the deferred Layer-5
            # startup completed (or after supplemental transport cleanup).
            # Build the cloud client on demand; _async_ensure_mqtt cannot do so
            # itself because it deliberately owns connection state only.
            await self.async_start_mqtt()
        if ensure_mqtt and self._mqtt is not None and not self._mqtt.is_connected:
            # A server-side reset leaves the runtime allocated but disconnected.
            # Foreground commands must be able to restart that same independent
            # Cloud-MQTT layer instead of failing before the publish retry path.
            await self._async_ensure_mqtt(force=True, wait_connected=True)
        if self._mqtt is None or not self._mqtt.is_connected:
            msg = "MQTT client is not connected"
            raise HomeAssistantError(msg)

    async def _async_publish_with_retry(
        self,
        device_id: str,
        topic: str,
        payload: dict[str, Any],
        *,
        command_cmd: int,
        cloud_attempt: _CloudCommandAttempt | None = None,
    ) -> None:
        """Publish an MQTT JSON command with a single stop-and-retry cycle."""
        message_type = str(payload.get(FIELD_MESSAGE_TYPE) or "")
        action_id = safe_int(payload.get(FIELD_ACTION_ID))
        last_err: Exception | None = None
        for attempt in range(2):
            try:  # ruff: ignore[too-many-statements-in-try-clause]  # Connect, bind, and publish form one retry attempt.
                mqtt = self._mqtt
                if mqtt is not None and not mqtt.is_connected:
                    await self._async_ensure_mqtt(
                        force=not (self._mqtt is not None and self._mqtt.is_connected),
                        wait_connected=True,
                    )
                    mqtt = self._mqtt
                if mqtt is None or not mqtt.is_connected:
                    msg = "MQTT client is not connected"
                    raise RuntimeError(msg)  # ruff: ignore[raise-within-try]  # Retry handling needs this attempt-local failure.
                if cloud_attempt is not None:
                    self._bind_cloud_command_attempt(cloud_attempt)
                await mqtt.async_publish_json(topic, payload, qos=0, retain=False)
                _LOGGER.debug(
                    "Jackery MQTT TX %s: messageType=%s actionId=%s cmd=%s",
                    device_id,
                    message_type,
                    action_id,
                    command_cmd,
                )
                break
            except MqttPublishOutcomeUnknownError as err:
                mqtt = self._mqtt
                mqtt_last_error = mqtt.diagnostics.get("last_error") if mqtt else None
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="mqtt_command_failed",
                    translation_placeholders={
                        "error": str(err),
                        "mqtt_last_error": (
                            str(mqtt_last_error) if mqtt_last_error else "n/a"
                        ),
                    },
                ) from err
            except RuntimeError as err:
                last_err = err
                if attempt == 0:
                    if self._mqtt is not None:
                        await self._mqtt.async_stop()
                    continue
        else:
            mqtt = self._mqtt
            mqtt_last_error = mqtt.diagnostics.get("last_error") if mqtt else None
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="mqtt_command_failed",
                translation_placeholders={
                    "error": str(last_err) if last_err else "unknown",
                    "mqtt_last_error": (
                        str(mqtt_last_error) if mqtt_last_error else "n/a"
                    ),
                },
            ) from last_err

        # TX record in the payload-debug JSONL so outbound commands can be
        # correlated with device ACK/property frames; the JSONL otherwise
        # only carries RX events (B-button finding 2026-07-03).
        await self._async_payload_debug_event(
            lambda: {
                "kind": "mqtt_tx",
                "device_id": device_id,
                "payload": {
                    FIELD_DEVICE_SN: str(payload.get(FIELD_DEVICE_SN)),
                    "messageType": message_type,
                    "actionId": action_id,
                    "cmd": command_cmd,
                },
            },
        )

    async def _async_publish_command(
        self,
        device_id: str,
        **options: Unpack[_PublishCommandOptions],
    ) -> None:
        """Publish an app-compatible command through the Cloud-MQTT path."""
        message_type = options["message_type"]
        action_id = options["action_id"]
        cmd = options["cmd"]
        body_fields = options["body_fields"]
        ensure_mqtt = options.get("ensure_mqtt", True)
        cloud_attempt = options.get("cloud_attempt")
        creds = await self._async_get_mqtt_credentials(ensure_mqtt)
        device_sn = self._resolve_device_sn(device_id)
        if not device_sn:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="mqtt_missing_device_sn",
                translation_placeholders={"device_id": str(device_id)},
            )

        await self._async_ensure_mqtt_connected(ensure_mqtt)

        user_id = creds[MQTT_CREDENTIAL_USER_ID]
        topic = f"{MQTT_TOPIC_PREFIX}/{user_id}/{MQTT_TOPIC_COMMAND}"
        timestamp_ms = int(time.time() * 1000)
        body = self._command_body_for_transport(body_fields, cmd=cmd)

        payload = {
            FIELD_DEVICE_SN: device_sn,
            "id": timestamp_ms,
            FIELD_VERSION: 0,
            FIELD_MESSAGE_TYPE: message_type,
            FIELD_ACTION_ID: action_id,
            FIELD_TIMESTAMP: timestamp_ms,
            # App 2.4.0 HomeControlFormat.h() serializes the body map and its
            # MQTT branch j() inserts that JSON directly into the envelope.
            # The bb/c Layer-C crypto call exists only in BLE branch f().
            FIELD_BODY: body,
        }

        await self._async_publish_with_retry(
            device_id,
            topic,
            payload,
            command_cmd=cmd,
            cloud_attempt=cloud_attempt,
        )

    async def async_bind_smart_part(self, device_id: str, accessory_sn: str) -> None:
        """Bind a smart accessory to the device (actionId 3012, cmd 108)."""
        await self._async_publish_command(
            device_id,
            message_type=MQTT_MESSAGE_BIND_SMART_ACCESSORY,
            action_id=ACTION_ID_BIND_SMART_PART,
            cmd=MQTT_CMD_BIND_SMART_PART,
            body_fields={"sn": accessory_sn},
        )

    async def async_unbind_smart_part(self, device_id: str, accessory_sn: str) -> None:
        """Unbind a smart accessory from the device (actionId 3013, cmd 109)."""
        await self._async_publish_command(
            device_id,
            message_type=MQTT_MESSAGE_REMOVE_SMART_ACCESSORY,
            action_id=ACTION_ID_UNBIND_SMART_PART,
            cmd=MQTT_CMD_UNBIND_SMART_PART,
            body_fields={"sn": accessory_sn},
        )

    async def async_set_system_name(self, system_id: str, new_name: str) -> None:
        """Rename a Jackery system through the primary HTTP API."""
        ok = await self.api.async_set_system_name(system_id, new_name)
        if not ok:
            msg = "server returned false"
            raise JackeryError(msg)
        self._apply_local_system_name_patch(system_id, new_name)
        await self.async_request_refresh()
        self._apply_local_system_name_patch(system_id, new_name)

    async def async_set_pv_name(self, device_id: str, index: int, name: str) -> None:
        """Rename a PV input on a specific device via HTTP and patch locally.

        The 0-based ``index`` selects the ``pv<n>`` properties block. The device
        is resolved from ``device_id`` (its own meta/discovery) rather than by
        scanning for the first Home that exposes the channel, so renames stay
        correct on multi-device accounts.
        """
        field = _PV_CHANNEL_FIELDS[index]
        device_sn = self._resolve_device_sn(device_id)
        if not device_sn:
            msg = "missing deviceSn"
            raise JackeryError(msg)
        await self.api.async_modify_pv_name(
            device_sn=device_sn,
            index=index,
            name=name,
        )
        self._apply_local_pv_name_patch(device_id, field, name)
        await self.async_request_refresh()
        self._apply_local_pv_name_patch(device_id, field, name)

    def _apply_local_pv_name_patch(
        self,
        device_id: str,
        field: str,
        name: str,
    ) -> None:
        """Mirror a PV-input rename into the device's live properties.

        The echo key is unconfirmed in source-of-truth, so the value is stored
        optimistically under ``FIELD_PV_NAME`` (live-verify assumption).
        """
        if not self.data or device_id not in self.data:
            return
        entry = dict(self.data[device_id])
        props = dict(entry.get(PAYLOAD_PROPERTIES) or {})
        channel = props.get(field)
        if not isinstance(channel, dict):
            return
        next_channel = dict(channel)
        next_channel[FIELD_PV_NAME] = name
        props[field] = next_channel
        entry[PAYLOAD_PROPERTIES] = props
        new_data = dict(self.data)
        new_data[device_id] = entry
        self._push_partial_update(new_data)

    async def async_refresh_subdevices(
        self,
        *,
        context_device_id: str | None = None,
    ) -> None:
        """Re-read the cloud accessory list and then refresh coordinator data."""
        if context_device_id is not None:
            self._require_home_config_context(context_device_id, "refresh subdevices")
        if failures := await self._async_refresh_http_accessories():
            raise failures[0]
        await self.async_request_refresh()

    async def async_set_device_nickname(
        self,
        device_id: str,
        nickname: str,
    ) -> None:
        """Set a Jackery device nickname through the primary HTTP API and refresh."""
        await self.api.async_set_device_nickname(device_id, nickname)
        self._apply_local_device_name_patch(device_id, nickname)
        await self.async_request_refresh()
        self._apply_local_device_name_patch(device_id, nickname)

    async def async_set_device_name(
        self,
        device_id: str,
        device_name: str,
    ) -> None:
        """Rename one D-I-Y system device through the explicit App REST endpoint."""
        await self.api.async_modify_device_name(
            device_name=device_name,
            id=device_id,
        )
        self._apply_local_device_name_patch(device_id, device_name)
        await self.async_request_refresh()
        self._apply_local_device_name_patch(device_id, device_name)

    async def async_unbind_device(self, device_id: str) -> None:
        """Unbind a Jackery device through the primary HTTP API and refresh."""
        await self.api.async_unbind_device(device_id)
        await self.async_request_refresh()

    async def async_unbind_accessories(
        self,
        bind_ids: Sequence[str],
    ) -> dict[str, Any]:
        """Unbind smart accessories by bind id and refresh the device list.

        Calls ``/v1/device/accessories/unbind`` (POST, app 2.4.0).
        """
        result = await self.api.async_unbind_accessories(bind_ids=bind_ids)
        await self.async_request_refresh()
        return result

    async def async_set_ac_nickname(
        self,
        device_id: str,
        *,
        ac_port: int,
        name: str,
    ) -> None:
        """Rename one AC output port of a portable device and refresh.

        Calls ``/v1/device/property/updateAcNickName`` (POST, app 2.4.0).
        """
        device_sn = self._resolve_device_sn(device_id)
        if not device_sn:
            msg = "missing deviceSn"
            raise JackeryError(msg)
        await self.api.async_set_ac_nickname(
            device_sn=device_sn,
            ac_port=ac_port,
            name=name,
        )
        await self.async_request_refresh()

    async def async_report_device_timezone(
        self,
        device_id: str,
        *,
        zone_id: str,
        time_offset: int,
    ) -> dict[str, Any]:
        """Report a device's timezone to the Jackery cloud (app parity).

        Calls ``/v1/device/timezone`` (POST, app 2.4.0). Pure report — no
        payload refresh is required.
        """
        return await self.api.async_report_device_timezone(
            device_id=device_id,
            zone_id=zone_id,
            time_offset=time_offset,
        )

    async def async_bind_device(
        self,
        *,
        bind_key: int,
        dev_id: str,
        guid: str,
        timezone_offset: int,
    ) -> None:
        """Bind a Jackery device through the primary HTTP API and refresh."""
        await self.api.async_bind_device(
            bind_key=bind_key,
            dev_id=dev_id,
            guid=guid,
            timezone_offset=timezone_offset,
        )
        await self.async_request_refresh()

    async def async_get_share_qr_code(self) -> dict[str, Any]:
        """Return the account share QR-code envelope from the primary HTTP API."""
        return await self.api.async_get_qr_code()

    async def async_list_shared_devices(self) -> list[Any]:
        """Return received and outgoing sharing records for this Jackery account."""
        return await self.api.async_get_device_shared_list()

    async def async_list_shared_managers(
        self,
        *,
        bind_user_id: str,
        level: int,
    ) -> list[Any]:
        """Return managers for a Jackery shared-device binding."""
        return await self.api.async_get_device_shared_managers(
            bind_user_id=bind_user_id,
            level=level,
        )

    async def async_remove_shared_access(
        self,
        *,
        bind_user_id: str,
        device_id: str,
    ) -> None:
        """Remove one shared-access binding through the primary HTTP API."""
        await self.api.async_remove_shared_access(
            bind_user_id=bind_user_id,
            device_id=device_id,
        )
        await self.async_request_refresh()

    async def async_remove_all_shared_access(
        self,
        *,
        bind_user_id: str,
        level: int,
    ) -> None:
        """Remove all shared-access bindings for a user and level."""
        await self.api.async_remove_all_shared_access(
            bind_user_id=bind_user_id,
            level=level,
        )
        await self.async_request_refresh()

    async def async_accept_shared_device(
        self,
        *,
        dev_id: str,
        qr_code_id: str,
    ) -> None:
        """Accept a shared Jackery device through the primary HTTP API."""
        await self.api.async_accept_shared_device(
            dev_id=dev_id,
            qr_code_id=qr_code_id,
        )
        await self.async_request_refresh()

    async def async_get_shelly_auth_url(self) -> dict[str, Any]:
        """Return the Jackery-owned Shelly OAuth authorization payload."""
        return await self.api.async_get_shelly_auth_url()

    async def async_get_shelly_devices(self) -> list[dict[str, Any]]:
        """Return Shelly Cloud devices linked to this Jackery account."""
        return await self.api.async_get_shelly_devices()

    async def async_get_shelly_binding_failures(
        self,
        state: str = "",
    ) -> dict[str, Any]:
        """Return Shelly binding failures from the primary HTTP API."""
        return await self.api.async_get_shelly_binding_failures(state=state)

    async def async_unbind_shelly_device(
        self,
        *,
        binding_id: str,
        shelly_device_id: str,
    ) -> bool:
        """Unbind one Shelly device through the primary HTTP API."""
        accepted = await self.api.async_unbind_shelly_device(
            binding_id=binding_id,
            device_id=shelly_device_id,
        )
        if accepted:
            await self.async_request_refresh()
        return accepted

    async def async_unbind_shelly_account(self) -> bool:
        """Unbind the Shelly account through the primary HTTP API."""
        accepted = await self.api.async_unbind_shelly_account()
        if accepted:
            await self.async_request_refresh()
        return accepted

    async def async_set_eps(self, device_id: str, enabled: bool) -> None:
        """Set eps."""
        val = 1 if enabled else 0
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_EPS_ENABLED,
            cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE,
            body_fields={FIELD_SW_EPS: val},
        )
        self._apply_local_property_patch(device_id, {FIELD_SW_EPS: val})

    async def async_set_soc_limits(
        self,
        device_id: str,
        *,
        charge_limit: int | None = None,
        discharge_limit: int | None = None,
    ) -> None:
        """Set SOC limits.

        Verified against ``HomeCmdAction.smali``: the official app sends both
        limits in a single ``SET_CHARGE_DISCHARGE_LINE`` (actionId 3028)
        frame. Missing sides are filled from the last-known coordinator
        state so the frame always carries the full pair the device expects.
        """
        if charge_limit is None and discharge_limit is None:
            msg = "Cannot set SOC limits without charge_limit or discharge_limit"
            raise UpdateFailed(
                msg,
            )
        current = ((self.data or {}).get(device_id, {}) or {}).get(
            PAYLOAD_PROPERTIES,
            {},
        ) or {}

        def _soc_limit(value: object) -> int | None:
            parsed = safe_int(value)
            if parsed is None or parsed < 0 or parsed > _SOC_PERCENT_MAX:
                return None
            return parsed

        def _current_soc_limit(primary: str, legacy: str, default: int) -> int:
            for raw in (current.get(primary), current.get(legacy)):
                parsed = _soc_limit(raw)
                if parsed is not None:
                    return parsed
            return default

        chg = (
            _soc_limit(charge_limit)
            if charge_limit is not None
            else _current_soc_limit(FIELD_SOC_CHG_LIMIT, FIELD_SOC_CHARGE_LIMIT, 100)
        )
        dis = (
            _soc_limit(discharge_limit)
            if discharge_limit is not None
            else _current_soc_limit(
                FIELD_SOC_DISCHG_LIMIT,
                FIELD_SOC_DISCHARGE_LIMIT,
                0,
            )
        )
        if chg is None or dis is None:
            msg = "Invalid SOC limit"
            raise UpdateFailed(msg)
        body_fields = {
            FIELD_SOC_DISCHG_LIMIT: dis,
            FIELD_SOC_CHG_LIMIT: chg,
        }
        force_charge = safe_int(current.get(FIELD_SOC_FORCE_CHG))
        if force_charge in {0, 1}:
            # App ``ChargeDischargeLimitActivity`` always forwards its current
            # force-charge checkbox in the same 3028 frame. Preserve that
            # independently observed value when either SOC limit changes.
            body_fields[FIELD_SOC_FORCE_CHG] = force_charge
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_SOC_LIMITS,
            cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE,
            body_fields=body_fields,
        )
        self._apply_local_property_patch(
            device_id,
            {
                FIELD_SOC_CHARGE_LIMIT: chg,
                FIELD_SOC_CHG_LIMIT: chg,
                FIELD_SOC_DISCHARGE_LIMIT: dis,
                FIELD_SOC_DISCHG_LIMIT: dis,
            },
        )

    async def async_set_max_feed_grid(self, device_id: str, watts: int) -> None:
        """Set max feed grid."""
        value = int(watts)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_MAX_FEED_GRID,
            cmd=MQTT_CMD_CONTROL_COMBINE,
            body_fields={FIELD_MAX_FEED_GRID: value},
        )
        self._apply_local_property_patch(
            device_id,
            {FIELD_MAX_FEED_GRID: value, FIELD_MAX_GRID_STD_PW: value},
        )

    async def async_set_max_output_power(self, device_id: str, watts: int) -> None:
        """Set max output power.

        3038 routes via DevicePropertyChange (cmd 107), not ControlCombine —
        verified against official app via Frida capture 2026-05-14.
        """
        value = int(watts)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_MAX_OUT_PW,
            cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE,
            body_fields={FIELD_MAX_OUT_PW: value},
        )
        self._apply_local_property_patch(device_id, {FIELD_MAX_OUT_PW: value})

    async def async_set_auto_standby_hours(
        self,
        device_id: str,
        hours: int,
    ) -> None:
        # App-side setter uses a boolean payload key "isAutoStandby"
        # (0/1), not an hour value.
        """Set auto standby hours."""
        val = 1 if int(hours) > 0 else 0
        # Apply local patch optimistically so the state updates immediately
        # and survives communication failures.
        self._apply_local_property_patch(
            device_id,
            {FIELD_IS_AUTO_STANDBY: val, FIELD_AUTO_STANDBY: 1 if val == 1 else 2},
        )
        try:
            await self._async_publish_command_ble_first(
                device_id,
                message_type=MQTT_MESSAGE_CONTROL_COMBINE,
                action_id=ACTION_ID_AUTO_STANDBY,
                cmd=MQTT_CMD_CONTROL_COMBINE,
                body_fields={FIELD_IS_AUTO_STANDBY: val},
            )
        except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]  # any transport failure keeps the optimistic patch
            # If the command fails, we keep the local optimistic patch and
            # log a warning. The state will be corrected when communication
            # is restored and the cloud value is received via HTTP/MQTT.
            _LOGGER.warning(
                "Failed to set auto standby hours for device %s: %s",
                device_id,
                err,
            )

    async def async_set_auto_standby(self, device_id: str, enabled: bool) -> None:
        """Backward-compatible bool setter (legacy switch entity)."""
        val = 1 if enabled else 0
        await self.async_set_auto_standby_hours(device_id, val)

    async def async_set_standby(self, device_id: str, enabled: bool) -> None:
        """Put the unit into standby/sleep or power it back on.

        App mapping: HomeDeviceController.a.SLEEP=1, POWER_ON=2.
        """
        value = 1 if enabled else 2
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_STANDBY,
            cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE,
            body_fields={FIELD_AUTO_STANDBY: value},
        )
        self._apply_local_property_patch(device_id, {FIELD_AUTO_STANDBY: value})

    async def async_set_work_model(self, device_id: str, mode: int) -> None:
        """Set work model."""
        value = int(mode)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_WORK_MODEL,
            cmd=MQTT_CMD_CONTROL_COMBINE,
            body_fields={FIELD_WORK_MODEL: value},
        )
        self._apply_local_property_patch(device_id, {FIELD_WORK_MODEL: value})

    async def async_set_off_grid_shutdown(self, device_id: str, enabled: bool) -> None:
        """Set off grid shutdown."""
        val = 1 if enabled else 0
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_OFF_GRID_DOWN,
            cmd=MQTT_CMD_CONTROL_COMBINE,
            body_fields={FIELD_OFF_GRID_DOWN: val},
        )
        self._apply_local_property_patch(device_id, {FIELD_OFF_GRID_DOWN: val})

    async def async_set_off_grid_time(self, device_id: str, minutes: int) -> None:
        """Set off grid time."""
        value = int(minutes)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_OFF_GRID_TIME,
            cmd=MQTT_CMD_CONTROL_COMBINE,
            body_fields={FIELD_OFF_GRID_TIME: value},
        )
        self._apply_local_property_patch(device_id, {FIELD_OFF_GRID_TIME: value})

    async def async_set_default_power(self, device_id: str, watts: int) -> None:
        """Set default power."""
        value = int(watts)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_DEFAULT_PW,
            cmd=MQTT_CMD_CONTROL_COMBINE,
            body_fields={FIELD_DEFAULT_PW: value},
        )
        self._apply_local_property_patch(device_id, {FIELD_DEFAULT_PW: value})

    async def async_set_follow_meter(self, device_id: str, enabled: bool) -> None:
        """Set follow meter."""
        val = 1 if enabled else 0
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_FOLLOW_METER_PW,
            cmd=MQTT_CMD_CONTROL_COMBINE,
            body_fields={FIELD_IS_FOLLOW_METER_PW: val},
        )
        self._apply_local_property_patch(device_id, {FIELD_IS_FOLLOW_METER_PW: val})

    async def async_set_storm_warning(self, device_id: str, enabled: bool) -> None:
        """Set storm warning."""
        val = 1 if enabled else 0
        await self._async_publish_command(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_STORM_WARNING,
            cmd=MQTT_CMD_NONE,
            body_fields={FIELD_WPS: val},
        )
        self._apply_local_property_patch(device_id, {FIELD_WPS: val})
        self._apply_local_weather_plan_patch(device_id, {FIELD_WPS: val})

    async def async_set_storm_minutes(self, device_id: str, minutes: int) -> None:
        """Set storm minutes."""
        value = int(minutes)
        await self._async_publish_command(
            device_id,
            message_type=MQTT_MESSAGE_SEND_WEATHER_ALERT,
            action_id=ACTION_ID_STORM_MINUTES,
            cmd=MQTT_CMD_NONE,
            body_fields={FIELD_MINS_INTERVAL: value},
        )
        # Some payloads expose this value as wpc in system/config snapshots.
        self._apply_local_property_patch(
            device_id,
            {FIELD_WPC: value, FIELD_MINS_INTERVAL: value},
        )
        self._apply_local_weather_plan_patch(
            device_id,
            {FIELD_WPC: value, FIELD_MINS_INTERVAL: value},
        )

    async def async_delete_storm_alert(self, device_id: str, alert_id: str) -> None:
        """Delete storm alert."""
        await self._async_publish_command(
            device_id,
            message_type=MQTT_MESSAGE_CANCEL_WEATHER_ALERT,
            action_id=ACTION_ID_DELETE_STORM_ALERT,
            cmd=MQTT_CMD_NONE,
            body_fields={FIELD_ALERT_ID: alert_id},
        )
        self._apply_local_storm_alert_delete_patch(device_id, alert_id)

    def _apply_local_storm_alert_delete_patch(
        self,
        device_id: str,
        alert_id: str,
    ) -> None:
        """Remove a storm alert locally after the app-style delete command."""
        if not self.data or device_id not in self.data:
            return
        payload = dict(self.data[device_id])
        weather_plan = dict(payload.get(PAYLOAD_WEATHER_PLAN) or {})
        storm = weather_plan.get(FIELD_STORM)
        if not isinstance(storm, list):
            return
        updated = [
            item
            for item in storm
            if not (
                isinstance(item, dict)
                and str(item.get(FIELD_ALERT_ID) or "") == str(alert_id)
            )
        ]
        if len(updated) == len(storm):
            return
        weather_plan[FIELD_STORM] = updated
        payload[PAYLOAD_WEATHER_PLAN] = weather_plan
        new_data = dict(self.data)
        new_data[device_id] = payload
        self._push_partial_update(new_data)

    async def async_update_storm_alert_location(
        self,
        device_id: str,
        latitude: float,
        longitude: float,
    ) -> None:
        """Update storm-alert GPS coordinates via HTTP and patch locally.

        Unlike the MQTT-published storm-alert delete, this is a direct HTTP PUT
        to ``device/location``; it mirrors the system-rename write/patch/refresh
        shape so dependent entities reflect the new location immediately.
        """
        await self.api.async_update_location(
            device_id=device_id,
            latitude=latitude,
            longitude=longitude,
        )
        self._apply_local_location_patch(device_id, latitude, longitude)
        await self.async_request_refresh()
        self._apply_local_location_patch(device_id, latitude, longitude)

    def _apply_local_location_patch(
        self,
        device_id: str,
        latitude: float,
        longitude: float,
    ) -> None:
        """Mirror a location update into the device's cached location block."""
        if not self.data or device_id not in self.data:
            return
        payload = dict(self.data[device_id])
        location = dict(payload.get(PAYLOAD_LOCATION) or {})
        location[FIELD_LATITUDE] = latitude
        location[FIELD_LONGITUDE] = longitude
        payload[PAYLOAD_LOCATION] = location
        new_data = dict(self.data)
        new_data[device_id] = payload
        self._push_partial_update(new_data)

    async def async_set_temp_unit(self, device_id: str, unit: int) -> None:
        """Set temp unit."""
        value = int(unit)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_COMBINE,
            action_id=ACTION_ID_TEMP_UNIT,
            cmd=MQTT_CMD_CONTROL_COMBINE,
            body_fields={FIELD_TEMP_UNIT: value},
        )
        self._apply_local_property_patch(device_id, {FIELD_TEMP_UNIT: value})

    async def async_set_single_price(self, device_id: str, price_value: float) -> None:
        """Set single price."""
        self._require_home_config_context(device_id, "set single tariff")
        price = safe_float(price_value)
        if price is None or not math.isfinite(price) or price < 0:
            msg = f"Cannot set single tariff for {device_id}: invalid singlePrice"
            raise HomeAssistantError(msg)
        system_id = self._resolve_system_id(device_id)
        if not system_id:
            msg = f"Cannot set single tariff for {device_id}: missing systemId"
            raise UpdateFailed(
                msg,
            )
        current = ((self.data or {}).get(device_id, {}) or {}).get(PAYLOAD_PRICE) or {}
        currency = (
            current.get(FIELD_SINGLE_CURRENCY)
            or current.get(FIELD_CURRENCY)
            or current.get(FIELD_SINGLE_CURRENCY_CODE)
            or current.get(FIELD_CURRENCY_CODE)
            or "€"
        )
        try:
            success = await self.api.async_set_single_mode(
                system_id=system_id,
                single_price=price,
                currency=str(currency),
            )
        except JackeryAuthError as err:
            _raise_config_entry_auth_failed(
                "Jackery credentials were rejected while saving the single tariff",
                err,
            )
        if not success:
            msg = (
                f"Cannot set single tariff for {device_id}: API rejected single tariff"
            )
            raise HomeAssistantError(msg)
        self._invalidate_system_cache(system_id, PAYLOAD_PRICE)
        self._apply_local_price_patch(
            device_id,
            {
                FIELD_DYNAMIC_OR_SINGLE: 2,
                FIELD_SINGLE_PRICE: round(price, 4),
            },
        )

    async def async_set_price_mode_single(self, device_id: str) -> None:
        """Set price mode single."""
        self._require_home_config_context(device_id, "set single tariff mode")
        current = ((self.data or {}).get(device_id, {}) or {}).get(PAYLOAD_PRICE) or {}
        single_price = current.get(FIELD_SINGLE_PRICE)
        if single_price is None:
            system_id = self._resolve_system_id(device_id)
            if not system_id:
                msg = (
                    f"Cannot switch to single tariff for {device_id}: missing systemId"
                )
                raise HomeAssistantError(
                    msg,
                )
            try:
                latest = await self.api.async_get_power_price(system_id)
            except JackeryAuthError as err:
                _raise_config_entry_auth_failed(
                    "Jackery credentials were rejected"
                    " while reading the current tariff",
                    err,
                )
            except JackeryError as err:
                msg = f"Cannot switch to single tariff for {device_id}: {err}"
                raise HomeAssistantError(
                    msg,
                ) from err
            if isinstance(latest, dict):
                single_price = latest.get(FIELD_SINGLE_PRICE)
        if single_price is None:
            msg = f"Cannot switch to single tariff for {device_id}: missing singlePrice"
            raise HomeAssistantError(
                msg,
            )
        price = safe_float(single_price)
        if price is None or not math.isfinite(price):
            msg = f"Cannot switch to single tariff for {device_id}: invalid singlePrice"
            raise HomeAssistantError(msg)
        await self.async_set_single_price(device_id, price)

    @staticmethod
    def _valid_price_sources(sources: object) -> list[dict[str, Any]]:
        return valid_price_sources(sources)

    async def _async_price_sources_for_device(
        self,
        device_id: str,
    ) -> list[dict[str, Any]]:
        self._require_home_config_context(device_id, "read dynamic price sources")
        payload = (self.data or {}).get(device_id, {}) or {}
        sources = self._valid_price_sources(payload.get(PAYLOAD_PRICE_SOURCES))
        if sources:
            return sources

        system_id = self._resolve_system_id(device_id)
        if not system_id:
            return []
        try:
            sources = self._valid_price_sources(
                await self.api.async_get_price_sources(system_id),
            )
        except JackeryAuthError as err:
            _raise_config_entry_auth_failed(
                "Jackery credentials were rejected while reading price sources",
                err,
            )
        except JackeryError as err:
            _LOGGER.debug("price source fetch failed for %s: %s", device_id, err)
            return []

        if self.data and device_id in self.data:
            new_data = dict(self.data)
            entry = dict(new_data[device_id])
            entry[PAYLOAD_PRICE_SOURCES] = sources
            new_data[device_id] = entry
            self._push_partial_update(new_data)
        return sources

    def _device_country_code(self, device_id: str) -> str | None:
        payload = (self.data or {}).get(device_id, {}) or {}
        for section_name in (PAYLOAD_SYSTEM, PAYLOAD_DEVICE, PAYLOAD_DISCOVERY):
            section = payload.get(section_name) or {}
            if not isinstance(section, dict):
                continue
            raw = (
                section.get(FIELD_COUNTRY_CODE)
                or section.get(FIELD_COUNTRY)
                or section.get(FIELD_SYSTEM_REGION)
            )
            if raw not in {None, ""}:
                return str(raw).strip().upper()
        return None

    def _source_region_for_device(
        self,
        device_id: str,
        source: dict[str, Any],
    ) -> str | None:
        regions = normalized_source_regions(source)
        if not regions:
            return None
        country = self._device_country_code(device_id)
        if country:
            for region in regions:
                if region == country:
                    return region
        return regions[0]

    def _find_matching_price_source(
        self,
        device_id: str,
        sources: list[dict[str, Any]],
        current: dict[str, Any],
    ) -> dict[str, Any] | None:
        company_id = normalized_company_id(current.get(FIELD_PLATFORM_COMPANY_ID))
        if company_id is None:
            return None
        region = normalized_region(current.get(FIELD_SYSTEM_REGION))
        country = self._device_country_code(device_id)
        matches = [
            source
            for source in sources
            if normalized_company_id(source.get(FIELD_PLATFORM_COMPANY_ID))
            == company_id
        ]
        if not matches:
            return None
        if region is not None:
            for source in matches:
                if region in normalized_source_regions(source):
                    return source
        if country:
            for source in matches:
                if country in normalized_source_regions(source):
                    return source
        return matches[0] if len(matches) == 1 else None

    async def async_set_price_source(
        self,
        device_id: str,
        source: dict[str, Any],
    ) -> None:
        """Select a dynamic-price provider via the app's saveDynamicMode API."""
        self._require_home_config_context(device_id, "set dynamic tariff provider")
        system_id = self._resolve_system_id(device_id)
        if not system_id:
            msg = f"Cannot set dynamic tariff for {device_id}: missing systemId"
            raise HomeAssistantError(
                msg,
            )

        region = self._source_region_for_device(device_id, source)
        company_id_int = normalized_company_id(source.get(FIELD_PLATFORM_COMPANY_ID))
        if company_id_int is None or not region:
            msg = (
                "Cannot set dynamic tariff: selected provider is missing "
                "platformCompanyId/country."
            )
            raise HomeAssistantError(
                msg,
            )

        try:
            success = await self.api.async_set_dynamic_mode(
                system_id=system_id,
                platform_company_id=company_id_int,
                system_region=region,
            )
        except JackeryAuthError as err:
            _raise_config_entry_auth_failed(
                "Jackery credentials were rejected while saving the dynamic tariff",
                err,
            )
        if not success:
            msg = (
                f"Cannot set dynamic tariff for {device_id}: "
                "API rejected dynamic tariff"
            )
            raise HomeAssistantError(msg)
        self._invalidate_system_cache(system_id, PAYLOAD_PRICE)
        self._apply_local_price_patch(
            device_id,
            {
                FIELD_DYNAMIC_OR_SINGLE: 1,
                FIELD_PLATFORM_COMPANY_ID: company_id_int,
                FIELD_SYSTEM_REGION: region,
                FIELD_COMPANY_NAME: first_nonblank_source_name(
                    source,
                    FIELD_COMPANY_NAME,
                    FIELD_NAME,
                ),
                FIELD_POWER_PRICE_RESOURCE: source.get(FIELD_CID),
                FIELD_LOGIN_ALLOWED: source.get(FIELD_LOGIN_ALLOWED),
            },
        )

    async def async_set_price_mode_dynamic(self, device_id: str) -> None:
        """Set price mode dynamic."""
        self._require_home_config_context(device_id, "set dynamic tariff mode")
        system_id = self._resolve_system_id(device_id)
        if not system_id:
            msg = f"Cannot set dynamic tariff for {device_id}: missing systemId"
            raise HomeAssistantError(
                msg,
            )
        current = ((self.data or {}).get(device_id, {}) or {}).get(PAYLOAD_PRICE) or {}
        company_id_int = normalized_company_id(current.get(FIELD_PLATFORM_COMPANY_ID))
        region = normalized_region(current.get(FIELD_SYSTEM_REGION))
        if company_id_int is None or region is None:
            sources = await self._async_price_sources_for_device(device_id)
            source = self._find_matching_price_source(device_id, sources, current)
            if source is not None:
                await self.async_set_price_source(device_id, source)
                return
            if len(sources) == 1:
                await self.async_set_price_source(device_id, sources[0])
                return
            msg = (
                "Dynamic tariff requires provider selection. Use the "
                "'Electricity price provider' select entity first."
            )
            raise HomeAssistantError(
                msg,
            )
        try:
            success = await self.api.async_set_dynamic_mode(
                system_id=system_id,
                platform_company_id=company_id_int,
                system_region=region,
            )
        except JackeryAuthError as err:
            _raise_config_entry_auth_failed(
                "Jackery credentials were rejected while saving the dynamic tariff",
                err,
            )
        if not success:
            msg = (
                f"Cannot set dynamic tariff for {device_id}: "
                "API rejected dynamic tariff"
            )
            raise HomeAssistantError(msg)
        self._invalidate_system_cache(system_id, PAYLOAD_PRICE)
        self._apply_local_price_patch(
            device_id,
            {
                FIELD_DYNAMIC_OR_SINGLE: 1,
                FIELD_PLATFORM_COMPANY_ID: company_id_int,
                FIELD_SYSTEM_REGION: region,
            },
        )

    async def async_query_system_info(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query system info."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_COMBINE_DATA,
            action_id=ACTION_ID_QUERY_COMBINE_DATA,
            cmd=MQTT_CMD_QUERY_COMBINE_DATA,
            body_fields={},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    @classmethod
    def _http_shadow_candidates(
        cls,
        entry: dict[str, Any],
        dev_type: int,
    ) -> list[tuple[str, int]]:
        """Return known accessory serials safe for one documented subShadow read."""
        candidates = [
            accessory
            for accessory in cls._entry_accessories(entry)
            if subdevice_dev_type(accessory) == dev_type
        ]
        bucket = cls._SHADOW_DEV_TYPE_BUCKETS.get(dev_type)
        bucket_value = entry.get(bucket) if bucket is not None else None
        if isinstance(bucket_value, dict):
            candidates.append(bucket_value)
        elif isinstance(bucket_value, list):
            candidates.extend(
                item
                for item in bucket_value
                if isinstance(item, dict)
                and (
                    dev_type != SUBDEVICE_DEV_TYPE_COMBO
                    or subdevice_dev_type(item) == dev_type
                )
            )

        unique: dict[str, tuple[str, int]] = {}
        for candidate in candidates:
            serial = subdevice_serial(candidate)
            if serial is not None:
                unique.setdefault(serial, (serial, dev_type))
        return list(unique.values())

    @classmethod
    def _documented_http_shadow_response_recognized(
        cls,
        response: dict[str, Any],
        *,
        kind: str,
        dev_type: int | None,
    ) -> bool:
        """Return whether a shadow response matches its documented payload family."""
        recognized = False
        if kind == "system_shadow":
            recognized = any(
                not is_blank(response.get(key))
                for key in cls._SYSTEM_INFO_KEYS | cls._SUBDEVICE_MAIN_MIRROR_KEYS
            )
        elif dev_type == SUBDEVICE_DEV_TYPE_BATTERY_PACK:
            recognized = bool(cls._battery_packs_from_source(response))
        elif dev_type == SUBDEVICE_DEV_TYPE_CT:
            recognized = (
                cls._find_dict_with_any_key(response, cls._CT_METER_KEYS) is not None
            )
        elif dev_type == SUBDEVICE_DEV_TYPE_METER_HEAD:
            collectors = response.get(FIELD_COLLECTORS)
            recognized = isinstance(collectors, list) and bool(collectors)
        elif dev_type == SUBDEVICE_DEV_TYPE_SOCKET:
            plugs = response.get(FIELD_PLUGS)
            recognized = isinstance(plugs, list) and bool(plugs)
        elif dev_type == SUBDEVICE_DEV_TYPE_COMBO:
            sub_devices = response.get(FIELD_SUB_DEVICE)
            recognized = isinstance(sub_devices, list) and bool(sub_devices)
        return recognized

    def _documented_http_read_requests(
        self,
        device_id: str,
        entry: dict[str, Any],
        options: _DocumentedHttpReadOptions,
    ) -> list[_DocumentedHttpRequest]:
        """Build all documented HTTP read awaitables before gathering them."""
        parent_sn = self._shadow_parent_device_sn(entry)
        requests: list[_DocumentedHttpRequest] = []
        if options.get("device_property", False):
            requests.append((
                "device_property",
                None,
                None,
                self.api.async_get_device_property(device_id),
            ))
        if options.get("system_shadow", False) and parent_sn:
            system_id = self._shadow_system_id(entry)
            if system_id is not None:
                requests.append((
                    "system_shadow",
                    None,
                    system_id,
                    self.api.async_get_system_shadow(
                        device_sn=parent_sn,
                        diy_sn=system_id,
                    ),
                ))
        battery_packs = options.get("battery_packs", False)
        shadow_types = {
            dev_type
            for dev_type in (
                SUBDEVICE_DEV_TYPE_BATTERY_PACK if battery_packs else None,
                options.get("subdevice_dev_type"),
            )
            if dev_type is not None
        }
        if battery_packs and parent_sn:
            requests.append((
                "battery_pack_list",
                SUBDEVICE_DEV_TYPE_BATTERY_PACK,
                None,
                self.api.async_get_battery_pack_list(parent_sn),
            ))
        if parent_sn:
            for dev_type in shadow_types:
                for subdevice_sn, _ in self._http_shadow_candidates(entry, dev_type):
                    requests.append((
                        "sub_shadow",
                        dev_type,
                        subdevice_sn,
                        self.api.async_get_sub_shadow(
                            dev_type=str(dev_type),
                            device_sn=parent_sn,
                            sub_device_sn=subdevice_sn,
                        ),
                    ))
        return requests

    def _merge_documented_device_property_read(
        self,
        device_id: str,
        working: dict[str, Any],
        result: object,
    ) -> tuple[bool, bool]:
        """Merge one recognized HTTP device-property response."""
        if not isinstance(result, dict) or not result:
            return False, False
        raw_properties = result.get(PAYLOAD_PROPERTIES)
        device_meta = result.get(PAYLOAD_DEVICE)
        http_properties = (
            sanitize_main_properties(raw_properties)
            if isinstance(raw_properties, dict)
            else {}
        )
        recognized = bool(http_properties) or (
            isinstance(device_meta, dict) and bool(device_meta)
        )
        if not recognized:
            return False, False
        if isinstance(raw_properties, dict):
            working[PAYLOAD_HTTP_PROPERTIES] = http_properties
            working[PAYLOAD_PROPERTIES] = self._merge_main_properties_for_device(
                device_id,
                working.get(PAYLOAD_PROPERTIES) or {},
                http_properties,
                source=TransportSource.HTTP,
            )
        if isinstance(device_meta, dict):
            working[PAYLOAD_DEVICE] = merge_present_dict_values(
                working.get(PAYLOAD_DEVICE) or {},
                device_meta,
            )
        self._last_http_device_refresh_monotonic[device_id] = time.monotonic()
        return True, True

    def _merge_documented_battery_pack_list_read(
        self,
        device_id: str,
        working: dict[str, Any],
        result: object,
    ) -> tuple[bool, bool]:
        """Merge one recognized HTTP battery-pack list."""
        if not isinstance(result, list) or not result:
            return False, False
        merged = self._merge_subdevice_data(
            working,
            {FIELD_BATTERY_PACKS: result},
            device_id=device_id,
            source_transport=TransportSource.HTTP,
        )
        return True, merged

    def _merge_documented_shadow_read(
        self,
        device_id: str,
        working: dict[str, Any],
        result: object,
        *,
        kind: str,
        dev_type: int | None,
    ) -> tuple[bool, bool]:
        """Merge one recognized system or subdevice shadow response."""
        if not isinstance(result, dict) or not result:
            return False, False
        merged = self._merge_subdevice_data(
            working,
            result,
            device_id=device_id,
            source_transport=TransportSource.HTTP,
        )
        if kind == "system_shadow":
            merged = (
                self._merge_system_info_fields(device_id, working, result) or merged
            )
        recognized = merged or self._documented_http_shadow_response_recognized(
            result,
            kind=kind,
            dev_type=dev_type,
        )
        return recognized, merged

    def _merge_documented_http_read_result(
        self,
        device_id: str,
        working: dict[str, Any],
        result: object,
        *,
        kind: str,
        dev_type: int | None,
    ) -> tuple[bool, bool]:
        """Dispatch one documented response to its family-specific merger."""
        if kind == "device_property":
            return self._merge_documented_device_property_read(
                device_id,
                working,
                result,
            )
        if kind == "battery_pack_list":
            return self._merge_documented_battery_pack_list_read(
                device_id,
                working,
                result,
            )
        return self._merge_documented_shadow_read(
            device_id,
            working,
            result,
            kind=kind,
            dev_type=dev_type,
        )

    async def async_refresh_documented_http_read(
        self,
        device_id: str,
        *,
        device_property: bool = False,
        system_shadow: bool = False,
        battery_packs: bool = False,
        subdevice_dev_type: int | None = None,
    ) -> bool:
        """Refresh one documented read surface over HTTP and merge it safely.

        This is the independent HTTP half of a manual refresh button. The button
        runs its BLE -> cloud-MQTT query concurrently. HTTP responses use the same
        source-aware merge sinks as normal polling, so fresh local/BLE/cloud
        fields retain precedence while HTTP-only or missing fields are filled.

        Returns:
            True when at least one response matched its documented HTTP payload
            family, even when source priority made the merge a state no-op.
        """
        entry = (self.data or {}).get(device_id)
        if not isinstance(entry, dict):
            return False

        options: _DocumentedHttpReadOptions = {
            "device_property": device_property,
            "system_shadow": system_shadow,
            "battery_packs": battery_packs,
            "subdevice_dev_type": subdevice_dev_type,
        }
        requests = self._documented_http_read_requests(device_id, entry, options)
        if not requests:
            return False

        results = await asyncio.gather(
            *(request[3] for request in requests),
            return_exceptions=True,
        )
        # A BLE/MQTT/local-MQTT frame may arrive while the HTTP requests are
        # awaiting I/O. Merge into that latest snapshot, not the pre-await
        # entry, so the manual refresh cannot replay stale live values.
        latest_entry = (self.data or {}).get(device_id)
        working = dict(latest_entry) if isinstance(latest_entry, dict) else dict(entry)
        usable = False
        response_succeeded = False
        for (kind, dev_type, identity, _request), result in zip(
            requests,
            results,
            strict=True,
        ):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                _LOGGER.debug(
                    "Jackery documented HTTP read %s failed for %s/%s: %s",
                    kind,
                    device_id,
                    identity or dev_type or "main",
                    exception_debug_message(result),
                )
                continue
            succeeded, changed = self._merge_documented_http_read_result(
                device_id,
                working,
                result,
                kind=kind,
                dev_type=dev_type,
            )
            response_succeeded = succeeded or response_succeeded
            usable = changed or usable

        if usable:
            self._push_partial_update({device_id: working})
        return response_succeeded

    async def async_query_device_info(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query the app's device-property snapshot over MQTT."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_DEVICE_PROPERTY,
            action_id=ACTION_ID_QUERY_DEVICE_PROPERTY,
            cmd=MQTT_CMD_QUERY_DEVICE_PROPERTY,
            body_fields={},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    async def async_query_wifi_list(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
    ) -> None:
        """Query nearby Wi-Fi list (READ_WIFI_LIST, actionId 3001/cmd 1)."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_READ_WIFI_LIST,
            cmd=MQTT_CMD_READ_WIFI_LIST,
            body_fields={},
            ensure_mqtt=ensure_mqtt,
        )

    async def async_get_time_zone(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
    ) -> None:
        """Query device time-zone config (GET_TIME_ZONE, actionId 3004/cmd 22)."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_GET_TIME_ZONE,
            cmd=MQTT_CMD_GET_TIME_ZONE,
            body_fields={},
            ensure_mqtt=ensure_mqtt,
        )

    def _time_zone_command_body(
        self,
        timezone_name: str | None = None,
    ) -> tuple[str, dict[str, Any], int]:
        """Build the app time-zone command body shared by home and portable devices."""
        name = (timezone_name or self.hass.config.time_zone or "UTC").strip()
        timezone = dt_util.get_time_zone(name)
        if timezone is None:
            msg = f"Invalid time zone: {name}"
            raise HomeAssistantError(msg)
        now = dt_util.now(timezone)
        offset = now.utcoffset()
        utc_offset_seconds = int(offset.total_seconds()) if offset is not None else 0
        return (
            name,
            {
                FIELD_UO: utc_offset_seconds,
                FIELD_TIMEZONE: name,
            },
            int(now.timestamp()),
        )

    async def async_send_time_zone(
        self,
        device_id: str,
        *,
        timezone_name: str | None = None,
        ensure_mqtt: bool = True,
    ) -> None:
        """Sync the Home Assistant time zone via the app's SEND_TIME_ZONE body."""
        name, body, timestamp = self._time_zone_command_body(timezone_name)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_SEND_TIME_ZONE,
            cmd=MQTT_CMD_SEND_TIME_ZONE,
            body_fields=body,
            ble_extra_body_fields={FIELD_TS: timestamp},
            ensure_mqtt=ensure_mqtt,
        )
        self._apply_local_system_patch(device_id, {FIELD_TIMEZONE: name})

    async def async_sync_grid_standard(
        self,
        device_id: str,
        safety: int,
        *,
        ensure_mqtt: bool = True,
    ) -> None:
        """Sync the app grid standard (SYNC_GRID_STANDARD, actionId 3010/cmd 105)."""
        value = int(safety)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_SYNC_GRID_STANDARD,
            cmd=MQTT_CMD_SYNC_GRID_STANDARD,
            body_fields={FIELD_SAFETY: value, FIELD_UNBIND: 1},
            ensure_mqtt=ensure_mqtt,
        )
        self._apply_local_system_patch(device_id, {FIELD_GRID_STANDARD: str(value)})

    async def async_sync_mqtt_connect_info(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
    ) -> None:
        """Sync app cloud-MQTT broker endpoint to device (3005/cmd 99)."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_SYNC_MQTT_CONNECT_INFO,
            cmd=MQTT_CMD_SYNC_MQTT_CONNECT_INFO,
            body_fields={FIELD_HOST: MQTT_HOST, "port": MQTT_PORT},
            ensure_mqtt=ensure_mqtt,
        )

    async def async_query_device_ota_version(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
    ) -> None:
        """Query device OTA version with the command family matching the device."""
        action_id = (
            ACTION_ID_PORTABLE_OTA_VERSION
            if self._is_portable_device_id(device_id)
            else ACTION_ID_GET_DEVICE_OTA_VERSION
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID.get(
                action_id,
                MQTT_CMD_GET_DEVICE_OTA_VERSION,
            ),
            body_fields={},
            ensure_mqtt=ensure_mqtt,
        )

    async def async_notify_device_can_ota(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
    ) -> None:
        """Notify device that OTA update is available (NOTIFY_DEVICE_CAN_OTA, 3007/cmd.

        101).
        """
        action_id = (
            ACTION_ID_PORTABLE_NOTIFY_CAN_OTA
            if self._is_portable_device_id(device_id)
            else ACTION_ID_NOTIFY_DEVICE_CAN_OTA
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID.get(
                action_id,
                MQTT_CMD_NOTIFY_DEVICE_CAN_OTA,
            ),
            body_fields={},
            ensure_mqtt=ensure_mqtt,
        )

    async def async_notify_device_ota_total_page(
        self,
        device_id: str,
        *,
        total_pages: int,
        ensure_mqtt: bool = True,
    ) -> None:
        """Tell device the total OTA page count (NOTIFY_DEVICE_OTA_TOTAL_PAGE, 3008/cmd.

        102).
        """
        action_id = (
            ACTION_ID_PORTABLE_NOTIFY_OTA_TOTAL_PAGE
            if self._is_portable_device_id(device_id)
            else ACTION_ID_NOTIFY_DEVICE_OTA_TOTAL_PAGE
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID.get(
                action_id,
                MQTT_CMD_NOTIFY_DEVICE_OTA_TOTAL_PAGE,
            ),
            body_fields={"totalPages": total_pages},
            ensure_mqtt=ensure_mqtt,
        )

    async def async_device_get_ota_page_data(
        self,
        device_id: str,
        *,
        page_index: int,
        ensure_mqtt: bool = True,
    ) -> None:
        """Request OTA firmware page data from device (DEVICE_GET_OTA_PAGE_DATA,.

        3009/cmd 103).
        """
        action_id = (
            ACTION_ID_PORTABLE_OTA_PAGE_DATA
            if self._is_portable_device_id(device_id)
            else ACTION_ID_DEVICE_GET_OTA_PAGE_DATA
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID.get(
                action_id,
                MQTT_CMD_DEVICE_GET_OTA_PAGE_DATA,
            ),
            body_fields={"pageIndex": page_index},
            ensure_mqtt=ensure_mqtt,
        )

    def _is_portable_device_id(self, device_id: str) -> bool:
        """Return True when discovery marked the device as legacy portable."""
        payload = self.data.get(device_id) if isinstance(self.data, dict) else None
        if not isinstance(payload, dict):
            return False
        for section in (PAYLOAD_DEVICE, PAYLOAD_DISCOVERY, PAYLOAD_DEVICE_META):
            meta = payload.get(section)
            if (
                isinstance(meta, Mapping)
                and meta.get(PAYLOAD_DISCOVERY_SOURCE)
                == DISCOVERY_SOURCE_LEGACY_BIND_LIST
            ):
                return True
        return False

    async def async_query_weather_plan(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query weather plan."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_WEATHER_PLAN,
            action_id=ACTION_ID_QUERY_WEATHER_PLAN,
            cmd=MQTT_CMD_QUERY_WEATHER_PLAN,
            body_fields={},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    async def async_query_wifi_config(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
    ) -> None:
        """Query the app Wi-Fi config with the matching command family."""
        action_id = (
            ACTION_ID_PORTABLE_GET_WIFI_CONFIG
            if self._is_portable_device_id(device_id)
            else ACTION_ID_QUERY_WIFI_CONFIG
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_WIFI_CONFIG,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID.get(
                action_id,
                MQTT_CMD_QUERY_WIFI_CONFIG,
            ),
            body_fields={},
            ensure_mqtt=ensure_mqtt,
        )

    # ------------------------------------------------------------------
    # Third-party MQTT bridge (actionId 3046/3047)
    # ------------------------------------------------------------------
    # Per ``HomeCmdAction.smali``: ``SET_THIRD_PARTY_MQTT_CONFIG``
    # (cmd=113 ``ThirdPartMQTTConfig``) and ``GET_THIRD_PARTY_MQTT_CONFIG``
    # (cmd=114 ``QueryThirdPartMQTTConfig``). Body schema from
    # ``ThirdPartyMqttBody.smali``:

    #     {"enable":0|1, "ip":<str>, "port":<int>,
    #      "userName":<str>, "password":<str>, "token":<str>}

    # These methods bypass the REST relay and publish the same app command
    # body to the device over the available write transport.

    # App 2.4.0 ``MqttMsgActivity.initData$lambda$10`` reuses a decoded token
    # when present and otherwise generates nine decimal digits with
    # ``Random.nextInt(10)``. ``HomeDeviceController.t1`` then sends
    # ``userName``/``password``/``token`` through the bb/* codec before
    # publishing. For SolarVault home devices the concrete codec is AES/CBC
    # with the decoded bluetoothKey as key+IV and Base64 ciphertext output.

    def _stable_third_party_mqtt_token(self, token: object) -> tuple[str, bool]:
        """Return a stable App-style token and persist a generated fallback."""
        options = dict(self.entry.options)
        prior_token = self._generated_third_party_mqtt_token or options.get(
            CONF_THIRD_PARTY_MQTT_TOKEN,
        )
        result_token, use_generated, new_generated = stable_third_party_mqtt_token(
            token,
            prior_token,
        )
        if new_generated is not None:
            self._generated_third_party_mqtt_token = new_generated
            if options.get(CONF_THIRD_PARTY_MQTT_TOKEN) != new_generated:
                options[CONF_THIRD_PARTY_MQTT_TOKEN] = new_generated
                self.hass.config_entries.async_update_entry(
                    self.entry,
                    options=options,
                )
            _LOGGER.debug("Jackery: generated stable 9-digit third-party MQTT token")
        return result_token, use_generated

    def _decode_third_party_mqtt_config_body(
        self,
        device_id: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Decode app-encoded ThirdPartMQTTConfig credential fields."""
        bluetooth_key = self.device_bluetooth_key(device_id)
        if bluetooth_key is None and not self._has_encoded_third_party_mqtt_field(
            body,
        ):
            return dict(body)
        return decode_third_party_mqtt_config_body(
            body,
            bluetooth_key,
        )

    def _store_third_party_mqtt_config_body(
        self,
        device_id: str,
        body: dict[str, Any],
        action_id: int | None,
    ) -> dict[str, Any]:
        """Decode a device-reported 3047 config and wake readback waiters."""
        decoded = self._decode_third_party_mqtt_config_body(device_id, body)
        config_keys = (
            FIELD_THIRD_PARTY_MQTT_ENABLE,
            FIELD_THIRD_PARTY_MQTT_IP,
            FIELD_THIRD_PARTY_MQTT_PORT,
            *_THIRD_PARTY_MQTT_CONFIG_KEYS,
        )
        config: dict[str, Any] = {
            key: decoded[key] for key in config_keys if key in decoded
        }
        for meta_key in (
            "_ha_plaintext",
            "_decoded_fields",
            "_decode_failed_fields",
            "_decode_error",
        ):
            if meta_key in decoded:
                config[meta_key] = decoded[meta_key]
        is_complete_readback = (
            action_id == ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG
            and self._third_party_mqtt_config_readback_complete(config)
        )
        has_usable_token = (
            action_id == ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG
            and self._third_party_mqtt_token_readback_usable(config)
        )
        if has_usable_token:
            self._remember_local_mqtt_device_token(
                device_id,
                config.get(FIELD_THIRD_PARTY_MQTT_TOKEN),
            )
        waiter_was_active = False
        if is_complete_readback or has_usable_token:
            waiters = self._third_party_mqtt_config_waiters.get(device_id, [])
            for waiter in tuple(waiters):
                if not waiter.done():
                    waiter_was_active = True
                    waiter.set_result(dict(config))
        if (
            is_complete_readback
            and not waiter_was_active
            and self._local_mqtt_config_observer is not None
        ):
            self._local_mqtt_config_observer(dict(config))
        return config

    @staticmethod
    def _third_party_mqtt_config_readback_complete(
        config: dict[str, Any],
    ) -> bool:
        """Return whether a 3047 body can confirm all documented fields."""
        required_fields = {
            FIELD_THIRD_PARTY_MQTT_ENABLE,
            FIELD_THIRD_PARTY_MQTT_IP,
            FIELD_THIRD_PARTY_MQTT_PORT,
            FIELD_THIRD_PARTY_MQTT_USERNAME,
            FIELD_THIRD_PARTY_MQTT_PASSWORD,
            FIELD_THIRD_PARTY_MQTT_TOKEN,
        }
        failed_fields = config.get("_decode_failed_fields")
        decode_error = config.get("_decode_error")
        return (
            required_fields <= config.keys()
            and not failed_fields
            and not decode_error
            and bool(str(config.get(FIELD_THIRD_PARTY_MQTT_IP) or "").strip())
            and (safe_int(config.get(FIELD_THIRD_PARTY_MQTT_PORT)) or 0) > 0
            # Anonymous brokers legitimately use blank username/password.
            # The token alone must be non-empty because it is the device-owned
            # value needed before the next 3046 write.
            and bool(str(config.get(FIELD_THIRD_PARTY_MQTT_TOKEN) or ""))
        )

    @staticmethod
    def _third_party_mqtt_token_readback_usable(config: dict[str, Any]) -> bool:
        """Return whether 3047 proved a reusable plaintext device token."""
        failed_fields = set(config.get("_decode_failed_fields") or ())
        return bool(
            not config.get("_decode_error")
            and FIELD_THIRD_PARTY_MQTT_TOKEN not in failed_fields
            and str(config.get(FIELD_THIRD_PARTY_MQTT_TOKEN) or "")
        )

    def set_local_mqtt_config_observer(
        self,
        observer: Callable[[dict[str, Any]], None],
    ) -> None:
        """Register the entry-runtime callback for confirmed 3047 readbacks."""
        self._local_mqtt_config_observer = observer

    def set_device_registry_observer(
        self,
        observer: Callable[[Mapping[str, dict[str, Any]]], None],
    ) -> None:
        """Register a synchronous parent-device hook before listener updates."""
        self._device_registry_observer = observer

    @staticmethod
    def _has_encoded_third_party_mqtt_field(body: dict[str, Any]) -> bool:
        """Return True when credential fields look like app AES/Base64 ciphertext."""
        for key in _THIRD_PARTY_MQTT_CONFIG_KEYS:
            value = body.get(key)
            if not isinstance(value, str) or not value:
                continue
            try:
                decoded = base64.b64decode(value, validate=True)
            except (binascii.Error, ValueError):  # fmt: skip
                continue
            if decoded and len(decoded) % 16 == 0:
                return True
        return False

    def third_party_mqtt_config_plaintext(self, device_id: str) -> dict[str, Any]:
        """Return plaintext third-party MQTT config for HA entities."""
        device_data = (self.data or {}).get(device_id)
        current = (
            device_data.get(PAYLOAD_THIRD_PARTY_MQTT_CONFIG)
            if isinstance(device_data, dict)
            else None
        )
        prior_generated = (
            current.get(FIELD_THIRD_PARTY_MQTT_TOKEN)
            if isinstance(current, dict)
            else None
        )
        return third_party_mqtt_config_plaintext(
            dict(self.entry.options),
            prior_generated,
            device_data,
        )

    @staticmethod
    def _third_party_mqtt_config_mismatches(
        observed: dict[str, Any],
        expected: dict[str, Any],
    ) -> tuple[str, ...]:
        """Return app config field names whose 3047 readback differs."""
        mismatches: list[str] = []
        for key in (
            FIELD_THIRD_PARTY_MQTT_ENABLE,
            FIELD_THIRD_PARTY_MQTT_IP,
            FIELD_THIRD_PARTY_MQTT_PORT,
            FIELD_THIRD_PARTY_MQTT_USERNAME,
            FIELD_THIRD_PARTY_MQTT_PASSWORD,
            FIELD_THIRD_PARTY_MQTT_TOKEN,
        ):
            if key not in observed:
                mismatches.append(key)
                continue
            if key == FIELD_THIRD_PARTY_MQTT_ENABLE:
                observed_bool = safe_bool(observed.get(key))
                expected_bool = safe_bool(expected.get(key))
                if observed_bool is not expected_bool:
                    mismatches.append(key)
                continue
            if key == FIELD_THIRD_PARTY_MQTT_PORT:
                if safe_int(observed.get(key)) != safe_int(expected.get(key)):
                    mismatches.append(key)
                continue
            if key == FIELD_THIRD_PARTY_MQTT_IP:
                observed_value = str(observed.get(key) or "").strip()
                expected_value = str(expected.get(key) or "").strip()
            else:
                # App 2.4.x preserves decoded credentials verbatim.  Do not
                # let trimming make a device-mutated credential look equal.
                observed_value = str(observed.get(key) or "")
                expected_value = str(expected.get(key) or "")
            if observed_value != expected_value:
                mismatches.append(key)
        return tuple(mismatches)

    async def _async_query_third_party_mqtt_config_readback(
        self,
        device_id: str,
        *,
        timeout_sec: float = _THIRD_PARTY_MQTT_READBACK_ATTEMPT_TIMEOUT_SEC,
    ) -> dict[str, Any] | None:
        """Publish 3047 and wait for one complete device-reported config."""
        future: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )
        waiters = self._third_party_mqtt_config_waiters.setdefault(device_id, [])
        waiters.append(future)
        try:
            async with asyncio.timeout(timeout_sec):
                await self.async_query_third_party_mqtt_config(device_id)
                return await future
        except TimeoutError:
            return None
        finally:
            current_waiters = self._third_party_mqtt_config_waiters.get(device_id)
            if current_waiters is not None:
                with contextlib.suppress(ValueError):
                    current_waiters.remove(future)
                if not current_waiters:
                    self._third_party_mqtt_config_waiters.pop(device_id, None)

    def _third_party_mqtt_config_payloads(
        self,
        device_id: str,
        options: _ThirdPartyMqttOptions,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Build the encrypted command body and plaintext readback contract."""
        normalized_token, _ = self._stable_third_party_mqtt_token(
            options.get("token", "")
        )
        bluetooth_key = self.device_bluetooth_key(device_id)
        if bluetooth_key is None:
            msg = "Cannot set third-party MQTT config without device bluetoothKey"
            raise HomeAssistantError(msg)

        expected: dict[str, Any] = {
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1 if options["enable"] else 0,
            FIELD_THIRD_PARTY_MQTT_IP: options["ip"],
            FIELD_THIRD_PARTY_MQTT_PORT: options["port"],
            FIELD_THIRD_PARTY_MQTT_USERNAME: options.get("username", ""),
            FIELD_THIRD_PARTY_MQTT_PASSWORD: options.get("password", ""),
            FIELD_THIRD_PARTY_MQTT_TOKEN: normalized_token,
        }
        try:
            command = dict(expected)
            for key in (
                FIELD_THIRD_PARTY_MQTT_USERNAME,
                FIELD_THIRD_PARTY_MQTT_PASSWORD,
                FIELD_THIRD_PARTY_MQTT_TOKEN,
            ):
                command[key] = encode_third_party_mqtt_field(
                    str(expected[key]),
                    bluetooth_key,
                )
        except ValueError as err:
            msg = f"Cannot encode third-party MQTT credentials: {err}"
            raise HomeAssistantError(msg) from err
        return command, expected

    async def _async_confirm_third_party_mqtt_config(
        self,
        device_id: str,
        expected: dict[str, Any],
    ) -> dict[str, Any]:
        """Wait until 3047 confirms the complete plaintext configuration."""
        readback: dict[str, Any] | None = None
        mismatches: tuple[str, ...] = ()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _THIRD_PARTY_MQTT_READBACK_TIMEOUT_SEC
        for attempt in range(_THIRD_PARTY_MQTT_READBACK_ATTEMPTS):
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            readback = await self._async_query_third_party_mqtt_config_readback(
                device_id,
                timeout_sec=min(
                    remaining,
                    _THIRD_PARTY_MQTT_READBACK_ATTEMPT_TIMEOUT_SEC,
                ),
            )
            if readback is not None:
                mismatches = self._third_party_mqtt_config_mismatches(
                    readback,
                    expected,
                )
                if not mismatches:
                    return readback
            if attempt + 1 < _THIRD_PARTY_MQTT_READBACK_ATTEMPTS:
                remaining = deadline - loop.time()
                if remaining > 0:
                    await asyncio.sleep(
                        min(_THIRD_PARTY_MQTT_READBACK_RETRY_DELAY_SEC, remaining),
                    )
        if readback is None:
            msg = (
                "Third-party MQTT config write was not confirmed by "
                f"3047 readback within {_THIRD_PARTY_MQTT_READBACK_TIMEOUT_SEC:.0f}s"
            )
            raise HomeAssistantError(msg)
        msg = (
            "Third-party MQTT config readback did not match written fields: "
            f"{", ".join(mismatches)}"
        )
        raise HomeAssistantError(msg)

    async def async_update_third_party_mqtt_config(
        self,
        device_id: str,
        updates: dict[str, Any],
    ) -> None:
        """Update one or more ThirdPartMQTTConfig fields via HA entities."""
        config = self.third_party_mqtt_config_plaintext(device_id)
        config.update(updates)
        enabled = safe_bool(config.get(FIELD_THIRD_PARTY_MQTT_ENABLE)) is True
        if enabled and not str(config.get(FIELD_THIRD_PARTY_MQTT_IP) or "").strip():
            msg = "Third-party MQTT host/IP is required"
            raise HomeAssistantError(msg)
        port = safe_int(
            config.get(FIELD_THIRD_PARTY_MQTT_PORT) or DEFAULT_THIRD_PARTY_MQTT_PORT,
        )
        await self.async_set_third_party_mqtt_config(
            device_id,
            enable=enabled,
            ip=str(config.get(FIELD_THIRD_PARTY_MQTT_IP) or "").strip(),
            port=port if port is not None else DEFAULT_THIRD_PARTY_MQTT_PORT,
            username=str(config.get(FIELD_THIRD_PARTY_MQTT_USERNAME) or ""),
            password=str(config.get(FIELD_THIRD_PARTY_MQTT_PASSWORD) or ""),
            token=str(config.get(FIELD_THIRD_PARTY_MQTT_TOKEN) or "").strip(),
        )

    async def async_set_third_party_mqtt_config(
        self,
        device_id: str,
        **options: Unpack[_ThirdPartyMqttOptions],
    ) -> None:
        """Configure the device's third-party MQTT bridge (experimental).

        Publishes ``SET_THIRD_PARTY_MQTT_CONFIG`` (actionId 3046, cmd 113).
        ``userName``, ``password`` and ``token`` use the App's AES/Base64
        codec; ``enable``, ``ip`` and ``port`` remain plain body fields.
        """
        body, expected = self._third_party_mqtt_config_payloads(device_id, options)
        _LOGGER.info(
            "Jackery: publishing SET_THIRD_PARTY_MQTT_CONFIG (3046) to %s "
            "enable=%s target_configured=%s username_set=%s token_set=%s",
            device_id,
            bool(expected[FIELD_THIRD_PARTY_MQTT_ENABLE]),
            bool(expected[FIELD_THIRD_PARTY_MQTT_IP])
            and int(expected[FIELD_THIRD_PARTY_MQTT_PORT]) > 0,
            bool(expected[FIELD_THIRD_PARTY_MQTT_USERNAME]),
            bool(expected[FIELD_THIRD_PARTY_MQTT_TOKEN]),
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_THIRD_PARTY_MQTT_CONFIG,
            action_id=ACTION_ID_SET_THIRD_PARTY_MQTT_CONFIG,
            cmd=MQTT_CMD_THIRD_PARTY_MQTT_CONFIG,
            body_fields=body,
        )
        readback = await self._async_confirm_third_party_mqtt_config(
            device_id,
            expected,
        )
        if self._local_mqtt_config_observer is not None:
            self._local_mqtt_config_observer(dict(readback))
        _LOGGER.info(
            "Jackery: confirmed SET_THIRD_PARTY_MQTT_CONFIG (3046) for %s "
            "via 3047 readback",
            device_id,
        )

    async def async_query_third_party_mqtt_config(
        self,
        device_id: str,
        *,
        allow_ble: bool = True,
    ) -> None:
        """Read back the device's third-party MQTT bridge config (experimental).

        Publishes ``GET_THIRD_PARTY_MQTT_CONFIG`` (actionId 3047, cmd 114).
        The response — if any — arrives on the ``device`` topic and is
        captured in the redacted payload-debug log. Inspect
        ``jackery_solarvault_payload_debug.jsonl`` after calling.
        """
        _LOGGER.info(
            "Jackery: publishing GET_THIRD_PARTY_MQTT_CONFIG "
            "(3047) to %s; check payload_debug log for the response",
            device_id,
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG,
            action_id=ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
            cmd=MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG,
            body_fields={},
            allow_ble=allow_ble,
        )

    async def async_send_device_schedule(
        self,
        device_id: str,
        *,
        action_id: int,
        body: dict[str, Any],
    ) -> None:
        """Publish a DownloadDeviceSchedule frame (cmd=112, actionId 3015-3018).

        Empirical schedule body from Frida-PCAP per
        ``docs/Markdown/MQTT_PROTOCOL.md`` §DownloadDeviceSchedule:
        ``{"actionType": int, "taskType": int, "mode": int, "pw": int,
        "sysSwitch": int, "end": "HH:MM", "loops": "1111111", "start":
        "HH:MM", "tid": "<task-id>", "cmd": 112}``. The body is forwarded
        verbatim so callers can match observed wire layouts without the
        integration locking in one interpretation; only ``cmd`` is
        injected (and overwrites any caller-supplied value) so the
        wire-protocol invariant cmd=112 holds.

        ``action_id`` must be one of ACTION_ID_TIMER_TASK_*
        (3015=add, 3016=delete, 3017=update, 3018=read). The caller is
        responsible for picking the right one; the actionType inside
        the body is independent of the action_id selector per the
        captured frame layout.
        """
        if action_id not in {
            ACTION_ID_TIMER_TASK_ADD,
            ACTION_ID_TIMER_TASK_DELETE,
            ACTION_ID_TIMER_TASK_UPDATE,
            ACTION_ID_TIMER_TASK_READ,
        }:
            msg = (
                "action_id must be one of 3015/3016/3017/3018 "
                "(TIMER_TASK_ADD/DELETE/UPDATE/READ); got "
                f"{action_id!r}"
            )
            raise ValueError(
                msg,
            )
        merged_body = dict(body)
        merged_body[FIELD_CMD] = MQTT_CMD_DOWNLOAD_DEVICE_SCHEDULE
        _LOGGER.debug(
            "Jackery: publishing DownloadDeviceSchedule "
            "(actionId=%s) to %s — body keys=%s",
            action_id,
            device_id,
            sorted(merged_body),
        )
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DOWNLOAD_DEVICE_SCHEDULE,
            action_id=action_id,
            cmd=MQTT_CMD_DOWNLOAD_DEVICE_SCHEDULE,
            body_fields=merged_body,
        )

    async def async_read_device_schedule(
        self,
        device_id: str,
        *,
        task_type: int,
        plug_sn: str = "",
    ) -> None:
        """Read an app schedule bucket via ``TIMER_TASK_READ``.

        Smali ``HomeDeviceController`` builds
        ``{"actionType":4,"taskType":<1|2|3>}`` and adds ``deviceSn`` for
        ``SMART_PLUG_TIMER``. ``cmd=112`` is injected by
        ``async_send_device_schedule``.
        """
        task_type_int = int(task_type)
        if task_type_int not in {
            TIMER_TASK_TYPE_SMART_PLUG,
            TIMER_TASK_TYPE_CUSTOM_MODE,
            TIMER_TASK_TYPE_TIME_ELEC,
        }:
            msg = f"Unsupported task_type {task_type!r}"
            raise ValueError(msg)
        body: dict[str, Any] = {
            FIELD_ACTION_TYPE: TIMER_TASK_ACTION_READ,
            FIELD_TASK_TYPE: task_type_int,
        }
        if task_type_int == TIMER_TASK_TYPE_SMART_PLUG:
            body[FIELD_DEVICE_SN] = str(plug_sn)
        await self.async_send_device_schedule(
            device_id,
            action_id=ACTION_ID_TIMER_TASK_READ,
            body=body,
        )

    async def async_query_battery_packs(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query battery packs (devType=1, ``READ_SUB_DEVICE_BATTERY_PACK``)."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
            action_id=ACTION_ID_SUBDEVICE_3014,
            cmd=MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
            body_fields={FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_BATTERY_PACK},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    async def async_query_smart_meter(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query smart meter / CT (devType=3, ``READ_SUB_DEVICE_CT``)."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
            action_id=ACTION_ID_SUBDEVICE_3031,
            cmd=MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
            body_fields={FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_CT},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    async def async_query_meter_heads(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query meter-head / collector subdevices (devType=4)."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
            action_id=ACTION_ID_SUBDEVICE_3033,
            cmd=MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
            body_fields={FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_METER_HEAD},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    async def async_query_smart_plugs(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query smart plug / socket subdevices.

        Mirrors the Jackery app's ``READ_SUB_DEVICE_SOCKET`` action:
        ``messageType=QuerySubDeviceGroupProperty`` with ``actionId=3032``,
        ``cmd=110`` and ``devType=6`` per ``HomeSubDeviceType.SOCKET``.
        The response arrives as ``UploadSubDeviceGroupProperty`` with a
        ``plugs`` array (see docs/PROTOCOL.md §2 and PROTOCOL.md §3).
        """
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
            action_id=ACTION_ID_SUBDEVICE_3032,
            cmd=MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
            body_fields={FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    async def async_set_smart_plug_switch(
        self,
        device_id: str,
        *,
        plug_sn: str,
        on: bool,
    ) -> None:
        """Toggle a smart plug on or off.

        Mirrors the Jackery app's ``SUB_CONTROL_SOCKET_SWITCH`` (verified
        against ``HomeCmdAction.smali``): ``messageType=ControlSubDevice``,
        ``cmd=111``, ``actionId=3024`` with body ``{devType: 6, deviceSn:
        <plug_sn>, sysSwitch: 0|1}``. The Jackery device echoes the new state
        back in the next ``UploadSubDeviceGroupProperty`` frame for
        ``plugs``.
        """
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_SUB_DEVICE,
            action_id=ACTION_ID_CONTROL_SOCKET_SWITCH,
            cmd=MQTT_CMD_CONTROL_SUB_DEVICE,
            body_fields={
                FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET,
                FIELD_DEVICE_SN: plug_sn,
                FIELD_SYS_SWITCH: 1 if on else 0,
            },
        )
        # Optimistic local update so the entity reflects the new state until
        # next ``UploadSubDeviceGroupProperty`` frame confirms it.
        self._apply_local_smart_plug_switch_patch(device_id, plug_sn, on)

    async def async_insert_electricity_strategy(
        self,
        device_id: str,
        body: dict[str, Any],
    ) -> None:
        """Add a new electricity strategy plan."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_INSERT_ELECTRICITY_STRATEGY,
            action_id=ACTION_ID_PORTABLE_ADD_CHARGE_PLAN,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[ACTION_ID_PORTABLE_ADD_CHARGE_PLAN],
            body_fields=body,
        )

    async def async_update_electricity_strategy(
        self,
        device_id: str,
        body: dict[str, Any],
    ) -> None:
        """Update an existing electricity strategy plan."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_UPDATE_ELECTRICITY_STRATEGY,
            action_id=ACTION_ID_PORTABLE_UPDATE_CHARGE_PLAN,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[
                ACTION_ID_PORTABLE_UPDATE_CHARGE_PLAN
            ],
            body_fields=body,
        )

    async def async_delete_electricity_strategy(
        self,
        device_id: str,
        body: dict[str, Any],
    ) -> None:
        """Delete an electricity strategy plan."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DELETE_ELECTRICITY_STRATEGY,
            action_id=ACTION_ID_PORTABLE_DELETE_CHARGE_PLAN,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[
                ACTION_ID_PORTABLE_DELETE_CHARGE_PLAN
            ],
            body_fields=body,
        )

    async def async_query_electricity_strategy(
        self,
        device_id: str,
    ) -> None:
        """Query all electricity strategy plans."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_ELECTRICITY_STRATEGY,
            action_id=ACTION_ID_PORTABLE_GET_CHARGE_PLAN,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[ACTION_ID_PORTABLE_GET_CHARGE_PLAN],
            body_fields={},
        )

    async def async_set_breaker_switch(
        self,
        device_id: str,
        breaker_id: str,
        on: bool,
    ) -> None:
        """Toggle a circuit breaker on or off.

        Mirrors the app's breaker control logic: ``messageType=ControlSubDevice``,
        ``cmd=111`` with body ``{devType: 7, idx: <breaker_id>, sw: 0|1}``.
        """
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_SUB_DEVICE,
            action_id=ACTION_ID_CONTROL_SOCKET_SWITCH,
            cmd=MQTT_CMD_CONTROL_SUB_DEVICE,
            body_fields={
                FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_BREAKER,
                FIELD_IDX: int(breaker_id),
                FIELD_SW: 1 if on else 0,
            },
        )
        # Optimistic local update
        self._apply_local_breaker_switch_patch(device_id, breaker_id, on)

    async def async_set_shelly_cloud_switch(
        self,
        device_id: str,
        *,
        shelly_device_id: str,
        on: bool,
    ) -> None:
        """Toggle a Shelly Cloud socket exactly like ``ShellySocketPanelVM``.

        Smali wires ``function="switch"`` and ``action="on"|"off"`` to
        ``wss-cloud/device/shelly/device/control``. This path is separate
        from Jackery ``ControlSubDevice`` because Shelly Cloud sockets are
        cloud-to-cloud accessories, not local Jackery BLE sockets.
        """
        await self.api.async_control_shelly_device(
            shelly_device_id,
            action=SHELLY_CONTROL_ACTION_ON if on else SHELLY_CONTROL_ACTION_OFF,
            function=SHELLY_CONTROL_FUNCTION_SWITCH,
            control_allowed=True,
        )
        self._apply_local_smart_plug_switch_patch(device_id, shelly_device_id, on)

    async def async_set_smart_plug_priority(
        self,
        device_id: str,
        *,
        plug_sn: str,
        enabled: bool,
    ) -> None:
        """Toggle smart-plug priority for load management.

        Mirrors the Jackery app's ``SUB_CONTROL_SOCKET_PRI_ENABLE``:
        ``messageType=ControlSubDevice``, ``cmd=111``, ``actionId=3025`` with
        body ``{devType: 6, deviceSn: <plug_sn>, socketPri: 0|1}``.
        """
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_SUB_DEVICE,
            action_id=ACTION_ID_CONTROL_SOCKET_PRIORITY,
            cmd=MQTT_CMD_CONTROL_SUB_DEVICE,
            body_fields={
                FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET,
                FIELD_DEVICE_SN: plug_sn,
                FIELD_SOCKET_PRIORITY: 1 if enabled else 0,
            },
        )
        self._apply_local_smart_plug_patch(
            device_id,
            plug_sn,
            {
                FIELD_SOCKET_PRIORITY: 1 if enabled else 0,
            },
        )

    def _apply_local_smart_plug_switch_patch(
        self,
        device_id: str,
        plug_sn: str,
        on: bool,
    ) -> None:
        """Mirror the requested switch state into ``smart_plugs`` immediately."""
        target = 1 if on else 0
        self._apply_local_smart_plug_patch(
            device_id,
            plug_sn,
            {
                FIELD_SYS_SWITCH: target,
                FIELD_SWITCH_STATE: target,
            },
        )

    def _apply_local_breaker_switch_patch(
        self,
        device_id: str,
        breaker_id: str,
        on: bool,
    ) -> None:
        """Mirror the requested breaker state into ``circuit_property`` immediately."""
        if not self.data or device_id not in self.data:
            return
        payload = dict(self.data[device_id])
        circuits = payload.get(PAYLOAD_CIRCUIT_PROPERTY)
        if not isinstance(circuits, list):
            return
        target = 1 if on else 0
        updated_circuits: list[Any] = []
        touched = False
        for breaker in circuits:
            if isinstance(breaker, dict) and circuit_id(breaker) == breaker_id:
                next_breaker = dict(breaker)
                next_breaker[FIELD_SW] = target
                updated_circuits.append(next_breaker)
                touched = True
            else:
                updated_circuits.append(breaker)
        if touched:
            payload[PAYLOAD_CIRCUIT_PROPERTY] = updated_circuits
            new_data = dict(self.data)
            new_data[device_id] = payload
            self._push_partial_update(new_data)

    def _apply_local_smart_plug_patch(
        self,
        device_id: str,
        plug_sn: str,
        updates: dict[str, Any],
    ) -> None:
        """Mirror requested smart-plug fields into ``smart_plugs`` immediately."""
        if not self.data or device_id not in self.data:
            return
        payload = dict(self.data[device_id])
        plugs = smart_plug_payloads(payload)
        if not plugs:
            return
        matches = [
            index
            for index, plug in enumerate(plugs)
            if str(plug_sn) in smart_plug_identity_aliases(plug)
        ]
        # A command target must identify exactly one plug, never every plug
        # sharing an ambiguous alias or unrelated bindId/deviceCode metadata.
        if len(matches) != 1:
            return
        payload[PAYLOAD_SMART_PLUGS] = _smart_plug_telemetry_patch(
            payload, plugs[matches[0]], updates
        )
        new_data = dict(self.data)
        new_data[device_id] = payload
        self._push_partial_update(new_data)

    async def async_query_subdevice_combo(
        self,
        device_id: str,
        *,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
    ) -> None:
        """Query combo subdevice (devType=2, ``READ_SUB_DEVICE_COMBO``)."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_QUERY_SUBDEVICE_GROUP_PROPERTY,
            action_id=ACTION_ID_SUBDEVICE_3037,
            cmd=MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY,
            body_fields={FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_COMBO},
            ensure_mqtt=ensure_mqtt,
            allow_ble=allow_ble,
        )

    async def async_reboot_device(self, device_id: str) -> None:
        """Reboot device."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_REBOOT_DEVICE,
            cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE,
            body_fields={FIELD_REBOOT: 1},
        )
        self._apply_local_property_patch(device_id, {FIELD_REBOOT: 1})

    async def async_set_ct_phase(self, device_id: str, ct_sn: str, phase: int) -> None:
        """Assign a CT (current transformer) sub-device to a phase (1..4).

        Verified body shape from Frida capture (2026-05-14, app v2.1.1):
        ``{"devType":3,"deviceSn":"<ct-sn>","schePhase":<1..4>,"cmd":111}``.
        ``ct_sn`` is the CT's own MAC/serial (sub-device), not the SolarVault.
        """
        if not ct_sn:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="mqtt_missing_subdevice_sn",
                translation_placeholders={"device_id": str(device_id)},
            )
        phase_int = safe_int(phase)
        if phase_int not in {1, 2, 3, 4}:
            msg = f"CT phase must be 1..4 (got {phase_int})"
            raise HomeAssistantError(msg)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_CONTROL_SUB_DEVICE,
            action_id=ACTION_ID_CT_PHASE,
            cmd=MQTT_CMD_CONTROL_SUB_DEVICE,
            body_fields={
                FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_CT,
                FIELD_DEVICE_SN: ct_sn,
                FIELD_SCHE_PHASE: phase_int,
            },
        )

    # --- Portable / Explorer powerstation commands ---------------------------
    # Portable devices use ``action_id=<portable_msg_id>`` (1-53) and
    # ``cmd=<ble_msg_type>`` with the same
    # ``messageType=DevicePropertyChange`` envelope as home commands but routed
    # through the ``PortableControlFormat`` on the broker.

    async def async_send_portable_command(
        self,
        device_id: str,
        *,
        action_id: int,
        cmd: int,
        body_fields: dict[str, Any],
        message_type: str = MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
    ) -> None:
        """Send an arbitrary portable command via its direct App wire identifiers."""
        await self._async_publish_command_ble_first(
            device_id,
            message_type=message_type,
            action_id=action_id,
            cmd=cmd,
            body_fields=body_fields,
        )

    async def async_send_portable_time_zone(
        self,
        device_id: str,
        *,
        timezone_name: str | None = None,
    ) -> None:
        """Sync the Home Assistant time zone via portable SEND_TIME_ZONE."""
        name, body, timestamp = self._time_zone_command_body(timezone_name)
        await self._async_publish_command_ble_first(
            device_id,
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_PORTABLE_SEND_TIME_ZONE,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[ACTION_ID_PORTABLE_SEND_TIME_ZONE],
            body_fields=body,
            ble_extra_body_fields={FIELD_TS: timestamp},
        )
        self._apply_local_system_patch(device_id, {FIELD_TIMEZONE: name})

    async def async_portable_toggle_output(
        self,
        device_id: str,
        *,
        action_id: int,
        field: str,
        enabled: bool,
    ) -> None:
        """Toggle a portable output (DC/DC-USB/DC-CAR/AC/AC240/light/screen).

        Sends ``{field: 1}`` to enable or ``{field: 0}`` to disable via
        ``DevicePropertyChange`` with ``cmd=<ble_msg_type>``.
        """
        await self.async_send_portable_command(
            device_id,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[action_id],
            body_fields={field: 1 if enabled else 0},
        )
        self._apply_local_property_patch(device_id, {field: 1 if enabled else 0})

    async def async_portable_set_number(
        self,
        device_id: str,
        *,
        action_id: int,
        field: str,
        value: int,
    ) -> None:
        """Set a numeric value on a portable device (charge power, countdown, etc.)."""
        await self.async_send_portable_command(
            device_id,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[action_id],
            body_fields={field: value},
        )
        self._apply_local_property_patch(device_id, {field: value})

    async def async_portable_set_custom_use_battery(
        self,
        device_id: str,
        *,
        discharge_limit: int | None = None,
        charge_limit: int | None = None,
    ) -> None:
        """Set the custom-use battery bounds on a portable device (msgId=33).

        The app's SetBatteryBoundry frame carries the lower (``dl``) and upper
        (``cl``) bounds plus a derived ``bc = cl - CUSTOM_USE_BATTERY_BC_OFFSET``
        back-off together, so a missing side is filled from the last-known
        coordinator state and all three fields ship in a single command.
        """
        if discharge_limit is None and charge_limit is None:
            msg = "Cannot set custom-use battery without a bound"
            raise UpdateFailed(msg)
        current = ((self.data or {}).get(device_id, {}) or {}).get(
            PAYLOAD_PROPERTIES,
            {},
        ) or {}

        def _bound(value: object, default: int) -> int:
            parsed = safe_int(value)
            if parsed is None or parsed < 0 or parsed > _SOC_PERCENT_MAX:
                return default
            return parsed

        lower = (
            _bound(discharge_limit, 0)
            if discharge_limit is not None
            else _bound(current.get("dl"), 0)
        )
        upper = (
            _bound(charge_limit, 100)
            if charge_limit is not None
            else _bound(current.get("cl"), 100)
        )
        body = {
            "dl": lower,
            "cl": upper,
            "bc": upper - CUSTOM_USE_BATTERY_BC_OFFSET,
        }
        await self.async_send_portable_command(
            device_id,
            action_id=ACTION_ID_PORTABLE_CUSTOM_USE_BATTERY,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[
                ACTION_ID_PORTABLE_CUSTOM_USE_BATTERY
            ],
            body_fields=body,
        )
        self._apply_local_property_patch(device_id, body)

    async def async_portable_set_select(
        self,
        device_id: str,
        *,
        action_id: int,
        field: str,
        value: int,
        local_patch: dict[str, Any] | None = None,
    ) -> None:
        """Set a select value on a portable device (charge mode, power mode, etc.)."""
        await self.async_send_portable_command(
            device_id,
            action_id=action_id,
            cmd=PORTABLE_BLE_MSG_TYPE_BY_ACTION_ID[action_id],
            body_fields={field: value},
        )
        self._apply_local_property_patch(
            device_id, local_patch if local_patch is not None else {field: value}
        )

    def _should_query_subdevice_action(
        self,
        device_id: str,
        action_id: int,
        force: bool,
        accessory_present: bool,
    ) -> bool:
        """Return whether one subdevice family needs a transport query."""
        return (
            force
            or self._cloud_mqtt_action_needs_retry(
                device_id,
                action_id,
                require_response=False,
            )
            or accessory_present
        )

    def _subdevice_query_operations(
        self,
        device_id: str,
        payload: dict[str, Any],
        force: bool,
    ) -> list[tuple[str, Callable[..., Awaitable[None]]]]:
        """Return ordered subdevice queries required for one parent device."""
        candidates: tuple[
            tuple[bool, str, Callable[..., Awaitable[None]]],
            ...,
        ] = (
            (
                self._should_query_subdevice_action(
                    device_id,
                    ACTION_ID_SUBDEVICE_3014,
                    force,
                    self._battery_packs_need_query(payload),
                ),
                "battery-pack",
                self.async_query_battery_packs,
            ),
            (
                self._should_query_subdevice_action(
                    device_id,
                    ACTION_ID_SUBDEVICE_3037,
                    force,
                    has_breaker_accessory(payload) or has_sub_device_accessory(payload),
                ),
                "subdevice-combo",
                self.async_query_subdevice_combo,
            ),
            (
                self._should_query_subdevice_action(
                    device_id,
                    ACTION_ID_SUBDEVICE_3031,
                    force,
                    self.has_smart_meter_accessory(payload)
                    or isinstance(payload.get(PAYLOAD_CT_METER), dict),
                ),
                "smart-meter",
                self.async_query_smart_meter,
            ),
            (
                self._should_query_subdevice_action(
                    device_id,
                    ACTION_ID_SUBDEVICE_3033,
                    force,
                    self._has_meter_head_accessory(payload),
                ),
                "meter-head",
                self.async_query_meter_heads,
            ),
            (
                self._should_query_subdevice_action(
                    device_id,
                    ACTION_ID_SUBDEVICE_3032,
                    force,
                    self._has_smart_plug_accessory(payload),
                ),
                "smart-plug",
                self.async_query_smart_plugs,
            ),
        )
        return [(label, query) for enabled, label, query in candidates if enabled]

    @staticmethod
    async def _async_run_subdevice_query(
        device_id: str,
        label: str,
        query: Callable[..., Awaitable[None]],
        transport_kwargs: dict[str, bool],
    ) -> None:
        """Run one optional query without masking auth failure."""
        try:
            await query(device_id, **transport_kwargs)
        except ConfigEntryAuthFailed:
            raise
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery %s query failed for %s: %s",
                label,
                device_id,
                err,
            )

    async def _async_query_subdevices_for_missing(
        self,
        *,
        force: bool = False,
        ensure_mqtt: bool = True,
        allow_ble: bool = True,
        snapshot: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Query MQTT sub-device status for accessories that need backfill."""
        data = snapshot if snapshot is not None else self.data
        if not data:
            return
        transport_kwargs = {"ensure_mqtt": ensure_mqtt}
        if not allow_ble:
            transport_kwargs["allow_ble"] = False
        now = time.monotonic()
        for device_id, payload in data.items():
            operations = self._subdevice_query_operations(
                device_id,
                payload,
                force,
            )
            if not operations:
                continue
            if (
                not force
                and now - self._last_subdevice_query.get(device_id, 0)
                < self._subdevice_query_interval_sec
            ):
                continue
            self._last_subdevice_query[device_id] = now
            for label, query in operations:
                await self._async_run_subdevice_query(
                    device_id,
                    label,
                    query,
                    transport_kwargs,
                )

    def _schedule_statistics_import(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Queue the historical gap fill without blocking setup or polling."""
        if self._shutdown_started or not self._statistics_import_ready:
            return
        now_monotonic = time.monotonic()
        # Current Recorder buckets follow their own cadence. A pending startup
        # history queue must never slow or pause live/current statistics.
        import_throttle_sec = _STATISTICS_IMPORT_THROTTLE_SEC
        if now_monotonic - self._last_stat_import_monotonic < import_throttle_sec:
            return
        self._last_stat_import_monotonic = now_monotonic

        periodic_snapshot: dict[str, dict[str, Any]] = {}
        for device_id, payload in snapshot.items():
            periodic_payload = dict(payload)

            # Slow HTTP sections are not part of the fast-cycle snapshot.
            slow_dev = getattr(self, "_slow_cache", {}).get(f"dev:{device_id}", {})
            for cache_key, (_ts, value) in slow_dev.items():
                if isinstance(cache_key, str) and isinstance(value, dict) and value:
                    periodic_payload[cache_key] = value

            periodic_snapshot[device_id] = periodic_payload
        if not periodic_snapshot:
            _LOGGER.debug("No devices in snapshot for statistics import")
            return

        self._schedule_statistics_backfill(periodic_snapshot)

    @callback
    def _schedule_statistics_backfill(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Run bounded historical HTTP queues independently from current imports."""
        if self._shutdown_started:
            return
        if (
            self._statistics_backfill_task is not None
            and not self._statistics_backfill_task.done()
        ):
            return
        self._statistics_backfill_task = self._create_entry_background_task(
            self._async_statistics_backfill_job(snapshot),
            name=f"{DOMAIN}_statistics_backfill",
        )

    async def _async_statistics_backfill_job(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Advance startup history or one later bounded retry cycle."""
        try:
            if self._statistics_startup_sync_pending:
                await self._async_complete_statistics_startup_sync(snapshot)
            else:
                await self._async_advance_statistics_backfill(snapshot)
        except asyncio.CancelledError:
            try:
                await asyncio.shield(self._async_save_statistics_backfill_state())
            except Exception:
                _LOGGER.exception("Could not save interrupted statistics backfill")
            raise
        except ConfigEntryAuthFailed as err:
            self.defer_background_auth_failure(err)
        except RECORDER_BACKGROUND_TASK_ERRORS:
            _LOGGER.exception("Jackery historical statistics backfill failed")
        finally:
            if asyncio.current_task() is self._statistics_backfill_task:
                self._statistics_backfill_task = None

    async def _async_complete_statistics_startup_sync(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Run the complete startup pass; later scheduling fills any actual failures."""
        if self._shutdown_started or not self._statistics_startup_sync_is_pending():
            return
        slow_refresh = self._slow_metrics_bg_task
        if slow_refresh is not None and not slow_refresh.done():
            await asyncio.shield(slow_refresh)
        await self._async_advance_statistics_backfill(snapshot)

    def _statistics_startup_sync_is_pending(self) -> bool:
        """Return whether startup history still has immediately queued work."""
        return self._statistics_startup_sync_pending

    async def _async_advance_statistics_backfill(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Advance day curves and closed kWh periods independently."""
        if not snapshot:
            return
        retry_until = safe_float(getattr(self, "_statistics_rate_limit_until", None))
        if retry_until is not None and retry_until > time.time():
            self._statistics_import_diagnostics.update({
                "last_http_backfill_rate_limited": True,
                "next_http_backfill_allowed_in_seconds": retry_until - time.time(),
            })
            return
        startup = self._statistics_startup_sync_pending
        remaining = (
            _STATISTICS_HTTP_STARTUP_CYCLE_REQUEST_BUDGET
            if startup
            else _STATISTICS_HTTP_CYCLE_REQUEST_BUDGET
        )
        self._statistics_backfill_deadline: float | None = time.monotonic() + (
            _STATISTICS_HTTP_STARTUP_CYCLE_TIME_BUDGET_SEC
            if startup
            else _STATISTICS_HTTP_CYCLE_TIME_BUDGET_SEC
        )
        try:
            actionable = 0
            all_devices_checked = True
            for device_id, payload in sorted(snapshot.items()):
                if remaining <= 0 or self._statistics_backfill_should_stop():
                    all_devices_checked = False
                    break
                day_budget = max(1, remaining // 2)
                day = await self._async_http_backfill_recent_day_statistics(
                    {device_id: payload},
                    force=True,
                    include_current_year=True,
                    request_budget=day_budget,
                )
                remaining -= int(day.get("requests", 0))
                actionable += int(day.get("actionable_sources", 0))
                if day.get("rate_limited") or day.get("stopped"):
                    return
                if remaining <= 0 or self._statistics_backfill_should_stop():
                    all_devices_checked = False
                    break
                period = await self._async_http_backfill_period_statistics(
                    {device_id: payload},
                    request_budget=remaining,
                )
                remaining -= int(period.get("requests", 0))
                actionable += int(period.get("actionable_sources", 0))
                if period.get("rate_limited") or period.get("stopped"):
                    return
                if (
                    not startup
                    and remaining > 0
                    and not self._statistics_backfill_should_stop()
                ):
                    verification = (
                        await self._async_http_backfill_recent_day_statistics(
                            {device_id: payload},
                            force=True,
                            include_current_year=True,
                            request_budget=remaining,
                            verification_only=True,
                        )
                    )
                    remaining -= int(verification.get("requests", 0))
                    if verification.get("rate_limited") or verification.get("stopped"):
                        return
            if actionable == 0 and all_devices_checked:
                self._statistics_startup_sync_pending = False
        finally:
            self._statistics_backfill_deadline = None

    # ------------------------------------------------------------------
    # Statistics import & data-quality reporting
    # ------------------------------------------------------------------

    def _local_statistic_start(self, bucket_date: date | datetime) -> datetime:
        """Return a UTC timestamp for a local app-statistic bucket start."""
        timezone = self._local_timezone()
        if isinstance(bucket_date, datetime):
            if bucket_date.tzinfo is None:
                local_start = bucket_date.replace(tzinfo=timezone)
            else:
                local_start = bucket_date.astimezone(timezone)
        else:
            local_start = datetime.combine(
                bucket_date,
                datetime.min.time(),
                tzinfo=timezone,
            )
        return local_start

    async def async_load_statistics_backfill_state(self) -> None:
        """Load persistent recorder-statistics repair state."""
        if self._statistics_backfill_state_loaded:
            return
        loaded = await self._statistics_backfill_store.async_load()
        if isinstance(loaded, dict):
            devices = loaded.get(_STATISTICS_BACKFILL_STORE_DEVICES)
            if isinstance(devices, dict):
                self._statistics_backfill_state = {
                    _STATISTICS_BACKFILL_STORE_DEVICES: devices,
                }
        self._statistics_backfill_state_loaded = True

    async def _async_save_statistics_backfill_state(self) -> None:
        """Persist recorder-statistics repair state."""
        lock = getattr(self, "_statistics_backfill_store_lock", None)
        if lock is None:
            await self._statistics_backfill_store.async_save(
                copy.deepcopy(self._statistics_backfill_state),
            )
            return
        async with lock:
            await self._statistics_backfill_store.async_save(
                copy.deepcopy(self._statistics_backfill_state),
            )

    async def _async_ensure_statistics_backfill_state_loaded(self) -> None:
        """Load persistent repair state on demand."""
        if not self._statistics_backfill_state_loaded:
            await self.async_load_statistics_backfill_state()

    @property
    def statistics_backfill_diagnostics(self) -> dict[str, Any]:
        """Redaction-safe statistics repair diagnostics."""
        devices = self._statistics_backfill_state.get(
            _STATISTICS_BACKFILL_STORE_DEVICES,
        )
        if not isinstance(devices, dict):
            devices = {}
        redacted_devices: dict[str, Any] = {}
        dev_mode = jackery_dev_mode_enabled(getattr(self, "entry", None))
        for index, device_id in enumerate(
            sorted(devices, key=str),
            start=1,
        ):
            state = devices.get(device_id)
            label = str(device_id) if dev_mode else f"device_{index}"
            redacted_devices[label] = dict(state) if isinstance(state, dict) else {}
        return {
            "loaded": self._statistics_backfill_state_loaded,
            "tracked_devices": len(redacted_devices),
            "devices": redacted_devices,
        }

    def _statistics_backfill_device_state(self, device_id: str) -> dict[str, Any]:
        """Return the mutable persistent repair state for one device."""
        devices = self._statistics_backfill_state.setdefault(
            _STATISTICS_BACKFILL_STORE_DEVICES,
            {},
        )
        if not isinstance(devices, dict):
            devices = {}
            self._statistics_backfill_state[_STATISTICS_BACKFILL_STORE_DEVICES] = (
                devices
            )
        state = devices.setdefault(str(device_id), {})
        if not isinstance(state, dict):
            state = {}
            devices[str(device_id)] = state
        return state

    @staticmethod
    def _iter_calendar_months(start_date: date, end_date: date) -> list[date]:
        """Return first-of-month dates intersecting an inclusive date range.

        Static method (parallel to ``_iter_calendar_weeks`` below). The
        missing ``@staticmethod`` decorator caused
        ``self._iter_calendar_months(from_date, to_date)`` to pass three
        positional arguments to a two-arg function, breaking every
        ``async_import_statistics`` entity-stat repair attempt — the
        Recorder-side ``sensor.solarvault_3_pro_max_*`` entity statistic
        IDs that feed the Energy Dashboard's flow accounting. Observed
        2026-05-16 production log:

            Jackery recorder-statistics import failed:
            JackerySolarVaultCoordinator._iter_calendar_months() takes
            2 positional arguments but 3 were given
        """
        return iter_calendar_months(start_date, end_date)

    @staticmethod
    def _iter_calendar_weeks(start_date: date, end_date: date) -> list[date]:
        """Return Monday week starts intersecting an inclusive date range."""
        return iter_calendar_weeks(start_date, end_date)

    @staticmethod
    def _iter_calendar_years(start_date: date, end_date: date) -> list[int]:
        """Return calendar years intersecting an inclusive date range."""
        return iter_calendar_years(start_date, end_date)

    @staticmethod
    def _app_chart_period_meta(date_type: str) -> tuple[str, str] | None:
        """Return the chart bucket id and label for an App period."""
        return app_chart_period_meta(date_type)

    @staticmethod
    def _historical_app_period_kwargs(
        date_type: str,
        period_start: date,
    ) -> dict[str, Any] | None:
        """Build one explicit App period request."""
        if date_type == DATE_TYPE_WEEK:
            return app_period_request_kwargs(DATE_TYPE_WEEK, today=period_start)
        if date_type == DATE_TYPE_MONTH:
            return app_month_request_kwargs(period_start.year, period_start.month)
        if date_type == DATE_TYPE_YEAR:
            return app_year_request_kwargs(period_start.year)
        return None

    async def _async_fetch_historical_app_chart_source(
        self,
        **options: Unpack[_HistoricalAppChartFetchOptions],
    ) -> dict[str, Any]:
        """Fetch one explicit historical app chart source payload."""
        kwargs = self._historical_app_period_kwargs(
            options["date_type"],
            options["period_start"],
        )
        if kwargs is None:
            return {}
        request_factory = self._historical_app_chart_request(options, kwargs)
        if request_factory is None:
            return {}
        semaphore = getattr(self, "_slow_http_request_semaphore", None)
        if semaphore is not None:
            async with semaphore:
                return await request_factory()
        return await request_factory()

    def _day_chart_source_candidates(
        self,
        section_prefix: str,
        stat_key: str,
        metric_key: str,
    ) -> list[tuple[str, str]]:
        """Return candidate payload sections for one day power-curve metric."""
        candidates: list[tuple[str, str]] = []
        trend_source = _DAY_TREND_SOURCE_BY_METRIC_KEY.get(metric_key)
        if trend_source is not None:
            candidates.append(trend_source)
        for candidate_prefix, candidate_stat_key in self._metric_source_candidates(
            section_prefix,
            stat_key,
            metric_key,
        ):
            candidates.append((
                f"{candidate_prefix}_{DATE_TYPE_DAY}",
                candidate_stat_key,
            ))

        deduped: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            deduped.append(candidate)
        return deduped

    def _reconcile_day_chart_points_to_local_total(
        self,
        options: _DayChartPointsOptions,
        source: dict[str, Any],
        source_stat_key: str,
        points: list[Any],
    ) -> list[Any]:
        """Reconcile a positive cloud curve to its authoritative local total."""
        metric_key = options["metric_key"]
        local_total = self._local_day_chart_total_for_metric(
            options["device_id"],
            metric_key,
        )
        cloud_total = effective_period_total_value(
            source,
            options["section_prefix"],
            source_stat_key,
        )
        point_total = round(sum(point.value for point in points), 5)
        source_total = max(
            0.0,
            point_total,
            cloud_total if cloud_total is not None else 0.0,
        )
        if not local_period_total_supersedes_cloud(
            source_total,
            local_total,
            tolerance=_STATISTICS_IMPORT_STATE_TOLERANCE,
        ):
            return points
        if point_total <= 0 or local_total is None:
            return []
        scale = local_total / point_total
        scaled_values = [round(max(point.value * scale, 0.0), 5) for point in points]
        correction = round(local_total - sum(scaled_values), 5)
        target_index = next(
            (
                index
                for index in range(len(scaled_values) - 1, -1, -1)
                if scaled_values[index] > 0
            ),
            len(scaled_values) - 1,
        )
        scaled_values[target_index] = round(
            max(0.0, scaled_values[target_index] + correction),
            5,
        )
        reconciled = [
            point._replace(value=value)
            for point, value in zip(points, scaled_values, strict=True)
        ]
        _LOGGER.debug(
            "Reconciled Jackery %s day chart to local_daily_energy "
            "%s=%.5f from cloud/chart %.5f",
            metric_key,
            _LOCAL_DAILY_METRIC_BY_CHART_METRIC_KEY.get(metric_key),
            local_total,
            source_total,
        )
        return reconciled

    def _day_chart_points_for_metric(
        self,
        **options: Unpack[_DayChartPointsOptions],
    ) -> list[Any]:
        """Return converted day power-curve points for one metric."""
        for section, source_stat_key in self._day_chart_source_candidates(
            options["section_prefix"],
            options["stat_key"],
            options["metric_key"],
        ):
            source = options["payload"].get(section)
            if not isinstance(source, dict):
                continue
            points = day_power_energy_points(
                source,
                section,
                source_stat_key,
                bucket_minutes=options["bucket_minutes"],
                today=options["now"].date(),
                now=options["now"],
                keep_curve_over_smaller_scalar=True,
                require_complete_day=options.get("require_complete_day", False),
            )
            if not points:
                continue
            if options.get("use_local_day_guard", True):
                points = self._reconcile_day_chart_points_to_local_total(
                    options,
                    source,
                    source_stat_key,
                    points,
                )
            return points
        return []

    def _local_day_chart_total_for_metric(
        self,
        device_id: str,
        metric_key: str,
    ) -> float | None:
        """Return the documented local-day total for an app-chart metric."""
        local_metric_key = _LOCAL_DAILY_METRIC_BY_CHART_METRIC_KEY.get(metric_key)
        if local_metric_key is None:
            return None
        return self.local_daily_energy_kwh(device_id, local_metric_key)

    def _historical_app_chart_request(
        self,
        options: _HistoricalAppChartFetchOptions,
        kwargs: dict[str, Any],
    ) -> Callable[[], Awaitable[dict[str, Any]]] | None:
        """Return the documented request for one App chart section."""
        device_id = options["device_id"]
        system_id = options["system_id"]
        section = options["section_prefix"]
        request: Callable[[], Awaitable[dict[str, Any]]] | None = None
        if section == APP_SECTION_PV_STAT and system_id:
            request = partial(
                self.api.async_get_device_pv_stat,
                device_id,
                system_id,
                **kwargs,
            )
        elif section == APP_SECTION_BATTERY_STAT:
            request = partial(
                self.api.async_get_device_battery_stat,
                device_id,
                **kwargs,
            )
        elif section == APP_SECTION_HOME_STAT:
            request = partial(
                self.api.async_get_device_home_stat,
                device_id,
                **kwargs,
            )
        elif section == APP_SECTION_HOME_TRENDS and system_id:
            request = partial(self.api.async_get_home_trends, system_id, **kwargs)
        elif section == APP_SECTION_CT_STAT:
            request = partial(
                self._async_get_device_ct_stat_with_l2_fallback,
                options.get("ct_device_id") or device_id,
                DevicePeriodQuery.from_kwargs(kwargs),
            )
        elif section == APP_SECTION_EPS_STAT:
            request = partial(
                self.api.async_get_device_eps_stat,
                device_id,
                **kwargs,
            )
        return request

    @staticmethod
    def _ct_stat_source_has_observable_data(source: dict[str, Any]) -> bool:
        """Return whether a CT chart payload contains an actual observation."""
        for series_key in ("series", "x", "y", "y1", "y2"):
            series = source.get(series_key)
            if isinstance(series, list | tuple) and len(series) > 0:
                return True
        for total_key in (
            APP_STAT_TOTAL_CT_INPUT_ENERGY,
            APP_STAT_TOTAL_CT_OUTPUT_ENERGY,
        ):
            total = safe_float(source.get(total_key))
            if total is not None and total > 0:
                return True
        return False

    async def _async_get_device_ct_stat_with_l2_fallback(
        self,
        device_id: str,
        query: DevicePeriodQuery,
    ) -> dict[str, Any]:
        """Fetch the App's L1 CT chart, then L2 when L1 is only a placeholder."""
        l1_source = await self.api.async_get_device_ct_stat(
            device_id,
            query=replace(query, stat_type=CT_STAT_TYPE_L1),
        )
        if self._ct_stat_source_has_observable_data(l1_source):
            return l1_source
        l2_source = await self.api.async_get_device_ct_stat(
            device_id,
            query=replace(query, stat_type=CT_STAT_TYPE_L2),
        )
        if self._ct_stat_source_has_observable_data(l2_source):
            return l2_source
        return {}

    # ------------------------------------------------------------------
    # Coordinator update cycle (merge of HTTP + MQTT + caches)
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        """Track the authoritative HTTP cycle so unload can cancel and drain it."""
        if self._shutdown_started:
            return dict(self.data or {})
        cycle_started = time.monotonic()
        previous_started = self._last_http_cycle_started_monotonic
        self._last_http_cycle_started_monotonic = cycle_started
        if previous_started != float("-inf"):
            start_gap = max(0.0, cycle_started - previous_started)
            self._polling_diagnostics["last_cycle_start_gap_sec"] = round(
                start_gap,
                3,
            )
            self._polling_diagnostics["max_cycle_start_gap_sec"] = round(
                max(
                    float(
                        self._polling_diagnostics.get(
                            "max_cycle_start_gap_sec",
                            0.0,
                        )
                    ),
                    start_gap,
                ),
                3,
            )
        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_http_update_tasks.add(current_task)
        try:
            # Remove phantom battery-pack registry entries on every update cycle
            # so that stale/duplicate devices are cleaned up promptly.
            # Import the package itself: ``from .__init__`` would load
            # __init__.py a second time as a separate module (and mypy
            # rejects it as "source file found twice").
            from . import _async_remove_phantom_battery_pack_devices  # ruff: ignore[import-outside-top-level]

            _async_remove_phantom_battery_pack_devices(self.hass, self.entry)
            return await self._async_update_data_with_timeout()
        finally:
            elapsed = max(0.0, time.monotonic() - cycle_started)
            self._polling_diagnostics["last_total_cycle_elapsed_sec"] = round(
                elapsed, 3
            )
            self._polling_diagnostics["next_poll_delay_sec"] = round(
                self._configured_update_interval.total_seconds(), 3
            )
            if current_task is not None:
                self._active_http_update_tasks.discard(current_task)

    async def _async_update_data_with_timeout(self) -> dict[str, dict[str, Any]]:
        """Poll with a hard timeout while preserving last-known live data."""
        cycle_started = time.monotonic()
        timeout_sec = self._poll_cycle_timeout_seconds()
        # Coordinator updates replace device dictionaries instead of mutating
        # them in place. A shallow outer snapshot is therefore sufficient to
        # detect pushes received while HTTP awaits I/O and avoids a potentially
        # multi-second deepcopy on Home Assistant's event loop.
        cycle_baseline = dict(self.data or {})
        try:
            async with asyncio.timeout(timeout_sec):
                result = await self._async_update_data_guarded()
        except ConfigEntryAuthFailed as err:
            self.entry.async_start_reauth(self.hass)
            if self.data:
                _LOGGER.debug(
                    "Jackery HTTP auth failed; keeping last coordinator data "
                    "available while reauth is open: %s",
                    err,
                )
                return dict(self.data)
            raise
        except TimeoutError as err:
            self._note_polling_timeout(cycle_started)
            msg = (
                "Jackery coordinator update timed out after "
                f"{timeout_sec:.2f}s; rescheduling next cycle"
            )
            if self.data:
                return dict(self.data)
            raise UpdateFailed(msg) from err
        else:
            self._recover_polling_timeout()
            merged = self._merge_concurrent_coordinator_updates(
                cycle_baseline,
                result,
            )
            if self._device_registry_observer is not None:
                self._device_registry_observer(merged)
            return merged

    def _ttl_cached_value(
        self,
        cache: dict[str, tuple[float, Any]],
        cache_key: str,
        ttl_sec: int,
        default: _CachePayload,
        options: _TtlFetchOptions,
    ) -> tuple[bool, _CachePayload, tuple[float, Any] | None, float]:
        """Return one usable cache value and its cold/fresh timestamp."""
        now = time.monotonic()
        entry = cache.get(cache_key)
        backoff_key = options.get("backoff_key")
        stale_ok = options.get("stale_ok", False)
        if backoff_key and self._endpoint_backoff_active(backoff_key, now):
            return True, entry[1] if entry is not None else default, entry, now
        if entry is not None:
            last_ts, last_value = entry
            if last_ts > 0.0 and now - last_ts < ttl_sec:
                self._polling_diagnostics["cache_hits"] = (
                    int(self._polling_diagnostics.get("cache_hits", 0)) + 1
                )
                return True, last_value, entry, now
            if stale_ok:
                self._polling_diagnostics["cache_stale_returns"] = (
                    int(self._polling_diagnostics.get("cache_stale_returns", 0)) + 1
                )
                return True, last_value, entry, now
        elif stale_ok:
            seeded = copy.deepcopy(default)
            cache[cache_key] = (0.0, seeded)
            return True, seeded, None, now
        return False, default, entry, now

    async def _async_fetch_ttl_value(
        self,
        fetcher: Callable[[], Awaitable[_CachePayload]],
        *,
        stale_ok: bool,
    ) -> _CachePayload:
        """Run one cache miss under the shared slow-HTTP bound."""
        semaphore = getattr(self, "_slow_http_request_semaphore", None)
        if not stale_ok and semaphore is not None:
            async with semaphore:
                return await fetcher()
        return await fetcher()

    def _note_ttl_jackery_error(
        self,
        cache_key: str,
        backoff_key: str | None,
        err: JackeryError,
    ) -> None:
        """Record endpoint backoff and log one slow-fetch failure."""
        if backoff_key and self._endpoint_backoff_note_failure(backoff_key, err):
            return
        if backoff_key is not None and self._is_backoffable_timeout(
            backoff_key,
            err,
        ):
            self._endpoint_backoff_note_timeout(backoff_key)
            suppressed = True
        else:
            suppressed = False
        _LOGGER.log(
            _slow_fetch_failure_log_level(err, suppressed=suppressed),
            "%s fetch failed, using cached/default value: %s",
            cache_key,
            exception_debug_message(err),
        )

    async def _async_get_with_ttl_for(
        self,
        cache: dict[str, tuple[float, Any]],
        cache_key: str,
        ttl_sec: int,
        fetcher: Callable[[], Awaitable[_CachePayload]],
        default: _CachePayload,
        **options: Unpack[_TtlFetchOptions],
    ) -> _CachePayload:
        """Read or refresh one generic TTL cache slot."""
        hit, value, entry, now = self._ttl_cached_value(
            cache,
            cache_key,
            ttl_sec,
            default,
            options,
        )
        if hit:
            return value
        backoff_key = options.get("backoff_key")
        try:
            value = await self._async_fetch_ttl_value(
                fetcher,
                stale_ok=options.get("stale_ok", False),
            )
        except JackeryAuthError as err:
            if backoff_key:
                self._endpoint_backoff_note_failure(backoff_key, err)
            _LOGGER.debug(
                "%s fetch was auth-rejected; using cached/default value "
                "while the primary HTTP property poll remains authoritative: %s",
                cache_key,
                exception_debug_message(err),
            )
            value = entry[1] if entry is not None else default
        except JackeryError as err:
            self._note_ttl_jackery_error(cache_key, backoff_key, err)
            value = entry[1] if entry is not None else default
        else:
            cache[cache_key] = (now, value)
            if backoff_key:
                self._endpoint_backoff_note_success(backoff_key)
        return value

    async def _async_get_with_ttl(
        self,
        system_id: str,
        cache_key: str,
        ttl_sec: int,
        fetcher: Callable[[str], Awaitable[_CachePayload]],
        default: _CachePayload,
        **options: Unpack[_TtlFetchOptions],
    ) -> _CachePayload:
        """Read or refresh one system-scoped TTL cache slot."""
        backoff_key = options.get("backoff_key")
        if backoff_key is None and (
            cache_key == PAYLOAD_PV_TRENDS or APP_SECTION_PV_TRENDS in cache_key
        ):
            backoff_key = f"sys:{system_id}:pv_trends:{cache_key}"
        return await self._async_get_with_ttl_for(
            self._slow_cache.setdefault(system_id, {}),
            cache_key,
            ttl_sec,
            lambda: fetcher(system_id),
            default,
            backoff_key=backoff_key,
            stale_ok=options.get("stale_ok", False),
        )

    async def _async_fetch_shelly_cloud_devices(
        self,
        *,
        stale_ok: bool = False,
    ) -> list[dict[str, Any]]:
        """Return app-linked Shelly Cloud devices from the documented API."""
        cache = self._slow_cache.setdefault("shelly_cloud", {})
        if stale_ok and "devices" not in cache:
            cache["devices"] = (0.0, [])
            return []
        devices = await self._async_get_with_ttl_for(
            cache,
            "devices",
            self._price_config_interval_sec,
            self.api.async_get_shelly_devices,
            [],
            stale_ok=stale_ok,
        )
        if not isinstance(devices, list):
            return []
        return [item for item in devices if isinstance(item, dict)]

    async def _async_enrich_smart_plug_statistics(
        self,
        device_id: str,
        entry: dict[str, Any],
        *,
        stale_ok: bool = False,
    ) -> None:
        """Attach read-only app socket statistics to known smart plugs."""
        plugs = smart_plug_payloads(entry)
        if not plugs:
            return
        cache = self._slow_cache.setdefault(f"dev:{device_id}:smart_plug", {})
        for plug in plugs:
            # Discovery has already been matched by exact plug identity.
            # Never borrow the sole accessory's id for an unmatched plug.
            stat_id = subdevice_id(plug)
            if stat_id is None or smart_plug_payload(entry, stat_id) != plug:
                continue
            cache_key = f"smart_socket_statistic:{stat_id}"
            if stale_ok and cache_key not in cache:
                cache[cache_key] = (0.0, {})
                continue
            panel = await self._async_get_with_ttl_for(
                cache,
                cache_key,
                self._slow_metrics_interval_sec,
                cast(
                    "Callable[[], Awaitable[dict[str, Any]]]",
                    lambda sid=stat_id: self.api.async_get_device_socket_statistic(sid),
                ),
                {},
                stale_ok=stale_ok,
            )
            updates: dict[str, Any] = {}
            if isinstance(panel, dict):
                for key in (FIELD_TODAY_ENERGY, FIELD_TOTAL_ENERGY):
                    value = panel.get(key)
                    if value is not None and plug.get(key) != value:
                        updates[key] = value
            if updates:
                entry[PAYLOAD_SMART_PLUGS] = _smart_plug_telemetry_patch(
                    entry, plug, updates
                )

    async def _async_enrich_meter_head_statistics(
        self,
        device_id: str,
        entry: dict[str, Any],
        *,
        stale_ok: bool = False,
    ) -> None:
        """Attach read-only app meter statistics to known meter heads."""
        meter_heads = entry.get(PAYLOAD_METER_HEADS)
        if not isinstance(meter_heads, list) or not meter_heads:
            return
        cache = self._slow_cache.setdefault(f"dev:{device_id}:meter_head", {})
        changed = False
        updated_heads: list[Any] = []
        for meter_head in meter_heads:
            if not isinstance(meter_head, dict):
                updated_heads.append(meter_head)
                continue
            updated = dict(meter_head)
            dev_type = safe_int(updated.get(FIELD_DEV_TYPE))
            stat_id = self._subdevice_stat_id(
                entry,
                updated,
                dev_type=dev_type or SUBDEVICE_DEV_TYPE_METER_HEAD,
            )
            if stat_id is None:
                updated_heads.append(updated)
                continue
            cache_key = f"meter_head_stat:{stat_id}"
            if stale_ok and cache_key not in cache:
                cache[cache_key] = (0.0, {})
                updated_heads.append(updated)
                continue
            panel = await self._async_get_with_ttl_for(
                cache,
                cache_key,
                self._slow_metrics_interval_sec,
                cast(
                    "Callable[[], Awaitable[dict[str, Any]]]",
                    lambda sid=stat_id: self.api.async_get_device_meter_stat(sid),
                ),
                {},
                stale_ok=stale_ok,
            )
            if isinstance(panel, dict):
                for key in (FIELD_CHARGING_ENERGY, FIELD_DISCHARGING_ENERGY):
                    value = panel.get(key)
                    if value is not None and updated.get(key) != value:
                        updated[key] = value
                        changed = True
            updated_heads.append(updated)
        if changed:
            entry[PAYLOAD_METER_HEADS] = updated_heads

    async def _fetch_system(  # ruff: ignore[too-many-locals]  # Explicit cache slots isolate source failures.
        self,
        sys_id: str,
        *,
        today: date,
        system_cache: dict[str, dict[str, Any]],
        historical_month_refreshers: list[Callable[[], Awaitable[_CachePayload]]],
        stale_ok: bool = False,
    ) -> dict[str, Any]:
        if sys_id in system_cache:
            return system_cache[sys_id]
        # Keep slow endpoint failures isolated per slot. A single
        # TimeoutError / aiohttp.ClientError / SSL drop must not abort the
        # whole update cycle and mark every Jackery entity unavailable.
        # Map failures to the same defaults already wired in the
        # ``self._async_get_with_ttl(... default)`` calls below.
        slow_results = await asyncio.gather(
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_STATISTIC,
                self._slow_metrics_interval_sec,
                self.api.async_get_system_statistic,
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_ALARM,
                self._slow_metrics_interval_sec,
                self.api.async_get_alarm,
                None,
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_PV_TRENDS,
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_pv_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_DAY),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_WEEK),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_pv_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_WEEK),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_MONTH),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_pv_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_MONTH),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_YEAR),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_pv_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_YEAR),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_HOME_TRENDS,
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_home_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_DAY),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_WEEK),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_home_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_WEEK),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_MONTH),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_home_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_MONTH),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_YEAR),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_home_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_YEAR),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_BATTERY_TRENDS,
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_battery_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_DAY),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(
                    APP_SECTION_BATTERY_TRENDS,
                    DATE_TYPE_WEEK,
                ),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_battery_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_WEEK),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(
                    APP_SECTION_BATTERY_TRENDS,
                    DATE_TYPE_MONTH,
                ),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_battery_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_MONTH),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                self._app_period_section(
                    APP_SECTION_BATTERY_TRENDS,
                    DATE_TYPE_YEAR,
                ),
                self._slow_metrics_interval_sec,
                lambda sid: self.api.async_get_battery_trends(
                    sid,
                    **self._trend_query_kwargs(DATE_TYPE_YEAR),
                ),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_DYNAMIC_PRICE,
                self._price_config_interval_sec,
                self.api.async_get_dynamic_price,
                {},
                backoff_key=f"dynamic_price:{sys_id}",
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_PRICE,
                self._price_config_interval_sec,
                self.api.async_get_power_price,
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_PRICE_SOURCES,
                self._price_config_interval_sec,
                self.api.async_get_price_sources,
                [],
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl(
                sys_id,
                PAYLOAD_PRICE_HISTORY_CONFIG,
                self._price_config_interval_sec,
                self.api.async_get_price_history_config,
                {},
                stale_ok=stale_ok,
            ),
            return_exceptions=True,
        )
        # Per-slot defaults match the empty values already passed into
        # the ``_get_with_ttl`` calls above. ``alarm`` is None and
        # ``price_sources`` is a list; everything else collapses to {}.
        slow_defaults: tuple[Any, ...] = (
            {},  # statistic
            None,  # alarm
            {},  # pv_trends
            {},  # pv_trends_week
            {},  # pv_trends_month
            {},  # pv_trends_year
            {},  # home_trends
            {},  # home_trends_week
            {},  # home_trends_month
            {},  # home_trends_year
            {},  # battery_trends
            {},  # battery_trends_week
            {},  # battery_trends_month
            {},  # battery_trends_year
            {},  # dynamic_price
            {},  # price
            [],  # price_sources
            {},  # price_history_config
        )
        # Slot names line up with ``slow_defaults`` so a swallowed failure can
        # name the endpoint it belongs to. Substituting a default silently made
        # a permanently failing cloud call indistinguishable from a genuinely
        # unchanging value: a stale ``statistic`` section leaves lifetime
        # sensors sitting on their restored value with no trace anywhere.
        slow_slot_names: tuple[str, ...] = (
            "statistic",
            "alarm",
            "pv_trends",
            "pv_trends_week",
            "pv_trends_month",
            "pv_trends_year",
            "home_trends",
            "home_trends_week",
            "home_trends_month",
            "home_trends_year",
            "battery_trends",
            "battery_trends_week",
            "battery_trends_month",
            "battery_trends_year",
            "dynamic_price",
            "price",
            "price_sources",
            "price_history_config",
        )
        slow_safe: list[Any] = []
        for value, default, slot in zip(
            slow_results,
            slow_defaults,
            slow_slot_names,
            strict=True,
        ):
            if isinstance(value, BaseException):
                _LOGGER.debug(
                    "Jackery slow-metric %s for %s failed, using empty default: %s",
                    slot,
                    sys_id,
                    value,
                )
                slow_safe.append(default)
            else:
                slow_safe.append(value)
        (
            statistic,
            alarm,
            pv_trends,
            pv_trends_week,
            pv_trends_month,
            pv_trends_year,
            home_trends,
            home_trends_week,
            home_trends_month,
            home_trends_year,
            battery_trends,
            battery_trends_week,
            battery_trends_month,
            battery_trends_year,
            dynamic_price,
            price,
            price_sources,
            price_history_config,
        ) = slow_safe
        bundle: dict[str, Any] = {
            PAYLOAD_STATISTIC: statistic,
            PAYLOAD_ALARM: alarm,
            PAYLOAD_PV_TRENDS: pv_trends,
            self._app_period_section(
                APP_SECTION_PV_TRENDS,
                DATE_TYPE_WEEK,
            ): pv_trends_week,
            self._app_period_section(
                APP_SECTION_PV_TRENDS,
                DATE_TYPE_MONTH,
            ): pv_trends_month,
            self._app_period_section(
                APP_SECTION_PV_TRENDS,
                DATE_TYPE_YEAR,
            ): pv_trends_year,
            PAYLOAD_HOME_TRENDS: home_trends,
            self._app_period_section(
                APP_SECTION_HOME_TRENDS,
                DATE_TYPE_WEEK,
            ): home_trends_week,
            self._app_period_section(
                APP_SECTION_HOME_TRENDS,
                DATE_TYPE_MONTH,
            ): home_trends_month,
            self._app_period_section(
                APP_SECTION_HOME_TRENDS,
                DATE_TYPE_YEAR,
            ): home_trends_year,
            PAYLOAD_BATTERY_TRENDS: battery_trends,
            self._app_period_section(
                APP_SECTION_BATTERY_TRENDS,
                DATE_TYPE_WEEK,
            ): battery_trends_week,
            self._app_period_section(
                APP_SECTION_BATTERY_TRENDS,
                DATE_TYPE_MONTH,
            ): battery_trends_month,
            self._app_period_section(
                APP_SECTION_BATTERY_TRENDS,
                DATE_TYPE_YEAR,
            ): battery_trends_year,
            PAYLOAD_DYNAMIC_PRICE: dynamic_price,
            PAYLOAD_PRICE: price,
            PAYLOAD_PRICE_SOURCES: price_sources,
            PAYLOAD_PRICE_HISTORY_CONFIG: price_history_config,
        }
        month_history: dict[str, dict[int, dict[str, Any]]] = {}
        for prefix, stat_keys in self._SYSTEM_YEAR_BACKFILL_STAT_KEYS.items():
            if not self._needs_year_month_backfill(
                bundle,
                prefix,
                stat_keys,
                today=today,
            ):
                continue
            current_month_section = self._app_period_section(
                prefix,
                DATE_TYPE_MONTH,
            )
            current_month_source = bundle.get(current_month_section)
            months: dict[int, dict[str, Any]] = {}
            if isinstance(current_month_source, dict):
                months[today.month] = current_month_source
            if prefix == APP_SECTION_HOME_TRENDS:
                previous_months = list(range(1, today.month))

                def _make_previous_home_month_refresher(
                    cache_key: str,
                    request_kwargs: dict[str, str],
                ) -> Callable[[], Awaitable[_CachePayload]]:
                    async def _refresh() -> _CachePayload:
                        # ``_get_with_ttl_for`` owns the single shared HTTP
                        # gate for every non-stale fetch. Acquiring that
                        # semaphore here as well self-deadlocks when the
                        # configured capacity is one and consumes two
                        # permits per request at higher capacities.
                        per_system = self._slow_cache.setdefault(sys_id, {})
                        return await self._async_get_with_ttl_for(
                            per_system,
                            cache_key,
                            self._price_config_interval_sec,
                            lambda: self.api.async_get_home_trends(
                                sys_id,
                                **request_kwargs,
                            ),
                            {},
                            stale_ok=False,
                        )

                    return _refresh

                async def _fetch_previous_home_month(
                    month: int,
                    section_prefix: str,
                ) -> _CachePayload:
                    request_kwargs = app_month_request_kwargs(today.year, month)
                    cache_key = (
                        f"{section_prefix}_{DATE_TYPE_MONTH}_{today.year}_{month:02d}"
                    )
                    cache_entry = self._slow_cache.setdefault(sys_id, {}).get(cache_key)
                    cache_needs_refresh = (
                        cache_entry is None
                        or cache_entry[0] <= 0.0
                        or time.monotonic() - cache_entry[0]
                        >= self._price_config_interval_sec
                    )
                    if stale_ok and cache_needs_refresh:
                        historical_month_refreshers.append(
                            _make_previous_home_month_refresher(
                                cache_key,
                                request_kwargs,
                            )
                        )
                    return await self._async_get_with_ttl(
                        sys_id,
                        cache_key,
                        self._price_config_interval_sec,
                        lambda sid: self.api.async_get_home_trends(
                            sid,
                            **request_kwargs,
                        ),
                        {},
                        stale_ok=stale_ok,
                    )

                # A single 404 (e.g. the device was bought mid-year and
                # earlier months legitimately do not exist) must not abort
                # the whole year backfill. ``return_exceptions`` lets the
                # ``isinstance(source, dict)`` filter below quietly skip
                # BaseException entries.
                sources = await asyncio.gather(
                    *(
                        _fetch_previous_home_month(month, prefix)
                        for month in previous_months
                    ),
                    return_exceptions=True,
                )
                months.update({
                    month: source
                    for month, source in zip(previous_months, sources, strict=False)
                    if isinstance(source, dict)
                })
            if months:
                month_history[prefix] = months
        apply_year_month_backfill(bundle, month_history)
        system_cache[sys_id] = bundle
        return bundle

    @staticmethod
    def _device_month_backoff_key(
        base_key: str,
        month: int,
        *,
        year: int,
    ) -> str:
        """Return one device/section/month backoff key."""
        return f"{base_key}:{DATE_TYPE_MONTH}:{year}-{month:02d}"

    @staticmethod
    async def _async_store_named_device_request(
        values: dict[tuple[str, str], Any | BaseException],
        device_id: str,
        endpoint: str,
        request: Coroutine[Any, Any, Any],
    ) -> None:
        """Store one device endpoint result without cancelling peers."""
        try:
            values[device_id, endpoint] = await request
        except (JackeryAuthError, asyncio.CancelledError):  # fmt: skip
            raise
        except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]  # endpoint isolation
            values[device_id, endpoint] = err

    async def _async_fetch_named_device_requests(
        self,
        device_id: str,
        task_names: list[str],
        tasks: list[Coroutine[Any, Any, Any]],
    ) -> dict[tuple[str, str], Any | BaseException]:
        """Run named device endpoints concurrently with auth propagation."""
        values: dict[tuple[str, str], Any | BaseException] = {}
        try:
            async with asyncio.TaskGroup() as group:
                for endpoint, request in zip(task_names, tasks, strict=True):
                    group.create_task(
                        self._async_store_named_device_request(
                            values,
                            device_id,
                            endpoint,
                            request,
                        ),
                        name=f"{DOMAIN}_http_{device_id}_{endpoint}",
                    )
        except* JackeryAuthError as auth_group:
            raise auth_group.exceptions[0] from None
        return values

    async def _async_fetch_device_month(
        self,
        context: _DeviceExtrasContext,
        section_prefix: str,
        month: int,
    ) -> dict[str, Any]:
        """Fetch one historical device month through the shared TTL cache."""
        kwargs = app_month_request_kwargs(context.today.year, month)
        options: _HistoricalAppChartFetchOptions = {
            "device_id": context.device_id,
            "system_id": context.system_id,
            "ct_device_id": context.ct_device_id or context.device_id,
            "section_prefix": section_prefix,
            "date_type": DATE_TYPE_MONTH,
            "period_start": date(context.today.year, month, 1),
        }
        request = self._historical_app_chart_request(options, kwargs)
        backoff_base = {
            APP_SECTION_PV_STAT: "pv_stat",
            APP_SECTION_BATTERY_STAT: "battery_stat",
            APP_SECTION_HOME_STAT: "home_stat",
            APP_SECTION_CT_STAT: "ct_stat",
            APP_SECTION_EPS_STAT: "eps_stat",
        }.get(section_prefix)
        if request is None or backoff_base is None:
            return {}
        cache = self._slow_cache.setdefault(f"dev:{context.device_id}", {})
        cache_key = (
            f"{section_prefix}_{DATE_TYPE_MONTH}_{context.today.year}_{month:02d}"
        )
        value = await self._async_get_with_ttl_for(
            cache,
            cache_key,
            self._price_config_interval_sec,
            request,
            {},
            backoff_key=self._device_month_backoff_key(
                f"dev:{context.device_id}:{backoff_base}",
                month,
                year=context.today.year,
            ),
        )
        return value if isinstance(value, dict) else {}

    async def _async_fetch_device_months(
        self,
        context: _DeviceExtrasContext,
        month_requests: list[tuple[str, int]],
    ) -> dict[tuple[str, int], dict[str, Any]]:
        """Fetch a bounded set of historical device months independently."""
        results = await asyncio.gather(
            *(
                self._async_fetch_device_month(context, prefix, month)
                for prefix, month in month_requests
            ),
            return_exceptions=True,
        )
        sources: dict[tuple[str, int], dict[str, Any]] = {}
        for key, result in zip(month_requests, results, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, JackeryAuthError):
                raise result
            if isinstance(result, dict):
                sources[key] = result
        return sources

    def _cached_device_period_request(
        self,
        context: _DeviceExtrasContext,
        section_prefix: str,
        date_type: str,
        fetcher: Callable[[], Awaitable[dict[str, Any]]],
        backoff_suffix: str,
    ) -> tuple[str, Coroutine[Any, Any, _CachePayload]]:
        """Build one cached device-period request and its result key."""
        cache_key = self._app_period_section(section_prefix, date_type)
        cache = self._slow_cache.setdefault(f"dev:{context.device_id}", {})
        return (
            cache_key,
            self._async_get_with_ttl_for(
                cache,
                cache_key,
                self._slow_metrics_interval_sec,
                fetcher,
                {},
                backoff_key=(f"dev:{context.device_id}:{backoff_suffix}:{date_type}"),
                stale_ok=context.stale_ok,
            ),
        )

    def _device_period_requests(
        self,
        context: _DeviceExtrasContext,
    ) -> list[tuple[str, Coroutine[Any, Any, _CachePayload]]]:
        """Build every documented period request for one device."""
        requests: list[tuple[str, Coroutine[Any, Any, _CachePayload]]] = []
        for date_type in APP_PERIOD_DATE_TYPES:
            kwargs = self._trend_query_kwargs(date_type)
            if context.system_id:
                requests.append(
                    self._cached_device_period_request(
                        context,
                        APP_SECTION_PV_STAT,
                        date_type,
                        cast(
                            "Callable[[], Awaitable[dict[str, Any]]]",
                            lambda q=kwargs, system_id=context.system_id: (
                                self.api.async_get_device_pv_stat(
                                    context.device_id,
                                    system_id,
                                    **q,
                                )
                            ),
                        ),
                        "pv_stat",
                    )
                )
            requests.extend((
                self._cached_device_period_request(
                    context,
                    APP_SECTION_BATTERY_STAT,
                    date_type,
                    cast(
                        "Callable[[], Awaitable[dict[str, Any]]]",
                        lambda q=kwargs: self.api.async_get_device_battery_stat(
                            context.device_id,
                            **q,
                        ),
                    ),
                    "battery_stat",
                ),
                self._cached_device_period_request(
                    context,
                    APP_SECTION_HOME_STAT,
                    date_type,
                    cast(
                        "Callable[[], Awaitable[dict[str, Any]]]",
                        lambda q=kwargs: self.api.async_get_device_home_stat(
                            context.device_id,
                            **q,
                        ),
                    ),
                    "home_stat",
                ),
                self._cached_device_period_request(
                    context,
                    APP_SECTION_CT_STAT,
                    date_type,
                    cast(
                        "Callable[[], Awaitable[dict[str, Any]]]",
                        partial(
                            self._async_get_device_ct_stat_with_l2_fallback,
                            context.ct_device_id or context.device_id,
                            DevicePeriodQuery.from_kwargs(kwargs),
                        ),
                    ),
                    "ct_stat",
                ),
                self._cached_device_period_request(
                    context,
                    APP_SECTION_EPS_STAT,
                    date_type,
                    cast(
                        "Callable[[], Awaitable[dict[str, Any]]]",
                        lambda q=kwargs: self.api.async_get_device_eps_stat(
                            context.device_id,
                            **q,
                        ),
                    ),
                    "eps_stat",
                ),
                self._cached_device_period_request(
                    context,
                    APP_SECTION_SYMMETRY_STAT,
                    date_type,
                    cast(
                        "Callable[[], Awaitable[dict[str, Any]]]",
                        lambda q=kwargs: self.api.async_get_symmetry_stat(
                            device_sn=(
                                self.data[context.device_id].get(FIELD_DEVICE_SN)
                                or context.device_id
                            ),
                            **q,
                        ),
                    ),
                    "symmetry_stat",
                ),
            ))
        return requests

    def _device_extras_requests(
        self,
        context: _DeviceExtrasContext,
    ) -> tuple[list[str], list[Coroutine[Any, Any, Any]]]:
        """Build named slow-endpoint requests for one device."""
        dev_id = context.device_id
        dev_sn = context.device_sn
        stale_ok = context.stale_ok
        per_dev_key = f"dev:{dev_id}"
        per_dev = self._slow_cache.setdefault(per_dev_key, {})
        backoff_today_key = f"{per_dev_key}:today_energy"
        task_names: list[str] = [PAYLOAD_DEVICE_STATISTIC, PAYLOAD_LOCATION]
        tasks = [
            self._async_get_with_ttl_for(
                per_dev,
                PAYLOAD_DEVICE_STATISTIC,
                self._slow_metrics_interval_sec,
                lambda: self.api.async_get_device_statistic(dev_id),
                {},
                stale_ok=stale_ok,
            ),
            self._async_get_with_ttl_for(
                per_dev,
                PAYLOAD_LOCATION,
                self._price_config_interval_sec,
                lambda: self.api.async_get_location(dev_id),
                {},
                stale_ok=stale_ok,
            ),
        ]

        for endpoint, request in self._device_period_requests(context):
            task_names.append(endpoint)
            tasks.append(request)
        if dev_sn:
            # REST pack/list is slow and often returns null for SolarVault.
            # Live pack values are refreshed via MQTT subdevice queries.
            pack_interval_sec = self._slow_metrics_interval_sec
            task_names.append(PAYLOAD_OTA)  # ruff: ignore[repeated-append]  # Keep name adjacent to its coroutine.
            tasks.append(  # ruff: ignore[repeated-append]  # Positional pairing with task_names is intentional.
                self._async_get_with_ttl_for(
                    per_dev,
                    PAYLOAD_OTA,
                    self._price_config_interval_sec,
                    lambda: self.api.async_get_ota_info(dev_sn),
                    {},
                    stale_ok=stale_ok,
                ),
            )
            task_names.append(PAYLOAD_BATTERY_PACKS)
            tasks.append(
                self._async_get_with_ttl_for(
                    per_dev,
                    PAYLOAD_BATTERY_PACKS,
                    pack_interval_sec,
                    lambda: self.api.async_get_battery_pack_list(dev_sn),
                    [],
                    stale_ok=stale_ok,
                ),
            )
            # /v1/device/stat/today — compact today KPIs
            # (TodayEnergyApi: de/dg/dh/ds). Keyed by deviceSn, no
            # period parameters. Slow-metrics TTL so the fast 30 s
            # refresh does not hammer the cloud.
            task_names.append(APP_SECTION_TODAY_ENERGY)
            tasks.append(
                self._async_get_with_ttl_for(
                    per_dev,
                    APP_SECTION_TODAY_ENERGY,
                    self._slow_metrics_interval_sec,
                    lambda: self.api.async_get_today_energy(dev_sn),
                    {},
                    backoff_key=backoff_today_key,
                    stale_ok=stale_ok,
                ),
            )
        return task_names, tasks

    async def _async_apply_device_year_month_backfill(
        self,
        context: _DeviceExtrasContext,
        out: dict[str, Any],
    ) -> None:
        """Repair current-year totals from independently fetched months."""
        today = context.today
        stale_ok = context.stale_ok
        # The previous-month backfill issues up to ``today.month - 1``
        # serial cloud round-trips per prefix (x5 prefixes). On the fast
        # critical update path (``stale_ok``) that blocking work is exactly
        # the L5-independent overrun source Q4 targets, so it is deferred to
        # the non-blocking background slow-refresh pass (which runs with
        # ``stale_ok=False``). Same-cycle derived consistency is unaffected:
        # the year value keeps its already-cached backfilled total until the
        # background pass refreshes it.
        pending_month_history: dict[str, dict[int, dict[str, Any]]] = {}
        month_requests: list[tuple[str, int]] = []
        for prefix, stat_keys in self._DEVICE_YEAR_BACKFILL_STAT_KEYS.items():
            if stale_ok:
                break
            if not self._needs_year_month_backfill(
                out,
                prefix,
                stat_keys,
                today=today,
            ):
                continue
            current_month_section = self._app_period_section(
                prefix,
                DATE_TYPE_MONTH,
            )
            current_month_source = out.get(current_month_section)
            months: dict[int, dict[str, Any]] = {}
            if isinstance(current_month_source, dict):
                months[today.month] = current_month_source
            pending_month_history[prefix] = months
            month_requests.extend((prefix, month) for month in range(1, today.month))

        # Flatten all prefixes into one bounded queue. This avoids five serial
        # timeout waves while preserving per-month failure isolation.
        month_sources = await self._async_fetch_device_months(
            context,
            month_requests,
        )
        sources = [month_sources.get(key) for key in month_requests]
        for (prefix, month), source in zip(
            month_requests,
            sources,
            strict=False,
        ):
            if isinstance(source, dict):
                pending_month_history[prefix][month] = source
        month_history = {
            prefix: months for prefix, months in pending_month_history.items() if months
        }
        apply_year_month_backfill(out, month_history)

    async def _fetch_device_extras(
        self,
        context: _DeviceExtrasContext,
    ) -> dict[str, Any]:
        """Device-level slow metrics (deviceStatistic, OTA, location).

        deviceStatistic: changes on ~5 min boundary, like system stats.
        OTA + location: change practically never → hourly TTL.
        """
        dev_id = context.device_id
        dev_sn = context.device_sn
        task_names, tasks = self._device_extras_requests(context)
        # Keep device-metric failures local. One HTTP 5xx, timeout, or
        # payload-parse error must not abort the whole zip and blank every
        # per-device entity; map exceptions back to the structural default
        # expected by downstream consumers.
        values_by_endpoint = await self._async_fetch_named_device_requests(
            dev_id,
            task_names,
            tasks,
        )
        raw_values = [values_by_endpoint[dev_id, endpoint] for endpoint in task_names]
        device_extras_defaults: dict[str, Any] = {
            PAYLOAD_DEVICE_STATISTIC: {},
            PAYLOAD_LOCATION: {},
            PAYLOAD_OTA: {},
            PAYLOAD_BATTERY_PACKS: [],
        }
        values = [
            v
            if not isinstance(v, BaseException)
            else device_extras_defaults.get(name, {})
            for name, v in zip(task_names, raw_values, strict=False)
        ]
        out: dict[str, Any] = dict(zip(task_names, values, strict=False))
        out.setdefault(PAYLOAD_DEVICE_STATISTIC, {})
        out.setdefault(PAYLOAD_LOCATION, {})
        out.setdefault(PAYLOAD_OTA, {})
        out.setdefault(PAYLOAD_BATTERY_PACKS, [])

        packs = out.get(PAYLOAD_BATTERY_PACKS) or []
        if isinstance(packs, list) and packs:
            await self._async_enrich_battery_pack_ota(
                dev_id,
                packs,
                dev_sn,
                fetch_missing=False,
            )

        await self._async_apply_device_year_month_backfill(context, out)

        return out

    def _prepare_daily_cache_rollover(self) -> tuple[date, bool]:
        """Invalidate day-bounded caches at local calendar boundaries."""
        today = self._local_today()
        local_daily_allow_new_anchor = (
            self._cached_date is not None and self._cached_date != today
        )
        if local_daily_allow_new_anchor:
            cached_date = cast("date", self._cached_date)  # ty: ignore[redundant-cast]
            _LOGGER.debug(
                "Jackery: day rollover (%s -> %s), clearing day-bounded caches",
                self._cached_date,
                today,
            )
            cache_keys_to_clear = {
                PAYLOAD_STATISTIC,
                PAYLOAD_PV_TRENDS,
                self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_YEAR),
                PAYLOAD_HOME_TRENDS,
                self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_YEAR),
                PAYLOAD_BATTERY_TRENDS,
                self._app_period_section(APP_SECTION_BATTERY_TRENDS, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_BATTERY_TRENDS, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_BATTERY_TRENDS, DATE_TYPE_YEAR),
                self._app_period_section(APP_SECTION_PV_STAT, DATE_TYPE_DAY),
                self._app_period_section(APP_SECTION_PV_STAT, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_PV_STAT, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_PV_STAT, DATE_TYPE_YEAR),
                self._app_period_section(APP_SECTION_BATTERY_STAT, DATE_TYPE_DAY),
                self._app_period_section(APP_SECTION_BATTERY_STAT, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_BATTERY_STAT, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_BATTERY_STAT, DATE_TYPE_YEAR),
                self._app_period_section(APP_SECTION_HOME_STAT, DATE_TYPE_DAY),
                self._app_period_section(APP_SECTION_HOME_STAT, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_HOME_STAT, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_HOME_STAT, DATE_TYPE_YEAR),
                self._app_period_section(APP_SECTION_CT_STAT, DATE_TYPE_DAY),
                self._app_period_section(APP_SECTION_CT_STAT, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_CT_STAT, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_CT_STAT, DATE_TYPE_YEAR),
                self._app_period_section(APP_SECTION_EPS_STAT, DATE_TYPE_DAY),
                self._app_period_section(APP_SECTION_EPS_STAT, DATE_TYPE_WEEK),
                self._app_period_section(APP_SECTION_EPS_STAT, DATE_TYPE_MONTH),
                self._app_period_section(APP_SECTION_EPS_STAT, DATE_TYPE_YEAR),
                APP_SECTION_TODAY_ENERGY,
            }
            if cached_date.isocalendar()[:2] != today.isocalendar()[:2]:
                cache_keys_to_clear.update({
                    self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_WEEK),
                    self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_WEEK),
                    self._app_period_section(
                        APP_SECTION_BATTERY_TRENDS,
                        DATE_TYPE_WEEK,
                    ),
                    self._app_period_section(APP_SECTION_PV_STAT, DATE_TYPE_WEEK),
                    self._app_period_section(APP_SECTION_BATTERY_STAT, DATE_TYPE_WEEK),
                    self._app_period_section(APP_SECTION_HOME_STAT, DATE_TYPE_WEEK),
                    self._app_period_section(APP_SECTION_CT_STAT, DATE_TYPE_WEEK),
                    self._app_period_section(APP_SECTION_EPS_STAT, DATE_TYPE_WEEK),
                })
            if (cached_date.year, cached_date.month) != (
                today.year,
                today.month,
            ):
                cache_keys_to_clear.update({
                    self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_MONTH),
                    self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_MONTH),
                    self._app_period_section(
                        APP_SECTION_BATTERY_TRENDS,
                        DATE_TYPE_MONTH,
                    ),
                    self._app_period_section(APP_SECTION_PV_STAT, DATE_TYPE_MONTH),
                    self._app_period_section(APP_SECTION_BATTERY_STAT, DATE_TYPE_MONTH),
                    self._app_period_section(APP_SECTION_HOME_STAT, DATE_TYPE_MONTH),
                    self._app_period_section(APP_SECTION_CT_STAT, DATE_TYPE_MONTH),
                    self._app_period_section(APP_SECTION_EPS_STAT, DATE_TYPE_MONTH),
                })
            if cached_date.year != today.year:
                cache_keys_to_clear.update({
                    self._app_period_section(APP_SECTION_PV_TRENDS, DATE_TYPE_YEAR),
                    self._app_period_section(APP_SECTION_HOME_TRENDS, DATE_TYPE_YEAR),
                    self._app_period_section(
                        APP_SECTION_BATTERY_TRENDS,
                        DATE_TYPE_YEAR,
                    ),
                    self._app_period_section(APP_SECTION_PV_STAT, DATE_TYPE_YEAR),
                    self._app_period_section(APP_SECTION_BATTERY_STAT, DATE_TYPE_YEAR),
                    self._app_period_section(APP_SECTION_HOME_STAT, DATE_TYPE_YEAR),
                    self._app_period_section(APP_SECTION_CT_STAT, DATE_TYPE_YEAR),
                    self._app_period_section(APP_SECTION_EPS_STAT, DATE_TYPE_YEAR),
                })
            for cache in self._slow_cache.values():
                for cache_key in cache_keys_to_clear:
                    cache.pop(cache_key, None)
            # Stat-import dedup cache spans calendar days; stale signatures
            # from yesterday would prevent fresh buckets from being written to
            # the HA recorder after midnight.
            self._stat_import_last_sig.clear()
        self._cached_date = today
        return today, local_daily_allow_new_anchor

    async def _async_prepare_guarded_http_update(self) -> None:
        """Consume supplemental notices and ensure HTTP discovery is ready."""
        mqtt_mgr = getattr(self, "_mqtt_mgr", None)
        if mqtt_mgr is not None and hasattr(mqtt_mgr, "auth_failure_message"):
            mqtt_auth_notice = mqtt_mgr.auth_failure_message
            if mqtt_auth_notice is not None:
                _LOGGER.debug(
                    "Jackery MQTT auth notice consumed by HTTP poll; HTTP/API "
                    "remains the auth authority and polling continues: %s",
                    mqtt_auth_notice,
                )
                mqtt_mgr.auth_failure_message = None

        # The passive reconnect path (``_async_ensure_mqtt`` without
        # ``wait_connected=True``) does not observe the CONNACK outcome
        # directly. If the MQTT client recorded broker auth rejections, treat
        # that as an app-conflict pause and keep the HTTP poll alive.
        if self._mqtt is not None:
            streak = self._mqtt.consecutive_auth_failures
            if streak > 0 and not self._mqtt.is_connected:
                last_error = self._mqtt.diagnostics.get("last_error") or "unknown"
                self._pause_mqtt_after_auth_failure(last_error, streak=streak)
        # Local-first SystemBody fill (F6): workModel/maxSysOutPw/... have
        # no HTTP source; the throttled BLE-first query keeps them alive
        # without a healthy cloud-MQTT session. Never awaited in the poll.
        self._schedule_background_once(
            "system_info_query",
            lambda: self._async_query_system_info_for_missing(ensure_mqtt=False),
            name=f"{DOMAIN}_system_info_query",
        )
        if not self._device_index:
            await self.async_discover()
            if not self._device_index:
                msg = "No Jackery devices found."
                raise UpdateFailed(msg)

        self._schedule_background_once(
            "runtime_discovery_refresh",
            self._async_refresh_discovery_if_due,
            name=f"{DOMAIN}_runtime_discovery_refresh",
        )

    def _guarded_property_payload(
        self,
        device_id: str,
        property_result: dict[str, Any] | BaseException,
        cycle: _GuardedUpdateCycle,
    ) -> dict[str, Any] | None:
        """Validate one authoritative property result and preserve failures."""
        if isinstance(property_result, JackeryAuthError):
            _raise_config_entry_auth_failed(
                "Jackery credentials were rejected during property refresh",
                property_result,
            )
        if isinstance(property_result, JackeryError):
            self._bump_polling_diag("failures")
            if "code=20000" in str(property_result):
                cycle.invalid_device_ids.append(device_id)
            _LOGGER.warning(
                "property fetch failed for %s: %s",
                device_id,
                property_result,
            )
            if self.data and device_id in self.data:
                cycle.result[device_id] = self.data[device_id]
            elif (
                "code=20000" not in str(property_result)
                and cycle.first_property_failure is None
            ):
                cycle.first_property_failure = (device_id, property_result)
            return None
        if isinstance(property_result, BaseException):
            raise property_result
        cycle.property_fetch_completed = True
        if property_result:
            self._last_http_device_refresh_monotonic[device_id] = time.monotonic()
        self._bump_polling_diag("fetches")
        if not property_result:
            self._bump_polling_diag("empty_fetches")
        return property_result

    async def _async_prepare_guarded_device_sources(
        self,
        dev_id: str,
        idx: dict[str, Any],
        property_result: dict[str, Any] | BaseException,
        cycle: _GuardedUpdateCycle,
    ) -> _GuardedDeviceSources | None:
        """Validate property data and attach stale-safe cached extras."""
        today = cycle.today
        devices_needing_refresh = cycle.devices_needing_refresh
        old_entry: dict[str, Any] = {}
        if self.data:
            old_entry = self.data.get(dev_id) or {}
        payload = self._guarded_property_payload(dev_id, property_result, cycle)
        if payload is None:
            return None

        # Pull SN from either the fresh property payload or the discovery
        # metadata — needed for the OTA endpoint (which keys on SN).
        dev_sn = (payload.get(PAYLOAD_DEVICE) or {}).get(FIELD_DEVICE_SN) or (
            idx.get(PAYLOAD_DEVICE_META) or {}
        ).get(FIELD_DEVICE_SN)
        sys_id = str(idx.get(FIELD_SYSTEM_ID)) if idx.get(FIELD_SYSTEM_ID) else None
        # Resolve the CT/Smart-Meter accessory's own deviceId from the
        # discovery index so the /v1/device/stat/ct endpoint is queried
        # with the accessory id it expects (not the main device id).
        ct_dev_id = self._smart_meter_accessory_device_id(idx)
        try:
            # Fast critical path: never block the L3 property cycle on the
            # slow per-device stat/OTA/pack endpoints. Serve the cached
            # (possibly stale) extras and let the background slow-refresh
            # pass fetch fresh data, exactly like the system-level metrics
            # below. HTTP L3 stays fast and is never gated by L5.
            extras = await self._fetch_device_extras(
                _DeviceExtrasContext(
                    device_id=dev_id,
                    device_sn=dev_sn,
                    system_id=sys_id,
                    ct_device_id=ct_dev_id,
                    today=today,
                    stale_ok=True,
                )
            )
        except JackeryAuthError as err:
            _LOGGER.debug(
                "Jackery slow device extras were auth-rejected for %s; "
                "using empty extras while the primary property fetch remains "
                "authoritative: %s",
                dev_id,
                exception_debug_message(err),
            )
            extras = {
                PAYLOAD_DEVICE_STATISTIC: {},
                PAYLOAD_LOCATION: {},
                PAYLOAD_OTA: {},
                PAYLOAD_BATTERY_PACKS: [],
            }
        # Track devices whose per-device slow-metric cache went stale this
        # cycle so the background refresh re-fetches them off the critical
        # path (mirrors the system-level ``systems_needing_refresh`` logic).
        per_dev_cache = self._slow_cache.get(f"dev:{dev_id}", {})
        pack_cache_entry = per_dev_cache.get(PAYLOAD_BATTERY_PACKS)
        pack_cache_timestamp = (
            pack_cache_entry[0] if pack_cache_entry is not None else 0.0
        )
        pack_response_is_new = (
            pack_cache_timestamp > 0
            and pack_cache_timestamp
            > self._battery_pack_http_cache_seen.get(dev_id, float("-inf"))
        )
        if per_dev_cache and self._device_slow_cache_refresh_due(
            dev_id,
            device_sn=dev_sn,
            system_id=sys_id,
        ):
            devices_needing_refresh[dev_id] = (
                dev_id,
                dev_sn,
                sys_id,
                ct_dev_id,
            )

        return _GuardedDeviceSources(
            old_entry=old_entry,
            payload=payload,
            device_sn=dev_sn,
            system_id=sys_id,
            extras=extras,
            pack_cache_timestamp=pack_cache_timestamp,
            pack_response_is_new=pack_response_is_new,
        )

    async def _async_build_guarded_device_base_entry(
        self,
        dev_id: str,
        idx: dict[str, Any],
        sources: _GuardedDeviceSources,
        cycle: _GuardedUpdateCycle,
    ) -> dict[str, Any]:
        """Merge primary properties, local counters, packs, and Shelly data."""
        today = cycle.today
        # Keep the pristine sanitized HTTP body separate from the
        # override result: PAYLOAD_HTTP_PROPERTIES is the diagnostic
        # "what did HTTP really say" surface and must not be
        # contaminated by live-override shadowing (A2, 2026-07-03).
        raw_http_props = sources.payload.get(PAYLOAD_PROPERTIES) or {}
        if not isinstance(raw_http_props, dict):
            raw_http_props = {}
        http_props = sanitize_main_properties(raw_http_props)
        merged_props = self._merge_main_properties_for_device(
            dev_id,
            sources.old_entry.get(PAYLOAD_PROPERTIES) or {},
            http_props,
            source=TransportSource.HTTP,
        )
        local_daily_properties = self._local_daily_counter_properties(
            merged_props,
            sources.old_entry,
        )
        local_daily_energy = self._refresh_local_daily_for_device(
            dev_id,
            local_daily_properties,
            today=today,
            allow_new_anchor_delta=cycle.local_daily_allow_new_anchor,
        )

        extra_packs = sources.extras.get(PAYLOAD_BATTERY_PACKS) or []
        old_packs = sources.old_entry.get(PAYLOAD_BATTERY_PACKS) or []
        if extra_packs:
            battery_packs = self._merge_battery_pack_lists(
                old_packs,
                extra_packs,
            )
        elif isinstance(old_packs, list):
            battery_packs = old_packs
        else:
            battery_packs = []
        if sources.pack_response_is_new:
            self._battery_pack_http_cache_seen[dev_id] = sources.pack_cache_timestamp
        if battery_packs:
            await self._async_enrich_battery_pack_ota(
                dev_id,
                battery_packs,
                sources.device_sn,
                fetch_missing=False,
            )
            self._schedule_battery_pack_ota_enrichment(dev_id)

        period_payloads = {
            # Preserve every cloud answer, including genuine zeros. Source
            # fusion and Recorder import must not discard transport data.
            section: dict(sources.extras.get(section) or {})
            for prefix in (
                APP_SECTION_PV_STAT,
                APP_SECTION_BATTERY_STAT,
                APP_SECTION_HOME_STAT,
                APP_SECTION_CT_STAT,
                APP_SECTION_EPS_STAT,
                APP_SECTION_SYMMETRY_STAT,
            )
            for date_type in APP_PERIOD_DATE_TYPES
            for section in (self._app_period_section(prefix, date_type),)
        }
        entry: dict[str, Any] = {
            PAYLOAD_DEVICE: sources.payload.get(PAYLOAD_DEVICE) or {},
            PAYLOAD_PROPERTIES: merged_props,
            PAYLOAD_HTTP_PROPERTIES: http_props,
            PAYLOAD_SYSTEM: idx.get(PAYLOAD_SYSTEM_META) or {},
            PAYLOAD_DISCOVERY: idx.get(PAYLOAD_DEVICE_META) or {},
            PAYLOAD_DEVICE_STATISTIC: dict(
                sources.extras.get(PAYLOAD_DEVICE_STATISTIC) or {}
            ),
            **period_payloads,
            # Preserve ``device/stat/today`` so reconciliation can compare
            # it with the dated day-stat response without losing either.
            APP_SECTION_TODAY_ENERGY: dict(
                sources.extras.get(APP_SECTION_TODAY_ENERGY) or {}
            ),
            PAYLOAD_OTA: sources.extras.get(PAYLOAD_OTA) or {},
            PAYLOAD_LOCATION: sources.extras.get(PAYLOAD_LOCATION) or {},
            PAYLOAD_BATTERY_PACKS: battery_packs,
        }
        if local_daily_energy:
            entry[PAYLOAD_LOCAL_DAILY_ENERGY] = local_daily_energy
        for cached_key in PRESERVED_FAST_PAYLOAD_KEYS:
            if cached_key in sources.old_entry:
                entry[cached_key] = self._preserved_fast_payload_value(
                    cached_key,
                    sources.old_entry[cached_key],
                )
        # Overlay cached MQTT CombineData system-info fields back onto
        # PAYLOAD_PROPERTIES.  The HTTP property endpoint (HomeBody)
        # never returns these keys (SystemBody only), so without this
        # step the sensors would flip to Unknown whenever MQTT is
        # temporarily disconnected.
        entry[PAYLOAD_PROPERTIES] = self._overlay_cached_system_info(
            dev_id,
            entry.get(PAYLOAD_PROPERTIES) or {},
        )
        for accessory in self._entry_subdevice_candidates(entry):
            self._merge_shelly_cloud_item(entry, accessory)
        for shelly_device in cycle.shelly_cloud_devices:
            if self._shelly_cloud_device_matches_entry(entry, shelly_device):
                shelly_source = (
                    {
                        **shelly_device,
                        SUBDEVICE_FIELD_LAST_SEEN_AT: datetime.now(UTC).isoformat(),
                    }
                    if cycle.shelly_cache_is_new
                    else shelly_device
                )
                self._merge_shelly_cloud_item(
                    entry,
                    shelly_source,
                    fill_only=(
                        not cycle.shelly_cache_is_new or self._live_ct_is_fresh(dev_id)
                    ),
                )
        return entry

    async def _async_merge_guarded_device_system(
        self,
        dev_id: str,
        system_id: str | None,
        entry: dict[str, Any],
        cycle: _GuardedUpdateCycle,
    ) -> None:
        """Merge stale-safe system metrics, price overrides, and currency."""
        sys_id = system_id
        today = cycle.today
        system_cache = cycle.system_cache
        historical_month_refreshers = cycle.historical_month_refreshers
        systems_needing_refresh = cycle.systems_needing_refresh
        if sys_id:
            try:
                sys_data = await self._fetch_system(
                    sys_id,
                    today=today,
                    system_cache=system_cache,
                    historical_month_refreshers=historical_month_refreshers,
                    stale_ok=True,
                )
            except JackeryAuthError as err:
                _LOGGER.debug(
                    "Jackery slow system data was auth-rejected for %s; "
                    "using empty system extras while the primary property "
                    "fetch remains authoritative: %s",
                    sys_id,
                    exception_debug_message(err),
                )
                sys_data = {}
            # When stale_ok was used, the slow-metric cache may have
            # returned data older than the TTL.  Track these systems
            # so we can refresh them in a non-blocking background task.
            if (
                self._system_slow_cache_refresh_due(sys_id)
                and sys_id not in systems_needing_refresh
            ):
                systems_needing_refresh.add(sys_id)
            # A cold/never-fetched slow-metrics TTL cache seeds alarm as
            # ``None`` (see ``_get_with_ttl_for``'s stale_ok cold-cache
            # branch), which is indistinguishable here from "HTTP hasn't
            # spoken yet". Without this guard that ``None`` unconditionally
            # overwrites an ``entry[PAYLOAD_ALARM]`` already restored from
            # an MQTT push by the preserve loop above (F-SW2-3). A genuine
            # HTTP alarm result (including an authoritative "no active
            # alarms" empty list) is never ``None`` and still applies.
            if sys_data.get(PAYLOAD_ALARM) is None and PAYLOAD_ALARM in entry:
                sys_data = {
                    key: value
                    for key, value in sys_data.items()
                    if key != PAYLOAD_ALARM
                }
            live_system_fields = {
                key: (entry.get(PAYLOAD_SYSTEM) or {}).get(key)
                for key in (FIELD_TIMEZONE, FIELD_GRID_STANDARD)
                if (entry.get(PAYLOAD_SYSTEM) or {}).get(key) is not None
            }
            entry.update(sys_data)
            if live_system_fields:
                system = dict(entry.get(PAYLOAD_SYSTEM) or {})
                system.update(live_system_fields)
                entry[PAYLOAD_SYSTEM] = system
            self._reconcile_compact_today_energy(entry, today=today)
        override = self._price_overrides.get(dev_id)
        if override:
            override_ts, price_updates = override
            if time.monotonic() - override_ts < self._PRICE_OVERRIDE_TTL_SEC:
                entry[PAYLOAD_PRICE] = merge_dict_values(
                    entry.get(PAYLOAD_PRICE) or {},
                    price_updates,
                )
            else:
                self._price_overrides.pop(dev_id, None)
        # The device-list wire payload omits `currency`; it is carried only
        # in the price section. Mirror it onto the device meta so the field
        # is a processed value rather than a null in diagnostics/entities.
        device_meta = entry.get(PAYLOAD_DEVICE)
        price_section = entry.get(PAYLOAD_PRICE)
        if (
            isinstance(device_meta, dict)
            and isinstance(price_section, dict)
            and device_meta.get(FIELD_CURRENCY) is None
        ):
            currency = (
                price_section.get(FIELD_SINGLE_CURRENCY)
                or price_section.get(FIELD_CURRENCY)
                or price_section.get(FIELD_SINGLE_CURRENCY_CODE)
                or price_section.get(FIELD_CURRENCY_CODE)
            )
            if currency is not None:
                entry[PAYLOAD_DEVICE] = {
                    **device_meta,
                    FIELD_CURRENCY: currency,
                }

    def _finalize_guarded_device_enrichments(
        self,
        dev_id: str,
        entry: dict[str, Any],
        cycle: _GuardedUpdateCycle,
    ) -> None:
        """Queue slow enrichments and fill one-pack live fields."""
        devices_needing_enrichment_refresh = cycle.devices_needing_enrichment_refresh
        # Supplementary third-party cloud enrichments (Shelly Cloud, smart
        # plugs, meter heads). Their tokens rotate independently of the
        # SolarVault session; a JackeryAuthError here (e.g. Shelly "Token
        # expires", code=10402) must NOT propagate out of the update — doing
        # so flips last_update_success to False, which makes EVERY entity
        # (all buttons included) report unavailable and HA then refuses
        # button.press. The primary property/system/discovery fetches above
        # remain the sole auth authority that triggers reauth.

        # Socket/meter statistic panels remain slow read-only enrichments.
        # Shelly live power is deliberately absent: broker RPC callbacks
        # merge it immediately in ``async_handle_local_mqtt_message``.
        # The tracked slow-refresh worker below owns both enrichment
        # calls. Starting additional fire-and-forget tasks here mutated
        # ``entry`` after it had already been published, duplicated the
        # same cloud reads every fast poll and left shutdown with no task
        # handle to cancel or await.
        if self._device_enrichment_cache_stale(dev_id):
            devices_needing_enrichment_refresh.add(dev_id)
        # Single-pack systems may omit per-pack live telemetry. Only the
        # shared SOC and power fields can be inferred from the main unit.
        # Backfill the lone pack from those so its live sensors populate
        # instead of showing "unknown" (the lifetime/SN/firmware fields keep
        # their own subdevice values).
        packs = entry.get(PAYLOAD_BATTERY_PACKS)
        main_props = entry.get(PAYLOAD_PROPERTIES)
        if (
            isinstance(packs, list)
            and len(packs) == 1
            and isinstance(packs[0], dict)
            and isinstance(main_props, dict)
        ):
            pack = packs[0]
            for pack_field, prop_field in (
                (FIELD_BAT_SOC, FIELD_BAT_SOC),
                (FIELD_IN_PW, FIELD_BAT_IN_PW),
                (FIELD_OUT_PW, FIELD_BAT_OUT_PW),
            ):
                if (
                    pack.get(pack_field) is None
                    and main_props.get(prop_field) is not None
                ):
                    pack[pack_field] = main_props[prop_field]
        # PROTOCOL §7/§8.1: lifetime totals are never lowered; the current
        # year and the last published lifetime value are lower bounds.
        guard_lifetime_totals(
            entry,
            previous_statistic=((self.data or {}).get(dev_id) or {}).get(
                PAYLOAD_STATISTIC
            ),
        )
        # Calculated-savings sensors receive metadata but never overwrite
        # totalRevenue or compact daily KPIs.
        attach_calculated_savings_metadata(entry)

    def _finalize_guarded_device_activation(
        self,
        dev_id: str,
        entry: dict[str, Any],
        cycle: _GuardedUpdateCycle,
    ) -> None:
        """Synchronize activation repair state and commit one device entry."""
        result = cycle.result
        current_act_issue_ids = cycle.current_activation_issue_ids
        # Create or dismiss a repair issue based on the cloud-reported
        # activation flag. Treat activated=0 as a cloud data-quality signal,
        # not proof of local pairing state.
        device_data = entry.get(PAYLOAD_DEVICE) or {}
        act_issue_id = (
            f"{self.entry.entry_id}_{dev_id}_{REPAIR_ISSUE_DEVICE_NOT_ACTIVATED}"
        )
        for domain, existing_issue_id in tuple(ir.async_get(self.hass).issues):
            if (
                domain == DOMAIN
                and existing_issue_id.endswith(
                    f"_{REPAIR_ISSUE_DEVICE_NOT_ACTIVATED}",
                )
                and existing_issue_id not in current_act_issue_ids
            ):
                ir.async_delete_issue(self.hass, DOMAIN, existing_issue_id)
                self._activation_issue_active.discard(existing_issue_id)

        activated_flag_is_unconfirmed = device_data.get(
            "activated"
        ) == 0 and self._has_activation_contradicting_payload(entry)
        if device_data.get("activated") == 0 and not activated_flag_is_unconfirmed:
            if act_issue_id in self._activation_issue_active:
                result[dev_id] = entry
                return
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                act_issue_id,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=REPAIR_TRANSLATION_DEVICE_NOT_ACTIVATED,
                translation_placeholders={"device_id": dev_id},
                data={
                    "entry_id": self.entry.entry_id,
                    "device_id": dev_id,
                },
            )
            self._activation_issue_active.add(act_issue_id)
        else:
            ir.async_delete_issue(self.hass, DOMAIN, act_issue_id)
            self._activation_issue_active.discard(act_issue_id)
        result[dev_id] = entry

    async def _async_build_guarded_http_device(
        self,
        dev_id: str,
        idx: dict[str, Any],
        property_result: dict[str, Any] | BaseException,
        cycle: _GuardedUpdateCycle,
    ) -> None:
        """Build one device result from its authoritative property response."""
        sources = await self._async_prepare_guarded_device_sources(
            dev_id,
            idx,
            property_result,
            cycle,
        )
        if sources is None:
            return
        entry = await self._async_build_guarded_device_base_entry(
            dev_id,
            idx,
            sources,
            cycle,
        )
        await self._async_merge_guarded_device_system(
            dev_id,
            sources.system_id,
            entry,
            cycle,
        )
        self._finalize_guarded_device_enrichments(dev_id, entry, cycle)
        self._finalize_guarded_device_activation(dev_id, entry, cycle)

    async def _async_build_guarded_http_results(
        self,
        device_items: list[tuple[str, dict[str, Any]]],
        property_results: list[dict[str, Any] | BaseException],
        cycle: _GuardedUpdateCycle,
    ) -> None:
        """Build every device result from authoritative property responses."""
        results = await asyncio.gather(
            *(
                self._async_build_guarded_http_device(
                    dev_id,
                    idx,
                    property_result,
                    cycle,
                )
                for (dev_id, idx), property_result in zip(
                    device_items, property_results, strict=True
                )
            ),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def _async_create_guarded_update_cycle(
        self,
    ) -> tuple[
        _GuardedUpdateCycle,
        list[tuple[str, dict[str, Any]]],
        list[dict[str, Any] | BaseException],
    ]:
        """Create cycle state and fetch every primary property payload."""
        started = time.monotonic()
        today, allow_new_anchor = self._prepare_daily_cache_rollover()
        shelly_devices = await self._async_fetch_shelly_cloud_devices(stale_ok=True)
        shelly_cache = self._slow_cache.get("shelly_cloud", {})
        shelly_entry = shelly_cache.get("devices")
        shelly_stale = self._slow_cache_slot_refresh_due(
            shelly_cache,
            "devices",
            self._price_config_interval_sec,
            now=time.monotonic(),
        )
        shelly_generation = shelly_entry[0] if shelly_entry is not None else 0.0
        shelly_is_new = (
            shelly_entry is not None
            and shelly_generation > 0
            and shelly_generation > self._shelly_device_cache_seen
        )
        self._polling_diagnostics["last_schedule_decision"] = "started"
        self._polling_diagnostics["property_fetch_completed"] = False
        device_items = list(self._device_index.items())
        activation_issue_ids = {
            f"{self.entry.entry_id}_{device_id}_{REPAIR_ISSUE_DEVICE_NOT_ACTIVATED}"
            for device_id, _index in device_items
        }
        try:
            property_by_key = await self._async_http_calls({
                (device_id, "property"): partial(
                    self.api.async_get_device_property,
                    device_id,
                )
                for device_id, _index in device_items
            })
        except JackeryAuthError as err:
            _raise_config_entry_auth_failed(
                "Jackery credentials were rejected during property refresh",
                err,
            )
        property_results: list[dict[str, Any] | BaseException] = [
            cast(
                "dict[str, Any] | BaseException",
                property_by_key[device_id, "property"],
            )
            for device_id, _index in device_items
        ]
        cycle = _GuardedUpdateCycle(
            today=today,
            local_daily_allow_new_anchor=allow_new_anchor,
            started=started,
            shelly_cloud_devices=shelly_devices,
            shelly_cache_is_new=shelly_is_new,
            shelly_cache_stale=shelly_stale,
            shelly_cache_generation=shelly_generation,
            current_activation_issue_ids=activation_issue_ids,
        )
        return cycle, device_items, property_results

    async def _async_retry_guarded_invalid_devices(
        self,
        cycle: _GuardedUpdateCycle,
        *,
        retry: bool,
    ) -> dict[str, dict[str, Any]] | None:
        """Drop invalid discovery ids and retry the HTTP cycle once."""
        if cycle.shelly_cache_is_new:
            self._shelly_device_cache_seen = cycle.shelly_cache_generation
        if not retry or not cycle.invalid_device_ids:
            return None
        _LOGGER.info(
            "Jackery: dropping %d invalid device id(s) from discovery and retrying",
            len(cycle.invalid_device_ids),
        )
        for device_id in cycle.invalid_device_ids:
            self._device_index.pop(device_id, None)
        if not self._device_index:
            await self.async_discover()
        return await self._async_update_data_guarded(_retry_discovery_once=False)

    async def _async_refresh_device_enrichments(self, device_id: str) -> None:
        """Refresh supplementary device statistics outside the HTTP hot path."""
        data = self.data
        if not data or device_id not in data:
            return
        entry = dict(data[device_id])
        before = copy.deepcopy(entry)
        for enrich in (
            self._async_enrich_smart_plug_statistics,
            self._async_enrich_meter_head_statistics,
        ):
            try:
                await enrich(device_id, entry, stale_ok=False)
            except JackeryAuthError as err:
                _LOGGER.debug(
                    "Background enrichment %s auth-rejected for %s: %s",
                    enrich.__name__,
                    device_id,
                    exception_debug_message(err),
                )
            except (TimeoutError, JackeryError) as err:
                _LOGGER.debug(
                    "Background enrichment %s failed for %s: %s",
                    enrich.__name__,
                    device_id,
                    exception_debug_message(err),
                )
        data = self.data
        if entry == before or not data or device_id not in data:
            return
        new_data = dict(data)
        new_data[device_id] = {**new_data[device_id], **entry}
        self._push_partial_update(new_data)

    def _schedule_guarded_update_followups(
        self,
        cycle: _GuardedUpdateCycle,
    ) -> None:
        """Schedule all work that must not delay the HTTP-primary result."""
        if self._mqtt is not None and (
            self.api.mqtt_fingerprint != self._mqtt_mgr.fingerprint
            or not self._mqtt.is_connected
        ):
            self._schedule_background_once(
                "mqtt_ensure",
                self._async_ensure_mqtt,
                name=f"{DOMAIN}_mqtt_ensure",
            )
        self._schedule_shadow_fallback(cycle.result)
        # The statistics timer owns system/device period fetches and imports.
        # Property failures must not postpone their cadence or backfill.
        for device_id in cycle.devices_needing_enrichment_refresh:
            self._schedule_background_once(
                f"device_enrichment:{device_id}",
                partial(self._async_refresh_device_enrichments, device_id),
                name=f"{DOMAIN}_device_enrichment",
            )
        if cycle.shelly_cache_stale:
            self._schedule_background_once(
                "shelly_cloud_refresh",
                partial(self._async_fetch_shelly_cloud_devices, stale_ok=False),
                name=f"{DOMAIN}_shelly_cloud_refresh",
            )

    def _update_poll_overrun_diagnostics(
        self,
        *,
        completed: float,
        elapsed: float,
    ) -> None:
        """Update one polling-overrun incident and its transition logs."""
        diagnostics = self._polling_diagnostics
        interval_sec = self._configured_update_interval.total_seconds()
        overrun_sec = max(0.0, elapsed - interval_sec)
        overrun_active = overrun_sec > _POLL_OVERRUN_WARNING_SEC
        previous_active = bool(diagnostics["overrun_active"])
        now_iso = dt_util.utcnow().isoformat()
        diagnostics["last_cycle_elapsed_sec"] = round(elapsed, 3)
        diagnostics["current_overrun_sec"] = round(overrun_sec, 3)
        if overrun_active:
            diagnostics["last_overrun_sec"] = round(overrun_sec, 3)
            diagnostics["last_overrun_at"] = now_iso
            diagnostics["max_overrun_sec"] = round(
                max(float(diagnostics["max_overrun_sec"]), overrun_sec),
                3,
            )
            if previous_active:
                diagnostics["incident_max_overrun_sec"] = round(
                    max(
                        float(diagnostics.get("incident_max_overrun_sec", 0.0)),
                        overrun_sec,
                    ),
                    3,
                )
            else:
                diagnostics["overrun_incident_count"] = (
                    safe_int(diagnostics["overrun_incident_count"]) or 0
                ) + 1
                diagnostics["overrun_started_at"] = now_iso
                diagnostics["incident_max_overrun_sec"] = round(overrun_sec, 3)
                self._polling_overrun_started_monotonic = completed
                _LOGGER.warning(
                    "Jackery polling cycle overran interval: %.2fs > %.2fs "
                    "(over by %.2fs)",
                    elapsed,
                    interval_sec,
                    overrun_sec,
                )
        elif previous_active:
            started = self._polling_overrun_started_monotonic
            recovery_duration = (
                max(0.0, completed - started) if started is not None else 0.0
            )
            diagnostics["last_recovered_at"] = now_iso
            diagnostics["last_recovery_duration_sec"] = round(
                recovery_duration,
                3,
            )
            _LOGGER.info(
                "Jackery polling recovered after %.2fs; maximum interval overrun "
                "during the incident was %.2fs",
                recovery_duration,
                float(diagnostics.get("incident_max_overrun_sec", 0.0)),
            )
            self._polling_overrun_started_monotonic = None
        diagnostics["overrun_active"] = overrun_active

    def _finalize_guarded_poll_cycle(self, cycle: _GuardedUpdateCycle) -> None:
        """Record cycle completion and schedule non-blocking persistence."""
        completed = time.monotonic()
        self._last_http_cycle_completed_monotonic = completed
        if cycle.property_fetch_completed:
            self._last_http_refresh_completed_monotonic = completed
        self._polling_diagnostics["property_fetch_completed"] = (
            cycle.property_fetch_completed
        )
        self._polling_diagnostics["last_status"] = (
            "success" if cycle.result else "empty"
        )
        self._update_poll_overrun_diagnostics(
            completed=completed,
            elapsed=completed - cycle.started,
        )
        self._schedule_background_once(
            "mqtt_persist",
            self._async_persist_mqtt_session_if_changed,
            name=f"{DOMAIN}_mqtt_persist",
        )
        self._schedule_background_once(
            "daily_persist",
            self._async_persist_local_daily_snapshots_if_changed,
            name=f"{DOMAIN}_daily_persist",
        )

    async def _async_update_data_guarded(
        self,
        _retry_discovery_once: bool = True,
    ) -> dict[str, dict[str, Any]]:
        """Run one HTTP-primary update and reconcile supplementary snapshots."""
        await self._async_prepare_guarded_http_update()
        (
            cycle,
            device_items,
            property_results,
        ) = await self._async_create_guarded_update_cycle()
        await self._async_build_guarded_http_results(
            device_items,
            property_results,
            cycle,
        )
        retried = await self._async_retry_guarded_invalid_devices(
            cycle,
            retry=_retry_discovery_once,
        )
        if retried is not None:
            return retried
        if not cycle.result and cycle.first_property_failure is not None:
            failed_device_id, property_error = cycle.first_property_failure
            msg = f"property fetch failed for {failed_device_id}: {property_error}"
            raise UpdateFailed(msg) from property_error
        self._schedule_guarded_update_followups(cycle)
        self._finalize_guarded_poll_cycle(cycle)
        return cycle.result

    # ------------------------------------------------------------------
    # Background slow-metric refresh
    # ------------------------------------------------------------------

    def _launch_background_slow_refresh(
        self,
        system_ids: set[str],
        get_with_ttl: Callable[..., Awaitable[_CachePayload]],
        *,
        device_refreshers: list[Callable[[], Awaitable[_CachePayload]]] | None = None,
    ) -> None:
        """Fire-and-forget background refresh for stale slow-metric caches.

        The main coordinator update uses ``stale_ok=True`` to avoid blocking
        on 17+ parallel cloud HTTP requests (pv_trends, home_trends, etc.)
        that may each take up to 15 s.  When the TTL has expired, this
        method launches a non-blocking background task that fetches fresh
        data into the shared caches. The next regular coordinator poll consumes
        those caches, preserving the configured HTTP cadence.

        ``device_refreshers`` carries one zero-arg coroutine factory per
        device whose per-device slow cache (deviceStatistic, period stats,
        OTA, packs, today energy, year backfill) went stale this cycle. They
        run non-stale here so the deferred device extras still refresh off the
        critical path.
        """
        if self._shutdown_started:
            return
        # Keep any in-flight background refresh running. Cancelling it on every
        # fast poll can keep slow Stats/Trends caches permanently stale when a
        # refresh takes longer than one coordinator interval.
        if (
            self._slow_metrics_bg_task is not None
            and not self._slow_metrics_bg_task.done()
        ):
            return

        sys_ids = set(system_ids)
        dev_refreshers = list(device_refreshers or ())

        async def _background_refresh() -> None:
            """Fetch slow metrics for each system_id without stale_ok."""
            _LOGGER.debug(
                "Jackery: background slow-metric refresh for %d system(s) / "
                "%d device(s)",
                len(sys_ids),
                len(dev_refreshers),
            )
            started_monotonic = time.monotonic()

            async def _refresh_device(
                refresh_device: Callable[[], Awaitable[_CachePayload]],
            ) -> _CachePayload:
                return await refresh_device()

            async def _refresh_devices() -> None:
                results = await asyncio.gather(
                    *(_refresh_device(refresh) for refresh in dev_refreshers),
                    return_exceptions=True,
                )
                for result in results:
                    if isinstance(result, BaseException):
                        raise result

            async def _fetch_system_refresh(sid: str) -> None:
                """Fetch all slow metrics for a single system.

                The shared semaphore bounds each request.
                """
                # Run all system-level slow metric fetches concurrently,
                # bounded by the shared semaphore.
                await asyncio.gather(
                    get_with_ttl(
                        sid,
                        PAYLOAD_STATISTIC,
                        self._slow_metrics_interval_sec,
                        self.api.async_get_system_statistic,
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_ALARM,
                        self._slow_metrics_interval_sec,
                        self.api.async_get_alarm,
                        None,
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_PV_TRENDS,
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_pv_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_DAY),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_PV_TRENDS,
                            DATE_TYPE_WEEK,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_pv_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_WEEK),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_PV_TRENDS,
                            DATE_TYPE_MONTH,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_pv_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_MONTH),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_PV_TRENDS,
                            DATE_TYPE_YEAR,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_pv_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_YEAR),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_HOME_TRENDS,
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_home_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_DAY),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_HOME_TRENDS,
                            DATE_TYPE_WEEK,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_home_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_WEEK),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_HOME_TRENDS,
                            DATE_TYPE_MONTH,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_home_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_MONTH),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_HOME_TRENDS,
                            DATE_TYPE_YEAR,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_home_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_YEAR),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_BATTERY_TRENDS,
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_battery_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_DAY),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_BATTERY_TRENDS,
                            DATE_TYPE_WEEK,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_battery_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_WEEK),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_BATTERY_TRENDS,
                            DATE_TYPE_MONTH,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_battery_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_MONTH),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        self._app_period_section(
                            APP_SECTION_BATTERY_TRENDS,
                            DATE_TYPE_YEAR,
                        ),
                        self._slow_metrics_interval_sec,
                        lambda s: self.api.async_get_battery_trends(
                            s,
                            **self._trend_query_kwargs(DATE_TYPE_YEAR),
                        ),
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_DYNAMIC_PRICE,
                        self._price_config_interval_sec,
                        self.api.async_get_dynamic_price,
                        {},
                        backoff_key=f"dynamic_price:{sid}",
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_PRICE,
                        self._price_config_interval_sec,
                        self.api.async_get_power_price,
                        {},
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_PRICE_SOURCES,
                        self._price_config_interval_sec,
                        self.api.async_get_price_sources,
                        [],
                    ),
                    get_with_ttl(
                        sid,
                        PAYLOAD_PRICE_HISTORY_CONFIG,
                        self._price_config_interval_sec,
                        self.api.async_get_price_history_config,
                        {},
                    ),
                    return_exceptions=True,
                )

            try:  # ruff: ignore[too-many-statements-in-try-clause]  # Own the complete cancellation-safe refresh task group.
                # Each HTTP request already has its own bounded client timeout.
                # A second timeout around the complete queue aborted valid
                # period/backfill work solely because many independent bounded
                # requests collectively exceeded one wall-clock deadline.
                device_task = (
                    asyncio.create_task(_refresh_devices()) if dev_refreshers else None
                )
                try:
                    # Run system refreshes in parallel to avoid sequential timeout
                    # (52s > 15s cycle overrun). Each system's internal fetches
                    # are already parallel via asyncio.gather.
                    await asyncio.gather(
                        *(_fetch_system_refresh(sid) for sid in sys_ids),
                        return_exceptions=False,
                    )
                    if device_task is not None:
                        await device_task
                finally:
                    if device_task is not None:
                        if not device_task.done():
                            device_task.cancel()
                        await asyncio.gather(device_task, return_exceptions=True)
            except asyncio.CancelledError:
                # Shutdown awaits this task under suppress(CancelledError);
                # re-raise so cancellation cannot leave its HTTP work running.
                _LOGGER.debug("Jackery: background slow-metric refresh cancelled")
                raise
            except BACKGROUND_TASK_ERRORS as err:
                _LOGGER.debug("Jackery: background slow-metric refresh failed: %s", err)
            # Publish successful slots even when an independent supplement failed.
            slow_cache = getattr(self, "_slow_cache", None)
            if slow_cache is None:
                slow_cache = self._slow_cache = {}
            periodic_cache_advanced = any(
                is_periodic_section(cache_key)
                and (safe_float(cache_entry[0]) or 0.0) >= started_monotonic
                for cache in slow_cache.values()
                for cache_key, cache_entry in cache.items()
            )
            if periodic_cache_advanced:
                self._publish_cached_http_statistics(started_monotonic)
                self._last_stat_import_monotonic = float("-inf")
                self._schedule_statistics_import(self.data or {})
            # The scheduled HTTP poll remains the sole driver of property requests.
            _LOGGER.debug(
                "Jackery: background slow-metric refresh finished in "
                "%.1fs; periodic cache advanced=%s",
                time.monotonic() - started_monotonic,
                periodic_cache_advanced,
            )

        self._slow_metrics_bg_task = self._create_entry_background_task(
            _background_refresh(),
            name=f"jackery_slow_metrics_bg_{id(self)}",
        )

    def _publish_cached_http_statistics(self, refreshed_after: float) -> None:
        """Publish newly fetched period sections without a property request."""
        updates: dict[str, dict[str, Any]] = {}
        for device_id, current in (self.data or {}).items():
            index = self._device_index.get(device_id) or {}
            system_id = index.get(FIELD_SYSTEM_ID)
            sources = (
                self._slow_cache.get(str(system_id), {}),
                self._slow_cache.get(f"dev:{device_id}", {}),
            )
            sections: dict[str, Any] = {}
            for cache in sources:
                for key, (fetched_at, value) in cache.items():
                    if (
                        (is_periodic_section(key) or key == APP_SECTION_TODAY_ENERGY)
                        and fetched_at >= refreshed_after
                        and isinstance(value, dict)
                        and value
                    ):
                        sections[key] = copy.deepcopy(value)
            if sections:
                candidate = copy.deepcopy(current)
                candidate.update(sections)
                self._reconcile_compact_today_energy(
                    candidate, today=self._local_today()
                )
                today_energy = candidate.get(APP_SECTION_TODAY_ENERGY)
                if isinstance(today_energy, dict):
                    sections[APP_SECTION_TODAY_ENERGY] = today_energy
                updates[device_id] = sections
        if updates:
            self._push_partial_update(updates, source=TransportSource.HTTP)

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def mqtt_diagnostics_snapshot(self) -> dict[str, Any]:
        """Return the MQTT client diagnostics block for the diagnostics export."""
        if self._mqtt is None:
            return {"enabled": False}
        diag = dict(self._mqtt.diagnostics_snapshot())
        diag["enabled"] = True
        diag["credential_mac_id_source"] = self.api.mqtt_mac_id_source
        # Key comes from ``MQTT_SESSION_MAC_ID`` so the mandatory diagnostics
        # boundary redacts it via ``REDACT_KEYS``.
        diag[MQTT_SESSION_MAC_ID] = self.api.mqtt_mac_id
        diag["slow_metrics_interval_seconds"] = self._slow_metrics_interval_sec
        diag["price_interval_seconds"] = self._price_config_interval_sec
        diag["subdevice_query_interval_seconds"] = self._subdevice_query_interval_sec
        diag["coordinator_polling_seconds"] = safe_int(
            self._configured_update_interval.total_seconds(),
        )
        diag["tls_certificate_verification"] = "enabled"
        diag["tls_insecure_warning"] = None
        diag["app_conflict_pause_cycles"] = self._mqtt_mgr.app_conflict_pause_cycles
        now_mono = time.monotonic()
        push_ts = self._last_property_push_monotonic
        last_property_push_age: float | None = (
            None if push_ts == float("-inf") else max(0.0, now_mono - push_ts)
        )
        http_ts = self._last_http_refresh_completed_monotonic
        last_http_property_age: float | None = (
            None if http_ts == float("-inf") else max(0.0, now_mono - http_ts)
        )
        diag["last_property_push_age_seconds"] = (
            None if last_property_push_age is None else round(last_property_push_age, 3)
        )
        diag["last_http_property_age_seconds"] = (
            None if last_http_property_age is None else round(last_http_property_age, 3)
        )
        diag["property_push_live_threshold_seconds"] = MQTT_LIVE_THRESHOLD_SEC
        active_endpoint_backoff_count = self._endpoint_backoff_active_count(now_mono)
        diag["active_endpoint_backoff_count"] = active_endpoint_backoff_count
        pause_remaining = safe_int(self._mqtt_mgr.paused_until_monotonic - now_mono)
        diag["app_conflict_pause_remaining_seconds"] = max(0, pause_remaining or 0)
        diag["connect_backoff_remaining_seconds"] = (
            self._mqtt_connect_backoff_remaining()
        )
        diag["connect_backoff_signature"] = self._mqtt_mgr.backoff_signature
        diag["birth_snapshot_pending"] = self._mqtt_birth_snapshot_pending
        diag["session_action_ids_seen"] = sorted({
            action_id for _device_id, action_id in self._mqtt_session_actions_seen
        })
        diag["session_action_device_pairs_seen"] = len(
            self._mqtt_session_actions_seen,
        )
        diag["independent_publish_failures"] = [
            {"action_id": action_id, "cmd": cmd, "error": error}
            for (_device_id, action_id, cmd), error in sorted(
                self._cloud_mqtt_command_failures.items(),
            )
        ]
        return diag

    def app_chart_import_diagnostics(self) -> dict[str, Any]:  # ruff: ignore[too-many-locals]  # Expose each import stage explicitly.
        """Return current app-chart import coverage for diagnostics.

        This makes the day-to-hourly backfill routing explicit: every metric in
        ``APP_CHART_STAT_METRICS`` is evaluated against its documented day
        source candidates, not just PV.
        """
        now = self._local_now()
        devices: dict[str, Any] = {}
        for index, device_id in enumerate(sorted(self.data or {}), start=1):
            payload = (self.data or {}).get(device_id) or {}
            metric_rows: dict[str, Any] = {}
            for section_prefix, stat_key, metric_key, label in APP_CHART_STAT_METRICS:
                candidate_rows: list[dict[str, Any]] = []
                point_count = 0
                hour_section = self._app_period_section(section_prefix, DATE_TYPE_HOUR)
                hour_endpoint = {
                    "section": hour_section,
                    "queried": False,
                    "disabled_reason": "unsupported_app_2_1_1_date_type",
                    "replacement": "day_curve_to_day_hourly_recorder_buckets",
                }
                for section, source_stat_key in self._day_chart_source_candidates(
                    section_prefix,
                    stat_key,
                    metric_key,
                ):
                    source = payload.get(section)
                    if not isinstance(source, dict):
                        candidate_rows.append({
                            "section": section,
                            "stat_key": source_stat_key,
                            "present": False,
                            "point_count": 0,
                            "source_mode": "missing",
                        })
                        continue
                    points = day_power_energy_points(
                        source,
                        section,
                        source_stat_key,
                        bucket_minutes=60,
                        today=now.date(),
                        now=now,
                    )
                    series_key = day_power_series_key(
                        source,
                        section,
                        source_stat_key,
                    )
                    series = source.get(series_key) if series_key is not None else None
                    numeric_samples: list[float] = []
                    if isinstance(series, list):
                        numeric_samples = [
                            sample
                            for raw in series
                            if (sample := safe_float(raw)) is not None
                        ]
                    scalar_total = effective_period_total_value(
                        source,
                        section,
                        source_stat_key,
                    )
                    scalar_total_present = scalar_total is not None
                    source_mode = "unavailable"
                    if points:
                        source_mode = "chart_series"
                        if scalar_total_present and not any(
                            abs(sample) > 0 for sample in numeric_samples
                        ):
                            source_mode = "scalar_total"
                    candidate_rows.append({
                        "section": section,
                        "stat_key": source_stat_key,
                        "present": True,
                        "unit": str(source.get("unit") or ""),
                        "series_key": series_key or "",
                        "scalar_total": scalar_total,
                        "scalar_total_present": scalar_total_present,
                        "source_mode": source_mode,
                        "point_count": len(points),
                    })
                    point_count = max(point_count, len(points))
                metric_rows[metric_key] = {
                    "label": label,
                    "day_hourly_point_count": point_count,
                    "native_hour_endpoint": hour_endpoint,
                    "candidates": candidate_rows,
                }
            devices[f"device_{index}"] = metric_rows
        return {
            "target": "sensor_statistics_gap_fill",
            "bucket_label": APP_DAY_CHART_BUCKET_LABEL,
            "devices": devices,
            "discarded_scalar_without_series": self._discarded_scalar_without_series(
                devices,
            ),
        }

    @staticmethod
    def _discarded_scalar_without_series(
        devices: dict[str, Any],
    ) -> dict[str, Any]:
        """Report real scalars the recorder never receives, for diagnosability.

        Distinguishes "the cloud delivered nothing" from "the integration
        discarded a real value". A zero scalar without a curve is a cloud
        zero-shell (see ``test_empty_ct_period_zero_shell_is_not_energy_data``)
        and carries no information, so it is not reported. A NON-zero scalar
        without a curve is a real value the recorder never receives because a
        scalar cannot establish when the energy occurred (see the
        ``day_power_energy_points`` docstring). Those are surfaced so a user can
        tell the two apart without reading the candidate matrix.
        """
        discarded: list[dict[str, Any]] = []
        for device_key, metric_rows in devices.items():
            for metric_name, metric_row in metric_rows.items():
                for candidate in metric_row.get("candidates", []):
                    if candidate.get("point_count"):
                        continue
                    raw_scalar = safe_float(candidate.get("scalar_total"))
                    if not raw_scalar:
                        continue
                    discarded.append({
                        "device": device_key,
                        "metric": metric_name,
                        "section": candidate.get("section"),
                        "stat_key": candidate.get("stat_key"),
                        "unit": candidate.get("unit"),
                        "series_key": candidate.get("series_key"),
                        "scalar_total": raw_scalar,
                    })
        return {
            "count": len(discarded),
            "reason": "scalar_present_but_no_curve_establishes_no_bucket_time",
            "entries": discarded,
        }

    @staticmethod
    def _with_discovery_source_marker(
        record: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Return discovery record with an explicit system-list/legacy source."""
        normalized = dict(record)
        system_meta = dict(normalized.get(PAYLOAD_SYSTEM_META) or {})
        device_meta = dict(normalized.get(PAYLOAD_DEVICE_META) or {})
        if PAYLOAD_DISCOVERY_SOURCE not in device_meta:
            system_id = normalized.get(FIELD_SYSTEM_ID)
            device_meta[PAYLOAD_DISCOVERY_SOURCE] = (
                DISCOVERY_SOURCE_SYSTEM_LIST
                if system_meta or system_id
                else DISCOVERY_SOURCE_LEGACY_BIND_LIST
            )
        normalized[PAYLOAD_SYSTEM_META] = system_meta
        normalized[PAYLOAD_DEVICE_META] = device_meta
        return normalized

    async def async_load_cached_discovery(self, reason: str) -> bool:
        """Use cached discovery metadata when Jackery cloud is unavailable."""
        try:
            cached = await async_load_discovery_cache(self.hass, self.entry.entry_id)
        except STORAGE_ERRORS as err:
            _LOGGER.debug("Jackery discovery cache load failed: %s", err)
            return False
        if not cached:
            return False
        self._device_index = {
            str(device_id): self._with_discovery_source_marker(record)
            for device_id, record in cached.items()
            if isinstance(record, Mapping)
        }
        if not self._device_index:
            return False
        self._discovery_source = "cache"
        self._last_discovery_refresh_monotonic = time.monotonic()
        log = _LOGGER.debug if reason == "startup cache bootstrap" else _LOGGER.warning
        log(
            "Jackery cached discovery loaded (%s) for local BLE startup; "
            "HTTP login/cache remains the primary path",
            reason,
        )
        return True

    async def _async_save_discovery_cache(self) -> None:
        """Persist discovery metadata needed for BLE during cloud outages."""
        try:
            await async_save_discovery_cache(
                self.hass,
                self.entry.entry_id,
                self._device_index,
            )
        except STORAGE_ERRORS as err:
            _LOGGER.debug("Jackery discovery cache save failed: %s", err)

    def is_device_locally_reachable(self, device_id: str) -> bool:
        """Return whether an already-loaded local transport sees the device.

        A recently accepted local-MQTT frame also proves local reachability for
        that device. Otherwise this uses the already-loaded HA-core helper
        ``bluetooth.async_address_present`` documented at
        https://developers.home-assistant.io/docs/core/bluetooth/api so that a
        Jackery-cloud outage (which sets ``onlineStatus`` / ``onlineState`` to 0
        on the device payloads) does not falsely mark entities as unavailable
        while the device is still broadcasting on BLE and the listener owns a
        live GATT session. This method never imports or starts the optional
        Bluetooth integration, so Bluetooth dependencies cannot block HTTP.

        For sub-devices (battery packs, CT meters) the parent device_id is
        used — battery packs and CT meters do not advertise on their own MAC,
        they live behind the SolarVault host's BLE radio. Sensor classes that
        wrap a sub-device already set ``self._device_id`` to the parent's
        Jackery device id, so this method does not need an extra mapping pass.
        """
        last_local_mqtt = self._local_mqtt_last_device_message_monotonic.get(device_id)
        if (
            last_local_mqtt is not None
            and time.monotonic() - last_local_mqtt <= MQTT_LIVE_THRESHOLD_SEC
        ):
            return True
        address = self._ble_address_for_device(device_id)
        if not address:
            return False
        bluetooth_module = sys.modules.get("homeassistant.components.bluetooth")
        async_address_present = getattr(
            bluetooth_module,
            "async_address_present",
            None,
        )
        if not callable(async_address_present):
            return False
        return bool(
            async_address_present(self.hass, address, connectable=True),
        )

    def _command_source_available(self, device_id: str, source: str) -> bool:
        """Return whether one configured supervisor can execute a command."""
        if getattr(self, "_shutdown_started", False):
            return False
        if source == "http":
            return self.api is not None
        if source == "cloud_mqtt":
            if self._mqtt is not None and self._mqtt.is_connected:
                return True
            cached_credentials = getattr(
                self.api,
                "get_cached_mqtt_credentials",
                None,
            )
            return callable(cached_credentials) and cached_credentials() is not None
        if source == "ble":
            return (
                self._ble_listener is not None
                and self._ble_writes_enabled()
                and bool(
                    self.device_bluetooth_key(device_id)
                    or self._ble_address_for_device(device_id)
                )
            )
        # App 2.4.0 contains no Local-MQTT command publisher.
        return False

    # Explicit transport exits keep diagnostic visibility rules auditable.
    def _data_source_supervisor_available(
        self,
        source: str,
    ) -> bool:
        """Return whether a read transport is configured for diagnostics.

        Transport-health entities must remain visible while a configured client is
        disconnected or has not received its first frame; otherwise the diagnostic
        needed to explain that failure disappears with the failed transport.
        """
        available = False
        if self._shutdown_started:
            return available
        if source == "http":
            available = self.api is not None
        elif source == "cloud_mqtt":
            if self._mqtt is not None:
                available = True
            else:
                cached_credentials = getattr(
                    self.api,
                    "get_cached_mqtt_credentials",
                    None,
                )
                available = (
                    callable(cached_credentials) and cached_credentials() is not None
                )
        elif source == "ble":
            available = config_entry_bool_option(
                self.entry,
                CONF_ENABLE_BLE_TRANSPORT,
                DEFAULT_ENABLE_BLE_TRANSPORT,
            )
        elif source == "local_mqtt":
            available = local_mqtt_opt_in(self.entry)
        return available

    def is_entity_source_available(
        self,
        device_id: str,
        *,
        data_sources: tuple[str, ...],
        command_sources: tuple[str, ...] = (),
        fields: tuple[str, ...] = (),
        supervisor_only: bool = False,
    ) -> bool:
        """Return source-specific availability for one entity.

        Writable entities follow executable supervisor state. Read-only entities
        use aggregate device reachability so one independent transport cannot
        make data from another transport unavailable.
        """
        del fields
        if command_sources:
            return any(
                self._command_source_available(device_id, source)
                for source in command_sources
            )
        if supervisor_only:
            return any(
                self._data_source_supervisor_available(source)
                for source in data_sources
            )

        return bool(data_sources) and self.is_device_reachable(device_id)

    def is_device_reachable(self, device_id: str) -> bool:
        """Keep a known device available while its last snapshot is usable.

        One failed or delayed connection must not invalidate values already
        supplied by HTTP, cloud MQTT, local MQTT, or BLE. Entity values become
        unavailable only when the device is absent from coordinator data or the
        coordinator is shutting down; transport health remains visible through
        its dedicated diagnostic entities.
        """
        if self._shutdown_started:
            return False
        if device_id in (self.data or {}):
            return True
        return bool(self.is_device_locally_reachable(device_id))

    def mark_mqtt_session_cache_loaded(
        self,
        persisted: Mapping[str, str] | None,
    ) -> bool:
        """Record Layer-5 cache reconciliation and queue tracked persistence.

        Returns:
            True when this coordinator still owns the config entry and persistence
            was enabled; False after unload or runtime replacement.
        """
        if (
            self._shutdown_started
            or getattr(self.entry, "runtime_data", None) is not self
        ):
            return False
        self._persisted_mqtt_session = cast(
            "MqttSessionSnapshot | None",
            persisted,
        )
        self._mqtt_session_cache_loaded = True
        self._schedule_background_once(
            "mqtt_persist",
            self._async_persist_mqtt_session_if_changed,
            name=f"{DOMAIN}_mqtt_persist",
        )
        return True

    async def _async_persist_mqtt_session_if_changed(self) -> None:
        """Persist and hand off a newly rotated HTTP MQTT session.

        ``mqttPassWord`` is returned by the authoritative HTTP login and can
        change on any later re-login.  Persisting that new seed is not enough
        for an already running Cloud-MQTT client: it must be restarted with the
        freshly derived credentials or its reconnect loop keeps presenting the
        obsolete password.  The handoff stays inside this background
        persistence path so HTTP polling never waits for broker connectivity.
        """
        if (
            not self._mqtt_session_cache_loaded
            or self._shutdown_started
            or getattr(self.entry, "runtime_data", None) is not self
        ):
            return
        snapshot = self.api.mqtt_session_snapshot()
        if snapshot is None or snapshot == self._persisted_mqtt_session:
            return
        try:
            await async_save_mqtt_session(self.hass, self.entry.entry_id, snapshot)
        except STORAGE_ERRORS as err:
            _LOGGER.debug("Jackery MQTT session cache save failed: %s", err)
            return
        self._persisted_mqtt_session = snapshot
        mqtt = self._mqtt
        if mqtt is None or not mqtt.is_started:
            return
        try:
            await self._async_ensure_mqtt(force=True, wait_connected=False)
        except asyncio.CancelledError:
            raise
        except RuntimeError as err:
            _LOGGER.debug(
                "Jackery MQTT credential handoff did not complete; the "
                "independent MQTT lifecycle will retry: %s",
                err,
            )

    async def async_persist_http_mqtt_session(self) -> None:
        """Persist credentials produced by the authoritative HTTP login."""
        await self._async_persist_mqtt_session_if_changed()

    async def async_load_local_daily_snapshots(self) -> bool:
        """Restore midnight-anchor snapshots for the daily-energy deltas.

        Loaded before the first HTTP refresh. Persistence remains disabled until
        this read succeeds so a cold-start refresh cannot erase the stored
        same-day anchors.

        Returns:
            True after a valid storage read was reconciled, otherwise False.
        """
        starting_signature = self._local_daily_signature(self._local_daily_snapshots)
        try:
            cached = await async_load_daily_cache(self.hass, self.entry.entry_id)
        except STORAGE_ERRORS as err:
            _LOGGER.debug("Jackery local daily cache load failed: %s", err)
            return False
        if (
            self._shutdown_started
            or getattr(self.entry, "runtime_data", None) is not self
        ):
            return False
        cached_snapshots = {
            str(device_id): dict(snapshot)
            for device_id, snapshot in cached.items()
            if isinstance(snapshot, dict)
        }
        cached_signature = self._local_daily_signature(cached_snapshots)
        if (
            self._local_daily_signature(self._local_daily_snapshots)
            != starting_signature
        ):
            reconciled = dict(cached_snapshots)
            for device_id, current_snapshot in self._local_daily_snapshots.items():
                current_day = current_snapshot.get("day")
                current_values = current_snapshot.get("values")
                if not isinstance(current_day, str) or not isinstance(
                    current_values,
                    dict,
                ):
                    continue
                try:
                    snapshot_date = date.fromisoformat(current_day)
                except ValueError:
                    continue
                normalized_values: dict[str, int | float | None] = {}
                for metric, value in current_values.items():
                    if not isinstance(metric, str) or value is None:
                        continue
                    try:
                        normalized_values[metric] = int(value)
                    except (TypeError, ValueError):  # fmt: skip
                        continue
                normalized_device_id = str(device_id)
                reconciled_snapshot = refresh_snapshot(
                    reconciled.get(normalized_device_id),
                    today=snapshot_date,
                    current_values=normalized_values,
                    baseline_covers_full_day=False,
                )
                self._migrate_legacy_ct_daily_snapshot(
                    reconciled_snapshot,
                    normalized_values,
                )
                reconciled[normalized_device_id] = reconciled_snapshot
            self._local_daily_snapshots = reconciled
        else:
            self._local_daily_snapshots = cached_snapshots
        self._persisted_local_daily_signature = cached_signature
        self._local_daily_cache_loaded = True
        self._schedule_background_once(
            "daily_persist",
            self._async_persist_local_daily_snapshots_if_changed,
            name=f"{DOMAIN}_daily_persist",
        )
        return True

    @staticmethod
    def _local_daily_signature(
        snapshots: Mapping[str, dict[str, Any]],
    ) -> str:
        """Return a stable string signature for the snapshot map."""
        return local_daily_signature(snapshots)

    @staticmethod
    def _local_daily_counter_properties(
        properties: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Return main properties supplemented by live CT lifetime counters."""
        combined = dict(properties)
        ct_meter = payload.get(PAYLOAD_CT_METER)
        if not isinstance(ct_meter, Mapping):
            return combined
        for metric in (
            FIELD_CT_TOTAL_PHASE_ENERGY,
            FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
        ):
            value = ct_meter.get(metric)
            if value is not None:
                combined[metric] = value
        return combined

    @staticmethod
    def _migrate_legacy_ct_daily_snapshot(
        snapshot: dict[str, Any],
        current_values: Mapping[str, int | float | None],
    ) -> None:
        """Migrate same-day CT anchors persisted in legacy deciWh units."""
        values = snapshot.get("values")
        if not isinstance(values, dict):
            return
        for metric in (
            FIELD_CT_TOTAL_PHASE_ENERGY,
            FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
        ):
            anchor = safe_float(values.get(metric))
            current = safe_float(current_values.get(metric))
            if (
                anchor is None
                or current is None
                or anchor < _EPOCH_MILLISECONDS_THRESHOLD
            ):
                continue
            scaled_anchor = int(anchor * 10)
            if current < scaled_anchor or current - scaled_anchor > max(
                10_000, int(anchor)
            ):
                continue
            values[metric] = scaled_anchor

    def _refresh_local_daily_for_device(
        self,
        device_id: str,
        properties: Mapping[str, Any],
        *,
        today: date,
        allow_new_anchor_delta: bool,
    ) -> dict[str, int]:
        """Update the midnight snapshot and return today's energy deltas.

        ``properties`` is the merged ``PAYLOAD_PROPERTIES`` dict produced by
        the regular update cycle. Returns raw same-day counter deltas for the
        documented :data:`LOCAL_DAILY_LIFETIME_METRICS`. Jackery main-device
        values use 0.01 kWh units; CT values remain Wh. Missing counters are
        skipped. A new anchor is only trusted during an observed coordinator
        day rollover; cold-start anchors stay silent so a mid-day restart
        cannot create artificial 0 kWh daily values.
        """
        current_values: dict[str, int | float | None] = {
            metric: properties.get(metric) for metric in LOCAL_DAILY_LIFETIME_METRICS
        }
        previous_snapshot = self._local_daily_snapshots.get(device_id)
        previous_same_day = (
            isinstance(previous_snapshot, dict)
            and previous_snapshot.get("day") == today.isoformat()
        )
        snapshot = refresh_snapshot(
            previous_snapshot,
            today=today,
            current_values=current_values,
            baseline_covers_full_day=allow_new_anchor_delta,
        )
        if previous_same_day:
            self._migrate_legacy_ct_daily_snapshot(snapshot, current_values)
        self._local_daily_snapshots[device_id] = snapshot
        if not previous_same_day and not allow_new_anchor_delta:
            # A cold start cannot reconstruct energy consumed before this first
            # observation, so expose no artificial 0 kWh value yet. The current
            # lifetime counters still have to become the same-day anchor;
            # otherwise every later poll also looks like a cold start and the
            # Store remains empty forever.
            return {}
        delta_snapshot = snapshot
        deltas: dict[str, int] = {}
        for metric in LOCAL_DAILY_LIFETIME_METRICS:
            delta = daily_delta(
                delta_snapshot,
                metric,
                properties.get(metric),
                today=today,
            )
            if delta is None:
                continue
            deltas[metric] = delta
        return deltas

    def local_daily_energy_kwh(
        self,
        device_id: str,
        metric_key: str,
    ) -> float | None:
        """Return today's local energy delta for a device + metric, in kWh.

        ``coordinator.data[device_id][PAYLOAD_LOCAL_DAILY_ENERGY]`` stores raw
        counter deltas. Jackery main-device counters use 0.01 kWh units; the
        two CT counters use Wh. Sensors that prefer a cloud day total can fall
        back to this normalized value when the cloud response is stale or
        missing. Returns ``None`` when no usable delta exists.
        """
        payload = (self.data or {}).get(device_id) or {}
        section = payload.get(PAYLOAD_LOCAL_DAILY_ENERGY)
        if not isinstance(section, dict):
            return None
        value = section.get(metric_key)
        if value is None:
            return None
        try:
            divisor = (
                CT_LIVE_ENERGY_UNITS_PER_KWH
                if metric_key
                in {
                    FIELD_CT_TOTAL_PHASE_ENERGY,
                    FIELD_CT_TOTAL_NEGATIVE_PHASE_ENERGY,
                }
                else JACKERY_LIVE_ENERGY_UNITS_PER_KWH
            )
            return round(float(value) / divisor, 5)
        except (TypeError, ValueError):  # fmt: skip
            return None

    @callback
    def local_period_energy_kwh(
        self,
        device_id: str,
        metric_key: str,
        *,
        period: str,
        today: date,
    ) -> float | None:
        """Return a fully covered local period delta in kWh.

        Week/month/year exist only for the CT counters: the lifetime sensor now
        minus its Recorder reading at the period start. ``None`` while that
        reading loads, when week/month have no reading at their start (HA was
        down) and after a counter reset. A year without any earlier reading
        counts from zero: the counter began this year.
        """
        if period == DATE_TYPE_DAY:
            return self.local_daily_energy_kwh(device_id, metric_key)
        suffix = _CT_PERIOD_LIFETIME_SENSORS.get(metric_key)
        starts = {
            DATE_TYPE_WEEK: today - timedelta(days=today.weekday()),
            DATE_TYPE_MONTH: today.replace(day=1),
            DATE_TYPE_YEAR: today.replace(month=1, day=1),
        }
        if suffix is None or (start := starts.get(period)) is None:
            return None
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{device_id}_{suffix}"
        )
        if entity_id is None:
            return None
        cached = self._ct_period_baselines.get((entity_id, period))
        if cached is None or cached[0] != start.isoformat():
            self._schedule_ct_period_baseline(entity_id, period, start)
            return None
        baseline = cached[1]
        state = self.hass.states.get(entity_id)
        current = safe_float(state.state) if state is not None else None
        if baseline is None or current is None or current < baseline:
            return None
        return round(current - baseline, 5)

    @callback
    def _schedule_ct_period_baseline(
        self, entity_id: str, period: str, start: date
    ) -> None:
        """Load one period-start reading in the background, once."""
        key = (entity_id, period)
        if key in self._ct_period_baseline_loading:
            return
        self._ct_period_baseline_loading.add(key)
        self._create_entry_background_task(
            self._async_load_ct_period_baseline(entity_id, period, start),
            name=f"{DOMAIN}_ct_period_baseline",
        )

    async def _async_load_ct_period_baseline(
        self, entity_id: str, period: str, start: date
    ) -> None:
        """Read the lifetime counter at ``start`` from Recorder states."""
        key = (entity_id, period)
        year = period == DATE_TYPE_YEAR
        lookback = _CT_YEAR_BASELINE_LOOKBACK if year else _CT_PERIOD_BASELINE_LOOKBACK
        period_start = datetime.combine(
            start, datetime.min.time(), tzinfo=self._local_timezone()
        )
        try:
            rows = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                period_start - lookback,
                period_start,
                {entity_id},
                "month" if year else "hour",
                None,
                {"state"},
            )
        except RECORDER_BACKGROUND_TASK_ERRORS:
            _LOGGER.debug("CT period reading for %s failed", entity_id, exc_info=True)
            return
        finally:
            self._ct_period_baseline_loading.discard(key)
        readings = [
            reading
            for row in rows.get(entity_id, ())
            if (reading := safe_float(row.get("state"))) is not None
        ]
        # The last row before the start holds the state at the start. A counter
        # without any reading before 1 January began this year (baseline 0).
        self._ct_period_baselines[key] = (
            start.isoformat(),
            readings[-1] if readings else (0.0 if year else None),
        )
        self.async_update_listeners()

    def cached_discovery_snapshot(self) -> dict[str, dict[str, Any]]:
        """Return a minimal coordinator payload from cached discovery metadata."""
        snapshot: dict[str, dict[str, Any]] = {}
        for device_id, idx in self._device_index.items():
            device_meta = idx.get(PAYLOAD_DEVICE_META) or {}
            system_meta = idx.get(PAYLOAD_SYSTEM_META) or {}
            snapshot[device_id] = {
                PAYLOAD_PROPERTIES: {},
                PAYLOAD_DEVICE: dict(device_meta),
                PAYLOAD_DISCOVERY: dict(device_meta),
                PAYLOAD_SYSTEM: dict(system_meta),
            }
        return snapshot

    async def _async_persist_local_daily_snapshots_if_changed(self) -> None:
        """Write the daily-cache file when at least one anchor row changed."""
        if (
            not self._local_daily_cache_loaded
            or self._shutdown_started
            or getattr(self.entry, "runtime_data", None) is not self
        ):
            return
        signature = self._local_daily_signature(self._local_daily_snapshots)
        if signature == self._persisted_local_daily_signature:
            return
        try:
            await async_save_daily_cache(
                self.hass,
                self.entry.entry_id,
                snapshots=self._local_daily_snapshots,
            )
        except STORAGE_ERRORS as err:
            _LOGGER.debug("Jackery local daily cache save failed: %s", err)
            return
        self._persisted_local_daily_signature = signature

    def _live_ct_is_fresh(self, device_id: str) -> bool:
        """Return whether a push transport recently updated this device's CT data."""
        received_times: dict[str, float] = getattr(
            self,
            "_live_ct_received_monotonic",
            {},
        )
        received_at = received_times.get(device_id)
        if received_at is None:
            return False
        freshness_window = max(
            60.0,
            self._configured_update_interval.total_seconds() * 2,
        )
        return time.monotonic() - received_at <= freshness_window

    def _local_mqtt_device_token(
        self,
        device_id: str,
        *,
        readback_token: object = None,
    ) -> str:
        """Return the persisted, read-back, or App-generated bridge token."""
        configured_token = config_entry_str_option(
            self.entry,
            CONF_THIRD_PARTY_MQTT_TOKEN,
            DEFAULT_THIRD_PARTY_MQTT_TOKEN,
        )
        device_data = (self.data or {}).get(device_id)
        current_config = (
            device_data.get(PAYLOAD_THIRD_PARTY_MQTT_CONFIG)
            if isinstance(device_data, dict)
            else None
        )
        runtime_tokens = getattr(self, "_local_mqtt_device_tokens", {})
        runtime_token = (
            runtime_tokens.get(device_id) if isinstance(runtime_tokens, dict) else None
        )
        cached_token = self._decoded_third_party_mqtt_cached_token(current_config)
        # App 2.4.x reads 3047 before writing 3046.  The token already stored
        # by the device is therefore authoritative for this device.  Cached
        # device state is the next-best fallback; the config-entry value is
        # used only when the device cannot provide a token during this run.
        token, _use_generated = self._stable_third_party_mqtt_token(
            readback_token or runtime_token or cached_token or configured_token,
        )
        return token

    def _remember_local_mqtt_device_token(
        self,
        device_id: str,
        token: object,
    ) -> None:
        """Keep the confirmed per-device token used by Local MQTT polling."""
        normalized_token = str(token or "").strip()
        if not normalized_token:
            return
        runtime_tokens = getattr(self, "_local_mqtt_device_tokens", None)
        if not isinstance(runtime_tokens, dict):
            runtime_tokens = {}
            self._local_mqtt_device_tokens = runtime_tokens
        runtime_tokens[device_id] = normalized_token

    @staticmethod
    def _decoded_third_party_mqtt_cached_token(
        config: object,
    ) -> object | None:
        """Return a cache token only when its plaintext provenance is proven."""
        if not isinstance(config, dict):
            return None
        failed_fields = set(config.get("_decode_failed_fields") or ())
        if config.get("_decode_error") or FIELD_THIRD_PARTY_MQTT_TOKEN in failed_fields:
            return None
        decoded_fields = set(config.get("_decoded_fields") or ())
        if not (
            config.get("_ha_plaintext") is True
            or FIELD_THIRD_PARTY_MQTT_TOKEN in decoded_fields
        ):
            return None
        token = config.get(FIELD_THIRD_PARTY_MQTT_TOKEN)
        return token if token is not None and str(token) else None

    async def _async_local_mqtt_device_token_and_readback(
        self,
        device_id: str,
    ) -> tuple[str, dict[str, Any] | None]:
        """Resolve the bridge token and retain the authoritative 3047 state.

        ``MqttMsgActivity`` reads command 3047 before saving command 3046 and
        reuses the decoded device token. Only a missing config body causes the
        App to fall back to cached/config-entry state and finally generate its
        nine-digit token. A persisted Home Assistant token must not skip 3047:
        doing so writes a potentially stale token before learning the token
        that the device currently uses.
        """
        # Coordinators restored from older runtime state may not yet own the
        # 3047 waiter registry. Reuse their cached token for this first push;
        # normal initialized coordinators still perform the App-compatible
        # read-before-write sequence below.
        cached_config = (
            (self.data or {}).get(device_id, {}).get(PAYLOAD_THIRD_PARTY_MQTT_CONFIG)
        )
        if not hasattr(self, "_third_party_mqtt_config_waiters"):
            cached_token = (
                cached_config.get(FIELD_THIRD_PARTY_MQTT_TOKEN)
                if isinstance(cached_config, dict)
                else None
            )
            if cached_token:
                return self._local_mqtt_device_token(device_id), cached_config
            self._third_party_mqtt_config_waiters = {}

        readback: dict[str, Any] | None = None
        try:
            readback = await self._async_query_third_party_mqtt_config_readback(
                device_id,
            )
        except (JackeryError, HomeAssistantError, TimeoutError, OSError) as err:
            _LOGGER.debug(
                "Jackery local MQTT bridge: initial 3047 token readback failed "
                "for %s; using the App fallback for this attempt: %s",
                device_id,
                exception_debug_message(err),
            )
        readback_token = (
            readback.get(FIELD_THIRD_PARTY_MQTT_TOKEN)
            if isinstance(readback, dict)
            and self._third_party_mqtt_token_readback_usable(readback)
            else None
        )
        if readback_token:
            _LOGGER.debug(
                "Jackery local MQTT bridge: reusing device token from initial "
                "3047 readback for %s",
                device_id,
            )
        return (
            self._local_mqtt_device_token(
                device_id,
                readback_token=readback_token,
            ),
            readback,
        )

    def _local_mqtt_bridge_option(
        self,
        canonical_key: str,
        default: _CachePayload,
    ) -> _CachePayload:
        """Read the single bridge configuration from options, then entry data."""
        for source in (self.entry.options, self.entry.data):
            if canonical_key in source:
                return source[canonical_key]
        return default

    def _local_mqtt_bridge_config(self) -> _LocalMqttBridgeConfig | None:
        """Resolve the configured broker target or record a missing host."""
        host = str(
            self._local_mqtt_bridge_option(
                CONF_THIRD_PARTY_MQTT_IP,
                "",
            )
            or ""
        ).strip()
        if not host:
            if not getattr(self, "_local_mqtt_no_host_warned", False):
                _LOGGER.warning(
                    "Jackery local MQTT bridge is enabled but no host is "
                    "configured; skipping device push. Set host in the Jackery "
                    "integration options.",
                )
                self._local_mqtt_no_host_warned = True
            self._local_mqtt_config_applied_signature = None
            self._local_mqtt_config_diagnostics["last_status"] = "missing_host"
            return None
        self._local_mqtt_no_host_warned = False
        port = (
            safe_int(
                self._local_mqtt_bridge_option(
                    CONF_THIRD_PARTY_MQTT_PORT,
                    DEFAULT_THIRD_PARTY_MQTT_PORT,
                )
            )
            or DEFAULT_THIRD_PARTY_MQTT_PORT
        )
        username = str(
            self._local_mqtt_bridge_option(
                CONF_THIRD_PARTY_MQTT_USERNAME,
                "",
            )
            or ""
        )
        password = str(
            self._local_mqtt_bridge_option(
                CONF_THIRD_PARTY_MQTT_PASSWORD,
                "",
            )
            or ""
        )
        return _LocalMqttBridgeConfig(host, port, username, password)

    def _local_mqtt_observed_device_ids(self) -> set[str]:
        """Return a copy of device ids with observed head traffic."""
        return set(
            getattr(
                self,
                "_local_mqtt_head_traffic_observed_ids",
                getattr(self, "_local_mqtt_device_traffic_observed_ids", set()),
            )
        )

    def _local_mqtt_config_signature_matches(
        self,
        config: _LocalMqttBridgeConfig,
        device_ids: tuple[str, ...],
    ) -> bool:
        """Return whether the prior signature has the same target and devices."""
        signature = self._local_mqtt_config_applied_signature
        return bool(
            isinstance(signature, tuple)
            and len(signature) == _LOCAL_MQTT_SIGNATURE_FIELDS
            and signature[:4]
            == (config.host, config.port, config.username, config.password)
            and tuple(sorted(device_ids)) == signature[5]
        )

    async def _async_apply_local_mqtt_config_to_device(
        self,
        device_id: str,
        config: _LocalMqttBridgeConfig,
    ) -> tuple[str, str, bool]:
        """Read 3047, then write 3046 unless the device is proven to be bridging.

        A matching 3047 read-back only proves what the device has *stored*, not
        that it publishes. Observed live: the read-back matched on every attempt
        (``write_count: 0``, ``last_status: already_configured``) while the
        device sent zero frames, so the bridge stayed dead and the retry ladder
        never engaged — ``config_confirmed_awaiting_device_traffic`` requires a
        write to have happened. Until traffic from this device has actually been
        seen, re-arm the bridge; that is the idempotent re-send this method's
        docstring promises.
        """
        token, readback = await self._async_local_mqtt_device_token_and_readback(
            device_id
        )
        expected = {
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
            FIELD_THIRD_PARTY_MQTT_IP: config.host,
            FIELD_THIRD_PARTY_MQTT_PORT: config.port,
            FIELD_THIRD_PARTY_MQTT_USERNAME: config.username,
            FIELD_THIRD_PARTY_MQTT_PASSWORD: config.password,
            FIELD_THIRD_PARTY_MQTT_TOKEN: token,
        }
        if (
            device_id in self._local_mqtt_observed_device_ids()
            and isinstance(readback, dict)
            and self._third_party_mqtt_config_readback_complete(readback)
            and not self._third_party_mqtt_config_mismatches(readback, expected)
        ):
            self._remember_local_mqtt_device_token(device_id, token)
            return device_id, token, False
        await self.async_set_third_party_mqtt_config(
            device_id,
            enable=True,
            ip=config.host,
            port=config.port,
            username=config.username,
            password=config.password,
            token=token,
        )
        self._remember_local_mqtt_device_token(device_id, token)
        return device_id, token, True

    @staticmethod
    def _local_mqtt_config_error_types() -> tuple[type[BaseException], ...]:
        """Return expected per-device transport failure types."""
        return (JackeryError, HomeAssistantError, TimeoutError, OSError)

    def _collect_local_mqtt_config_results(
        self,
        device_ids: tuple[str, ...],
        results: list[Any],
        prior_errors: Mapping[str, Any],
    ) -> tuple[dict[str, str], set[str], dict[str, str]]:
        """Collect independent per-device bridge results."""
        tokens: dict[str, str] = {}
        written: set[str] = set()
        errors: dict[str, str] = {}
        expected_errors = self._local_mqtt_config_error_types()
        for device_id, result in zip(device_ids, results, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, BaseException):
                if not isinstance(result, expected_errors):
                    raise result
                error = exception_debug_message(result)
                # A pending login session is expected start-up warm-up that the
                # bounded retry resolves on its own, so it stays out of the
                # warning log just like a repeated identical error.
                log = (
                    _LOGGER.debug
                    if isinstance(result, JackeryMqttCredentialsPendingError)
                    or prior_errors.get(device_id) == error
                    else _LOGGER.warning
                )
                errors[device_id] = error
                log(
                    "Jackery local MQTT bridge: failed to push config to "
                    "device %s (%s); scheduling a bounded retry",
                    device_id,
                    error,
                )
                continue
            result_device_id, token, wrote_config = result
            tokens[result_device_id] = token
            if wrote_config:
                written.add(result_device_id)
        return tokens, written, errors

    def _finish_local_mqtt_config_apply(
        self,
        config: _LocalMqttBridgeConfig,
        device_ids: tuple[str, ...],
        observed_device_ids: set[str],
        previous_signature: object,
        results: list[Any],
    ) -> bool:
        """Persist bridge signature, traffic invalidation, and diagnostics."""
        diagnostics = self._local_mqtt_config_diagnostics
        prior_errors = diagnostics.get("last_errors")
        tokens, written, errors = self._collect_local_mqtt_config_results(
            device_ids,
            results,
            prior_errors if isinstance(prior_errors, dict) else {},
        )
        success = not errors and len(tokens) == len(device_ids)
        signature = (
            config.host,
            config.port,
            config.username,
            config.password,
            tuple(sorted(tokens.items())),
            tuple(sorted(device_ids)),
        )
        if success and previous_signature != signature:
            observed_device_ids -= written
            self._local_mqtt_head_traffic_observed_ids = observed_device_ids
            self._local_mqtt_device_traffic_observed_ids = observed_device_ids
            self._local_mqtt_device_traffic_observed = bool(observed_device_ids)
            lifetime_observed = set(
                getattr(
                    self,
                    "_local_mqtt_lifetime_traffic_observed_ids",
                    set(),
                )
            )
            lifetime_observed -= written
            self._local_mqtt_lifetime_traffic_observed_ids = lifetime_observed
        diagnostics["last_errors"] = dict(errors)
        diagnostics["write_count"] = len(written)
        diagnostics["verified_noop_count"] = len(tokens) - len(written)
        pending_written = written - observed_device_ids
        diagnostics["last_status"] = (
            "already_configured"
            if success and not written
            else "config_confirmed_awaiting_device_traffic"
            if success and pending_written
            else "success"
            if success
            else "transport_failed"
        )
        if success:
            self._local_mqtt_config_applied_signature = signature
            diagnostics["last_success_at"] = datetime.now(UTC).isoformat()
        return success

    async def async_apply_local_mqtt_config_to_devices(
        self,
    ) -> bool:
        """Push the user's local-MQTT bridge config to every known device.

        Reads the config-entry options (``CONF_THIRD_PARTY_MQTT_ENABLE``, host, port,
        credentials) and, when enabled, sends ``SET_THIRD_PARTY_MQTT_CONFIG``
        (actionId 3046 / BLE message type 113) to each device in
        ``_device_index`` through the independent concurrent BLE and Cloud-MQTT
        command paths. Idempotent: a device already pointing at the configured
        broker just re-receives the same body. Both the direct Local-MQTT
        lifecycle and Cloud-MQTT reconnect callback schedule this method.

        If the option is disabled or the host is empty, the method is a no-op —
        existing device-side bridge config is left untouched so users do not
        lose a setup they put in via the Jackery app.
        """
        # Resolve each field as ``local_mqtt_*`` first, then the legacy
        # ``third_party_mqtt_*`` keys. This mirrors the config-flow's own
        # normalization in ``_current_local_mqtt_options`` — without the
        # fallback, a host stored under ``third_party_mqtt_ip`` reads back
        # empty here even though the bridge is enabled, so the push is wrongly
        # skipped ("enabled but no host configured"). Keep both in sync.
        enabled = local_mqtt_opt_in(self.entry)
        if not enabled:
            self._local_mqtt_config_applied_signature = None
            self._local_mqtt_config_diagnostics["last_status"] = "disabled"
            return True

        config = self._local_mqtt_bridge_config()
        if config is None:
            return True
        diagnostics = self._local_mqtt_config_diagnostics
        diagnostics["attempts"] = (safe_int(diagnostics.get("attempts")) or 0) + 1
        diagnostics["target_count"] = len(self._device_index)
        diagnostics["last_attempt_at"] = datetime.now(UTC).isoformat()
        if not self._device_index:
            diagnostics["last_status"] = "waiting_for_http_discovery"
            diagnostics["last_errors"] = {
                "discovery": "HTTP discovery has not populated a device yet",
            }
            return False
        device_ids = tuple(str(device_id) for device_id in self._device_index)
        observed_device_ids = self._local_mqtt_observed_device_ids()
        configured_device_ids = set(device_ids)
        previous_signature = self._local_mqtt_config_applied_signature
        if (
            self._local_mqtt_config_signature_matches(config, device_ids)
            and configured_device_ids
            and configured_device_ids <= observed_device_ids
        ):
            diagnostics["last_status"] = "unchanged_with_device_traffic"
            return True

        results = await asyncio.gather(
            *(
                self._async_apply_local_mqtt_config_to_device(device_id, config)
                for device_id in device_ids
            ),
            return_exceptions=True,
        )
        return self._finish_local_mqtt_config_apply(
            config,
            device_ids,
            observed_device_ids,
            previous_signature,
            results,
        )

    async def _async_poll_cloud_mqtt(self, _now: datetime) -> None:
        """Request MQTT data on its own clock, including while HTTP is stalled."""
        self._schedule_mqtt_poll_queries(dict(self.data or {}))

    def _schedule_mqtt_poll_queries(self, snapshot: dict[str, dict[str, Any]]) -> None:
        """Queue Cloud-MQTT Layer-5 getters without blocking the HTTP result."""
        if self._shutdown_started:
            return
        cloud_mqtt_ready = self._mqtt is not None and self._mqtt.is_connected
        if not cloud_mqtt_ready:
            return
        if self._mqtt_poll_task is not None and not self._mqtt_poll_task.done():
            return
        self._mqtt_poll_task = self._create_entry_background_task(
            self._async_mqtt_poll_queries(dict(snapshot)),
            name=f"{DOMAIN}_mqtt_poll_queries",
        )

    async def _async_mqtt_poll_queries(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Refresh App Layer-5 data through Cloud MQTT without GATT polling."""
        session_generation = self._mqtt_session_generation
        birth_requested = (
            self._mqtt_birth_snapshot_pending
            and self._mqtt is not None
            and self._mqtt.is_connected
        )
        observed_birth_sequence = self._mqtt_birth_query_sequence
        birth_was_in_flight = self._mqtt_birth_query_in_flight

        async with self._mqtt_birth_query_lock:
            # A poll that arrived while the connect birth was running shares that
            # completed attempt.  A later poll may retry when the attempt failed
            # and restored the pending flag.
            if birth_was_in_flight:
                return

            mqtt_connected = (
                self._mqtt is not None
                and self._mqtt.is_connected
                and session_generation == self._mqtt_session_generation
            )
            if not mqtt_connected:
                return
            force_birth_snapshot = False
            if birth_requested:
                if (
                    observed_birth_sequence != self._mqtt_birth_query_sequence
                    or not self._mqtt_birth_snapshot_pending
                    or not mqtt_connected
                ):
                    return
                self._mqtt_birth_query_sequence += 1
                self._mqtt_birth_query_in_flight = True
                self._mqtt_birth_snapshot_pending = False
                force_birth_snapshot = True
            elif self._mqtt_birth_snapshot_pending and mqtt_connected:
                # This normal poll began before a connect callback announced the
                # birth. Let the connect-owned caller claim the forced snapshot.
                return

            birth_succeeded = False
            try:
                if force_birth_snapshot:
                    await self._async_query_third_party_mqtt_configs(snapshot)
                await self._async_query_subdevices_for_missing(
                    force=force_birth_snapshot,
                    snapshot=snapshot,
                    ensure_mqtt=False,
                    allow_ble=False,
                )
                await self._async_query_system_info_for_missing(
                    force=force_birth_snapshot,
                    snapshot=snapshot,
                    ensure_mqtt=False,
                    allow_ble=False,
                )
                await self._async_query_weather_plan_for_missing(
                    force=force_birth_snapshot,
                    snapshot=snapshot,
                    ensure_mqtt=False,
                    allow_ble=False,
                )
            except ConfigEntryAuthFailed as err:
                self.defer_background_auth_failure(err)
            except BACKGROUND_TASK_ERRORS as err:
                _LOGGER.debug(
                    "Jackery MQTT polling query failed: %s",
                    exception_debug_message(err),
                )
            else:
                birth_succeeded = True
            finally:
                if force_birth_snapshot:
                    self._mqtt_birth_query_in_flight = False
                    if (
                        not birth_succeeded
                        and session_generation == self._mqtt_session_generation
                    ):
                        self._mqtt_birth_snapshot_pending = True

    async def _async_query_third_party_mqtt_configs(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Read each supported device's local-MQTT bridge once per MQTT birth.

        A 3047 response is the device-authoritative bridge state.  It lets the
        entry runtime start or stop its direct broker listener after restart
        without HTTP owning a Layer-5 connection and without a user pressing a
        readback button first.
        """
        device_ids = tuple(
            device_id
            for device_id in snapshot
            if self.device_supports_third_party_mqtt(device_id)
        )
        if not device_ids:
            return
        results = await asyncio.gather(
            *(
                self.async_query_third_party_mqtt_config(
                    device_id,
                    allow_ble=False,
                )
                for device_id in device_ids
            ),
            return_exceptions=True,
        )
        for device_id, result in zip(device_ids, results, strict=True):
            if isinstance(result, BaseException):
                _LOGGER.debug(
                    "Jackery third-party MQTT readback query failed for %s: %s",
                    device_id,
                    exception_debug_message(result),
                )

    def _schedule_shadow_fallback(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Queue the HTTP shadow fallback without blocking the HTTP poll result.

        Unlike :meth:`_schedule_mqtt_poll_queries`, this runs *regardless* of
        the MQTT connection state: the whole point of the fallback is to fill
        subdevice buckets when MQTT never connected (HTTP-primary). A single
        in-flight task handle prevents the background work from piling up.

        Args:
            snapshot: The freshly-built HTTP coordinator result to scan.
        """
        if self._shutdown_started:
            return
        if (
            self._shadow_fallback_task is not None
            and not self._shadow_fallback_task.done()
        ):
            return
        self._shadow_fallback_task = self._create_entry_background_task(
            self._async_shadow_fallback(dict(snapshot)),
            name=f"{DOMAIN}_shadow_fallback",
        )

    async def _async_shadow_fallback(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Run the shadow fallback, routing background auth failures safely."""
        try:
            await self._async_shadow_fallback_for_missing(snapshot)
        except ConfigEntryAuthFailed as err:
            self.defer_background_auth_failure(err)
        except BACKGROUND_TASK_ERRORS as err:
            _LOGGER.debug(
                "Jackery shadow fallback failed: %s",
                exception_debug_message(err),
            )

    @staticmethod
    def _entry_accessories(entry: dict[str, Any]) -> list[dict[str, Any]]:
        """Return enumerated accessories from ``system_meta``/``system``."""
        for section in (PAYLOAD_SYSTEM_META, PAYLOAD_SYSTEM):
            system = entry.get(section)
            if not isinstance(system, dict):
                continue
            accessories = system.get(FIELD_ACCESSORIES)
            if isinstance(accessories, list):
                return [item for item in accessories if isinstance(item, dict)]
        return []

    @staticmethod
    def _shadow_parent_device_sn(entry: dict[str, Any]) -> str | None:
        """Resolve the parent device serial used by the shadow endpoints."""
        for section in (PAYLOAD_DEVICE, PAYLOAD_DEVICE_META):
            source = entry.get(section)
            if isinstance(source, dict) and source.get(FIELD_DEVICE_SN):
                return str(source[FIELD_DEVICE_SN])
        return None

    @staticmethod
    def _shadow_system_id(entry: dict[str, Any]) -> str | None:
        """Resolve the DIY/system id used by the system-shadow endpoint."""
        for section in (PAYLOAD_SYSTEM_META, PAYLOAD_SYSTEM):
            source = entry.get(section)
            if not isinstance(source, dict):
                continue
            sys_id = source.get(FIELD_SYSTEM_ID) or source.get(FIELD_ID)
            if sys_id:
                return str(sys_id)
        return None

    @staticmethod
    def _shadow_device_numeric_id(entry: dict[str, Any]) -> str | None:
        """Resolve the numeric device id used by the TOU-plan endpoint."""
        for section in (PAYLOAD_DEVICE, PAYLOAD_DEVICE_META):
            source = entry.get(section)
            if not isinstance(source, dict):
                continue
            dev_id = source.get(FIELD_DEVICE_ID) or source.get(FIELD_ID)
            if dev_id:
                return str(dev_id)
        return None

    @classmethod
    def _shadow_has_home_config_context(cls, entry: dict[str, Any]) -> bool:
        """Return True when HTTP config fallback endpoints match this payload."""
        if cls._shadow_system_id(entry) is not None:
            return True
        props = entry.get(PAYLOAD_PROPERTIES) or {}
        if not isinstance(props, dict):
            return False
        return any(
            key in props
            for key in (
                FIELD_DEFAULT_PW,
                FIELD_IS_AUTO_STANDBY,
                FIELD_IS_FOLLOW_METER_PW,
                FIELD_MAX_OUT_PW,
                FIELD_SW_EPS,
                FIELD_TEMP_UNIT,
                FIELD_WORK_MODEL,
            )
        )

    def _require_home_config_context(self, device_id: str, action: str) -> None:
        """Raise when a Home/System config endpoint is requested for non-Home data."""
        payload = (self.data or {}).get(device_id) or {}
        if self._shadow_has_home_config_context(payload):
            return
        msg = f"{action} is only available for Home/System devices: {device_id}"
        raise HomeAssistantError(msg)

    async def _async_shadow_fallback_for_missing(
        self,
        snapshot: dict[str, dict[str, Any]],
    ) -> None:
        """Fill subdevice live buckets from HTTP shadows when MQTT can't deliver.

        MQTT (Layer 5) is supplemental and incomplete. This HTTP shadow path
        still runs on its own cadence when MQTT/local/BLE data exists, because
        Layer 5 must never suppress HTTP-only fields. The shadow is HTTP, so it
        must never write ``PAYLOAD_MQTT_LAST`` (that marker means a genuine MQTT
        frame arrived). Per-SN failures are swallowed best-effort so one
        accessory cannot abort the rest; auth failures are a ``JackeryError``
        subclass and are likewise swallowed here because the primary HTTP path
        owns re-authentication.

        Args:
            snapshot: The HTTP coordinator result to scan and backfill.
        """
        if not snapshot:
            return
        now = time.monotonic()
        new_data: dict[str, dict[str, Any]] | None = None
        for device_id, entry in snapshot.items():
            # Full-wire rule (owner, 2026-07-04): the HTTP shadow poll is a
            # primary, unconditional data path. Earlier revisions skipped it
            # while MQTT frames looked fresh and required enumerated
            # accessories even for the system-level shadow — that starved
            # every shadow-only field (CT electrical detail, meter
            # comm/funForm, SystemBody config) as soon as MQTT was live.
            # The per-device cadence is the only remaining limiter.
            last_query = self._last_shadow_query.get(device_id, 0.0)
            if (now - last_query) < self._shadow_query_interval_sec:
                continue
            parent_sn = self._shadow_parent_device_sn(entry)
            if not parent_sn:
                continue
            self._last_shadow_query[device_id] = now
            working = dict(entry)
            touched = await self._async_apply_shadows_for_entry(
                device_id,
                working,
                self._entry_accessories(entry),
                parent_sn=parent_sn,
            )
            if touched:
                if new_data is None:
                    new_data = dict(snapshot)
                new_data[device_id] = working
        if new_data is not None:
            self._push_partial_update(new_data)

    def _sub_shadow_targets(
        self,
        working: dict[str, Any],
        accessories: list[dict[str, Any]],
    ) -> dict[str, int]:
        """Return ``{subDeviceSn: devType}`` for every documented sub-shadow read.

        ``accessories/list`` never lists add-on packs and ``battery/pack/list``
        returns ``data: null`` (196/196 logged calls), so HTTP had no pack
        source at all. Known pack serials are therefore added for the
        documented devType-1 sub-shadow (DiyPropertySubShadowApi).
        """
        targets: dict[str, int] = {}
        for accessory in accessories:
            dev_type = subdevice_dev_type(
                accessory,
                rejection_callback=self.record_schema_rejection,
            )
            sub_device_sn = subdevice_serial(accessory)
            if (
                dev_type is not None
                and sub_device_sn is not None
                and dev_type in self._SHADOW_DEV_TYPE_BUCKETS
            ):
                targets.setdefault(sub_device_sn, dev_type)
        for sub_device_sn, dev_type in self._http_shadow_candidates(
            working, SUBDEVICE_DEV_TYPE_BATTERY_PACK
        ):
            targets.setdefault(sub_device_sn, dev_type)
        return targets

    async def _async_apply_shadows_for_entry(
        self,
        device_id: str,
        working: dict[str, Any],
        accessories: list[dict[str, Any]],
        *,
        parent_sn: str,
    ) -> bool:
        """Fetch + merge the system shadow and every accessory sub-shadow.

        Both shadows refresh at the per-device cadence even when a bucket
        already holds data: the merge sink combines SN-keyed lists and
        never blanks populated values, so a refresh can only update — the
        old present-in-bucket skip meant a single MQTT frame permanently
        blocked the HTTP-only fields of that accessory.
        """
        touched = False
        system_body = await self._async_fetch_system_shadow_body(
            device_id,
            parent_sn=parent_sn,
            system_id=self._shadow_system_id(working),
        )
        if system_body is not None:
            if self._merge_subdevice_data(
                working,
                system_body,
                device_id=device_id,
                source_transport=TransportSource.HTTP,
            ):
                touched = True
            if self._merge_system_info_fields(device_id, working, system_body):
                touched = True
        for sub_device_sn, dev_type in self._sub_shadow_targets(
            working, accessories
        ).items():
            shadow_body = await self._async_fetch_sub_shadow_body(
                device_id,
                dev_type=dev_type,
                parent_sn=parent_sn,
                sub_device_sn=sub_device_sn,
            )
            if (
                shadow_body is not None
                and dev_type == SUBDEVICE_DEV_TYPE_BATTERY_PACK
                and battery_pack_serial(shadow_body) is None
            ):
                # The sub-shadow body is keyed by the request, not by its own
                # serial (the CT body carries none either); pin it so the
                # SN-keyed merge updates this pack, not the first row.
                shadow_body = {
                    **shadow_body,
                    FIELD_DEV_TYPE: dev_type,
                    FIELD_DEVICE_SN: sub_device_sn,
                }
            # Each body is routed through the SN-keyed merge sink so the
            # sub-shadow and system-shadow lists combine by serial instead
            # of one clobbering the other (G-sub-1a bug-(b) guard).
            if shadow_body is not None and self._merge_subdevice_data(
                working,
                shadow_body,
                device_id=device_id,
                source_transport=TransportSource.HTTP,
            ):
                touched = True
        # HTTP-only config buckets whose endpoints were wired but never polled
        # (owner invariant 2026-07-05: everything must come over HTTP). Additive
        # — they only fill their own bucket and cannot affect the merges above.
        if await self._async_apply_smart_mode(device_id, working):
            touched = True
        if await self._async_apply_smart_schedule(device_id, working):
            touched = True
        if await self._async_apply_aiems_prediction(device_id, working):
            touched = True
        if await self._async_apply_tou_plan(device_id, working):
            touched = True
        self._carry_forward_shadow_buckets(device_id, working)
        return touched

    def _carry_forward_shadow_buckets(
        self,
        device_id: str,
        working: dict[str, Any],
    ) -> None:
        """Preserve last-known HTTP shadow config buckets across poll cycles.

        The smart-mode, smart-schedule and TOU buckets are filled best-effort
        from HTTP endpoints that can transiently fail (e.g. ``dynamicPrice``
        returning ``code=10600``) or return empty. When a cycle does not refill
        a bucket, the diagnostic sensors would otherwise flicker to Unknown
        every cycle. Carrying the previous non-empty bucket forward keeps them
        stable, matching the stated invariant that a fill never blanks an
        existing bucket.
        """
        previous = (self.data or {}).get(device_id) or {}
        for bucket in (
            PAYLOAD_SMART_MODE,
            PAYLOAD_SMART_SCHEDULE,
            PAYLOAD_AIEMS_ENERGY_PREDICTION,
            PAYLOAD_TOU_SCHEDULE,
        ):
            if working.get(bucket):
                continue
            prior = previous.get(bucket)
            if isinstance(prior, dict) and prior:
                working[bucket] = dict(prior)

    def _merge_system_info_fields(
        self,
        device_id: str,
        working: dict[str, Any],
        system_body: dict[str, Any],
    ) -> bool:
        """Mirror SystemBody config fields from the HTTP system shadow.

        ``_merge_subdevice_data`` only mirrors ``SUBDEVICE_MAIN_MIRROR_KEYS``
        into main properties, so the SystemBody-only fields the app reads from
        CombineData over MQTT (``stat``, ``ctStat``, ``gridSate``,
        ``ongridStat``, ``energyPlanPw``, ``maxSysOutPw``, ``maxSysInPw``,
        ``funcEnable``) were dropped on the HTTP path and stayed Unknown while
        MQTT was down. HTTP is the authoritative, always-on source (owner
        invariant 2026-07-05), so surface them into the same
        ``PAYLOAD_PROPERTIES`` the MQTT CombineData handler writes and cache
        them. Section-targeted (not a widened accessory allowlist) so a stray
        sub-device ``stat``/``gridSate`` cannot bleed into main properties.

        Returns:
            True when at least one SystemBody info field was merged.
        """
        system_info = {
            key: system_body[key]
            for key in self._SYSTEM_INFO_KEYS
            if system_body.get(key) is not None
        }
        if not system_info:
            return False
        working[PAYLOAD_PROPERTIES] = self._merge_main_properties_for_device(
            device_id,
            working.get(PAYLOAD_PROPERTIES) or {},
            system_info,
            source=TransportSource.HTTP,
        )
        self._system_info_cache.setdefault(device_id, {}).update(system_info)
        self._system_info_cache_monotonic[device_id] = time.monotonic()
        return True

    async def _async_apply_smart_mode(
        self,
        device_id: str,
        working: dict[str, Any],
    ) -> bool:
        """Fill the smart-mode bucket from the HTTP getSmartMode endpoint.

        HTTP is the authoritative source (owner invariant 2026-07-05); the
        ``getSmartMode`` endpoint had API + coordinator methods but was
        never polled, so the smart-mode diagnostic sensors stayed Unknown
        without cloud MQTT. Best-effort and purely additive: a missing system
        id or endpoint error is swallowed so it can never abort the shadow
        cycle, and the fill never blanks an existing bucket.

        Returns:
            True when the smart-mode bucket was updated.
        """
        if not self._shadow_has_home_config_context(working):
            return False
        system_id = self._shadow_system_id(working)
        if system_id is None:
            return False
        try:
            body = await self.api.async_get_smart_mode_info(system_id)
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery smart-mode query failed for %s: %s",
                device_id,
                exception_debug_message(err),
            )
            return False
        if not isinstance(body, dict) or not body:
            return False
        current = working.get(PAYLOAD_SMART_MODE)
        working[PAYLOAD_SMART_MODE] = (
            {**current, **body} if isinstance(current, dict) else dict(body)
        )
        return True

    async def _async_apply_smart_schedule(
        self,
        device_id: str,
        working: dict[str, Any],
    ) -> bool:
        """Fill the AI smart-schedule prediction bucket from HTTP.

        The prediction endpoint is an HTTP app endpoint keyed by systemId. It
        is best-effort and additive, matching smart-mode/TOU handling: failures
        must never abort live property refreshes.

        Returns:
            True when the smart-schedule bucket was updated.
        """
        if not self._shadow_has_home_config_context(working):
            return False
        system_id = self._shadow_system_id(working)
        if system_id is None:
            return False
        try:
            body = await self.api.async_get_smart_schedule_prediction(
                system_id=system_id,
            )
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery smart-schedule query failed for %s: %s",
                device_id,
                exception_debug_message(err),
            )
            return False
        if not isinstance(body, dict) or not body:
            return False
        current = working.get(PAYLOAD_SMART_SCHEDULE)
        working[PAYLOAD_SMART_SCHEDULE] = (
            {**current, **body} if isinstance(current, dict) else dict(body)
        )
        return True

    async def _async_apply_aiems_prediction(
        self,
        device_id: str,
        working: dict[str, Any],
    ) -> bool:
        """Fill the forecast bucket without importing predictions as energy."""
        if not self._shadow_has_home_config_context(working):
            return False
        system_id = self._shadow_system_id(working)
        if system_id is None:
            return False
        try:
            body = await self.api.async_get_aiems_energy_prediction(system_id=system_id)
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery energy prediction query failed for %s: %s",
                device_id,
                exception_debug_message(err),
            )
            return False
        if not isinstance(body, dict) or not body:
            return False
        current = working.get(PAYLOAD_AIEMS_ENERGY_PREDICTION)
        working[PAYLOAD_AIEMS_ENERGY_PREDICTION] = (
            {**current, **body} if isinstance(current, dict) else dict(body)
        )
        return True

    async def _async_apply_tou_plan(
        self,
        device_id: str,
        working: dict[str, Any],
    ) -> bool:
        """Fill the TOU-schedule bucket from the HTTP queryTouPlan endpoint.

        Same rationale as :meth:`_async_apply_smart_mode`: the ``queryTouPlan``
        endpoint was wired but never polled, so ``tou_plan_tasks`` was Unknown
        off MQTT. Additive and best-effort.

        Returns:
            True when the TOU-schedule bucket was updated.
        """
        if not self._shadow_has_home_config_context(working):
            return False
        numeric_device_id = self._shadow_device_numeric_id(working)
        if not numeric_device_id:
            return False
        try:
            body = await self.api.async_query_tou_plan(device_id=numeric_device_id)
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery TOU-plan query failed for %s: %s",
                device_id,
                exception_debug_message(err),
            )
            return False
        if not isinstance(body, dict) or not body:
            return False
        current = working.get(PAYLOAD_TOU_SCHEDULE)
        working[PAYLOAD_TOU_SCHEDULE] = (
            {**current, **body} if isinstance(current, dict) else dict(body)
        )
        return True

    async def _async_fetch_sub_shadow_body(
        self,
        device_id: str,
        *,
        dev_type: int,
        parent_sn: str,
        sub_device_sn: str,
    ) -> dict[str, Any] | None:
        """Fetch one accessory's sub-shadow body, swallowing per-SN errors."""
        try:
            body = await self.api.async_get_sub_shadow(
                dev_type=str(dev_type),
                device_sn=parent_sn,
                sub_device_sn=sub_device_sn,
            )
        except JackeryAuthError:
            raise
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery sub-shadow query failed for %s/%s: %s",
                device_id,
                sub_device_sn,
                exception_debug_message(err),
            )
            return None
        return body if isinstance(body, dict) and body else None

    async def _async_fetch_system_shadow_body(
        self,
        device_id: str,
        *,
        parent_sn: str,
        system_id: str | None,
    ) -> dict[str, Any] | None:
        """Fetch the system-level shadow body whenever a system id exists.

        Historically gated to COMBO accessories, which meant the SystemBody
        config keys carried by this endpoint (workModel, tempUnit,
        standbyPw, ...) never arrived over HTTP for systems without a COMBO
        entry — full-wire rule: poll it unconditionally per device.
        """
        if system_id is None:
            return None
        try:
            body = await self.api.async_get_system_shadow(
                device_sn=parent_sn,
                diy_sn=system_id,
            )
        except JackeryAuthError:
            raise
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery system-shadow query failed for %s: %s",
                device_id,
                exception_debug_message(err),
            )
            return None
        return body if isinstance(body, dict) and body else None

    @staticmethod
    def _statistics_http_backfill_dates(
        today: date,
        *,
        window_days: int = _STATISTICS_HTTP_BACKFILL_WINDOW_DAYS,
        include_current_year: bool = False,
    ) -> list[date]:
        """Return completed local days covered by automatic HTTP backfill."""
        return statistics_http_backfill_dates(
            today,
            window_days=window_days,
            include_current_year=include_current_year,
        )

    def _system_id_from_payload(
        self,
        device_id: str,
        payload: dict[str, Any],
    ) -> str | None:
        """Resolve the system id needed by system trend endpoints."""
        device_index = getattr(self, "_device_index", {})
        for source in (
            payload.get(PAYLOAD_SYSTEM),
            payload.get(PAYLOAD_SYSTEM_META),
            device_index.get(device_id),
        ):
            if not isinstance(source, dict):
                continue
            sys_id = source.get(FIELD_ID) or source.get(FIELD_SYSTEM_ID)
            if sys_id is not None:
                return str(sys_id)
        return None

    @staticmethod
    def _historical_day_payload_from_sources(
        section_sources: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Convert section-source dicts into the normal day payload shape."""
        return historical_day_payload_from_sources(section_sources)

    def _historical_day_source_prefixes(
        self,
        device_id: str,
        payload: dict[str, Any],
    ) -> tuple[str, ...]:
        """Return the available historical sources in a stable queue order."""
        prefixes = [
            APP_SECTION_BATTERY_STAT,
            APP_SECTION_HOME_STAT,
            APP_SECTION_CT_STAT,
            APP_SECTION_EPS_STAT,
        ]
        if self._system_id_from_payload(device_id, payload) is not None:
            prefixes.extend((APP_SECTION_PV_STAT, APP_SECTION_HOME_TRENDS))
        return tuple(prefixes)

    async def _async_fetch_historical_day_chart_source(
        self,
        *,
        device_id: str,
        payload: dict[str, Any],
        target_day: date,
        section_prefix: str,
    ) -> tuple[str, dict[str, Any]]:
        """Fetch and gate exactly one historical source/day pair."""
        request_kwargs = app_period_request_kwargs(DATE_TYPE_DAY, today=target_day)
        system_id = self._system_id_from_payload(device_id, payload)
        device_index = getattr(self, "_device_index", {})
        index = device_index.get(device_id) or {}
        request_options: _HistoricalAppChartFetchOptions = {
            "device_id": device_id,
            "system_id": system_id,
            "ct_device_id": (
                self._smart_meter_accessory_device_id(payload)
                or self._smart_meter_accessory_device_id(index)
            ),
            "section_prefix": section_prefix,
            "date_type": DATE_TYPE_DAY,
            "period_start": target_day,
        }
        request_factory = self._historical_app_chart_request(
            request_options,
            request_kwargs,
        )
        if request_factory is None:
            return "unsupported", {}

        async def fetch_with_system_fallback() -> object:
            fetched = await request_factory()
            device_has_points = isinstance(fetched, dict) and any(
                isinstance(values, list)
                and any(safe_float(value) is not None for value in values)
                for key, values in fetched.items()
                if key == APP_CHART_SERIES_Y
                or (key.startswith(APP_CHART_SERIES_Y) and key[1:].isdigit())
            )
            aggregate = (
                fetched.get(APP_CHART_SERIES_Y) if isinstance(fetched, dict) else None
            )
            pv_aggregate_missing = section_prefix == APP_SECTION_PV_STAT and not (
                isinstance(aggregate, list)
                and any(safe_float(value) is not None for value in aggregate)
            )
            if device_has_points and not pv_aggregate_missing:
                return fetched
            try:
                fallback = await self._async_system_day_curve_fallback(
                    section_prefix=section_prefix,
                    system_id=system_id,
                    target_day=target_day,
                )
            except (JackeryError, TimeoutError, HomeAssistantError) as err:
                if not device_has_points:
                    raise
                _LOGGER.debug(
                    "Jackery supplementary system PV curve failed for %s on %s; "
                    "device channels remain usable: %s",
                    device_id,
                    target_day.isoformat(),
                    exception_debug_message(err),
                )
                return fetched
            if fallback and isinstance(fetched, dict):
                if section_prefix == APP_SECTION_PV_STAT:
                    curve = fallback.get(APP_CHART_SERIES_Y)
                    if not isinstance(curve, list) or not any(
                        safe_float(value) is not None for value in curve
                    ):
                        return fetched
                    return supplement_pv_day_curve(fetched, fallback)
                return {**fetched, **fallback}
            return fallback or fetched

        semaphore = getattr(self, "_slow_http_request_semaphore", None)
        error_status: str | None = None
        result: object = {}
        try:
            if semaphore is not None:
                async with semaphore:
                    result = await fetch_with_system_fallback()
            else:
                result = await fetch_with_system_fallback()
        except JackeryAuthError as err:
            # Supplementary historical requests are not the authentication
            # authority. The primary property poll owns reauthentication.
            _LOGGER.debug(
                "Jackery historical %s fetch for %s on %s was auth-rejected; "
                "live polling remains the auth authority: %s",
                section_prefix,
                device_id,
                target_day.isoformat(),
                exception_debug_message(err),
            )
            error_status = "auth_error"
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            _LOGGER.debug(
                "Jackery historical %s fetch for %s on %s failed: %s",
                section_prefix,
                device_id,
                target_day.isoformat(),
                exception_debug_message(err),
            )
            error_status = (
                "rate_limited" if _is_system_busy_error(err) else "transport_error"
            )
            if error_status == "rate_limited":
                self._statistics_rate_limit_until = (
                    time.time() + _rate_limit_retry_after_seconds(err)
                )
        except Exception as err:  # ruff: ignore[catch-exception-or-base-exception]  # Dynamic endpoint failures remain retryable per source.
            _LOGGER.debug(
                "Jackery historical %s fetch for %s on %s failed: %s",
                section_prefix,
                device_id,
                target_day.isoformat(),
                exception_debug_message(err),
            )
            error_status = "transport_error"

        if (
            error_status is None
            and isinstance(result, dict)
            and any(key != "_request" for key in result)
        ):
            return "fetched", dict(result)

        return error_status or "empty_ambiguous", {}

    async def _async_system_day_curve_fallback(
        self,
        *,
        section_prefix: str,
        system_id: str | None,
        target_day: date,
    ) -> dict[str, Any]:
        """Return the system 5-minute curve for a day in device-section shape."""
        spec = _SYSTEM_DAY_CURVE_FALLBACK.get(section_prefix)
        if spec is None or system_id is None:
            return {}
        method_name, series_keys, totals = spec
        day = target_day.isoformat()
        source = await getattr(self.api, method_name)(
            system_id,
            date_type=DATE_TYPE_DAY,
            begin_date=day,
            end_date=day,
        )
        if not isinstance(source, dict) or not any(
            isinstance(source.get(key), list) and source[key] for key in series_keys
        ):
            return {}
        copied_keys = (APP_CHART_LABELS, *series_keys)
        converted: dict[str, Any] = {
            key: source[key] for key in copied_keys if key in source
        }
        # ``sys/pv/statics`` omits the unit; its samples are watts like the
        # device curve (identical values on overlapping days).
        converted[APP_STAT_UNIT] = source.get(APP_STAT_UNIT) or "W"
        for system_key, device_key in totals:
            if system_key in source:
                converted[device_key] = source[system_key]
        # The explicit day window dates every bucket; without it the converter
        # would place historical samples on today.
        converted[APP_REQUEST_META] = {
            APP_REQUEST_DATE_TYPE: DATE_TYPE_DAY,
            APP_REQUEST_BEGIN_DATE: day,
            APP_REQUEST_END_DATE: day,
        }
        return converted

    def _energy_statistic_targets(
        self,
        device_id: str,
        section_prefix: str,
        stat_key: str,
    ) -> list[tuple[str, str]]:
        """Return ``(statistic_id, reset_period)`` of sensors fed by one metric."""
        # Local import: descriptions import the entity layer, which imports
        # this module.
        from .descriptions import STAT_DESCRIPTIONS  # ruff: ignore[import-outside-top-level]

        registry = er.async_get(self.hass)
        targets: list[tuple[str, str]] = []
        for description in STAT_DESCRIPTIONS:
            period = description.reset_period
            if period is None:
                continue
            primary = (
                description.stat_key == stat_key
                and description.section == f"{section_prefix}_{period}"
            )
            # A day sensor whose documented alternate source is this metric
            # needs the same history. Matching only the primary section left
            # "Netzbezug heute", "Hauslast heute" and the battery flow days
            # without any backfill and every home_trends day "unmapped".
            alternate = period == DATE_TYPE_DAY and any(
                fallback_key == stat_key
                and fallback_section in {section_prefix, f"{section_prefix}_{period}"}
                for fallback_section, fallback_key in description.fallback_sources
            )
            if not (primary or alternate):
                continue
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{device_id}_{description.key}"
            )
            if entity_id is not None:
                targets.append((entity_id, period))
        return targets

    def _period_reset_ts(self, hour_ts: float, reset_period: str) -> float:
        """Return the local start of the period containing one hour (UTC s)."""
        local = datetime.fromtimestamp(hour_ts, self._local_timezone()).date()
        if reset_period == DATE_TYPE_WEEK:
            local -= timedelta(days=local.weekday())
        elif reset_period == DATE_TYPE_MONTH:
            local = local.replace(day=1)
        elif reset_period == DATE_TYPE_YEAR:
            local = local.replace(month=1, day=1)
        return self._local_statistic_start(local).timestamp()

    async def _async_reconcile_statistic_day(
        self,
        statistic_id: str,
        hours: list[float],
        hourly_energy: dict[float, float],
        *,
        reset_period: str = DATE_TYPE_DAY,
    ) -> int:
        """Rewrite one closed day of a native period energy sensor.

        Plan: ``util.plan_statistic_day_reconcile``. Rows go into the sensor's
        own statistic (``source="recorder"``); later rows shift by the corrected
        day total with HA's adjust API (hourly and 5-minute rows, the same as
        "Adjust sum" in developer tools), so no later hour changes its increase.
        """
        recorder = get_instance(self.hass)
        first, last = hours[0], hours[-1] + 3600

        def _load() -> tuple[str | None, dict[float, StatisticRow], bool]:
            with session_scope(session=recorder.get_session()) as session:
                meta = (
                    session
                    .query(StatisticsMeta.id, StatisticsMeta.unit_of_measurement)
                    .filter(StatisticsMeta.statistic_id == statistic_id)
                    .first()
                )
                if meta is None:
                    # This path is selected for native kWh targets. The import
                    # below creates their metadata together with the first rows.
                    return UnitOfEnergy.KILO_WATT_HOUR, {}, True
                base = session.query(
                    Statistics.start_ts,
                    Statistics.sum,
                    Statistics.state,
                    Statistics.last_reset_ts,
                ).filter(Statistics.metadata_id == meta[0], Statistics.sum.is_not(None))
                found = [
                    *base.filter(
                        Statistics.start_ts >= first, Statistics.start_ts < last
                    ).all(),
                    *base
                    .filter(Statistics.start_ts < first)
                    .order_by(Statistics.start_ts.desc())
                    .limit(1)
                    .all(),
                    *base
                    .filter(Statistics.start_ts >= last)
                    .order_by(Statistics.start_ts)
                    .limit(1)
                    .all(),
                ]
                return (
                    meta[1],
                    {
                        float(start): StatisticRow(float(total), state, reset)
                        for start, total, state, reset in found
                        if start is not None and total is not None
                    },
                    False,
                )

        # Earlier days' imports and adjusts are queued recorder tasks; read
        # only committed sums, or this day's shift is computed from stale rows.
        await recorder.async_block_till_done()
        unit, existing, initialize_empty = await recorder.async_add_executor_job(_load)
        if unit != UnitOfEnergy.KILO_WATT_HOUR:
            return 0
        if not existing and not initialize_empty:
            # Metadata may already own 5-minute rows before hourly compilation.
            # Defer instead of resetting their cumulative baseline to zero.
            message = f"Waiting for hourly history of {statistic_id}"
            raise JackeryStatisticHistoryPendingError(message)
        plan = plan_statistic_day_reconcile(
            hours,
            hourly_energy,
            existing,
            lambda hour: self._period_reset_ts(hour, reset_period),
            initialize_empty=initialize_empty,
        )
        if plan.rows:
            async_import_statistics(
                self.hass,
                {
                    "mean_type": StatisticMeanType.NONE,
                    "has_sum": True,
                    "name": None,
                    "source": "recorder",
                    "statistic_id": statistic_id,
                    "unit_class": EnergyConverter.UNIT_CLASS,
                    "unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR,
                },
                cast("list[StatisticData]", plan.rows),
            )
        if plan.shift_start is not None:
            recorder.async_adjust_statistics(
                statistic_id,
                datetime.fromtimestamp(plan.shift_start, UTC),
                plan.shift,
                UnitOfEnergy.KILO_WATT_HOUR,
            )
        return len(plan.rows)

    async def _import_collected_repair_buckets(
        self,
        *,
        device_id: str,
        name_prefix: str,
        collected: dict[tuple[str, str, date], dict[str, Any]],
        period_meta_by_type: dict[str, tuple[str, str]],
        to_date: date,
    ) -> tuple[int, int]:
        """Import closed App periods into their native Recorder sensor series."""
        del name_prefix, period_meta_by_type
        repaired = 0
        failed = 0
        for (section_prefix, date_type, _period_start), source in collected.items():
            section = f"{section_prefix}_{date_type}"
            for metric_section, stat_key, _metric_key, _label in APP_CHART_STAT_METRICS:
                if metric_section != section_prefix:
                    continue
                points = trend_series_points(
                    source,
                    section,
                    stat_key,
                    today=to_date,
                )
                targets = [
                    statistic_id
                    for statistic_id, reset_period in self._energy_statistic_targets(
                        device_id, section_prefix, stat_key
                    )
                    if reset_period == date_type
                ]
                for point in points:
                    value = safe_float(point.value)
                    if value is None or value < 0:
                        continue
                    point_start = point.start_date
                    day = (
                        point_start.astimezone(self._local_timezone()).date()
                        if isinstance(point_start, datetime)
                        else point_start
                    )
                    day_start = self._local_statistic_start(day).timestamp()
                    day_end = self._local_statistic_start(
                        day + timedelta(days=1)
                    ).timestamp()
                    hours = [
                        float(hour)
                        for hour in range(int(day_start), int(day_end), 3600)
                    ]
                    for statistic_id in targets:
                        try:
                            repaired += await self._async_reconcile_statistic_day(
                                statistic_id,
                                hours,
                                {hours[-1]: value},
                                reset_period=date_type,
                            )
                        except RECORDER_BACKGROUND_TASK_ERRORS:
                            failed += 1
                            _LOGGER.exception(
                                "Jackery native period statistics repair failed for %s",
                                statistic_id,
                            )
        return repaired, failed

    async def _async_fill_power_statistic_day(
        self,
        statistic_id: str,
        hourly_mean_w: dict[float, float],
    ) -> int:
        """Add missing hourly power means of one closed day; return written rows.

        The Energy Dashboard's power graph reads these means. Recorded hours are
        never overwritten; min/max stay empty because the curve gives none.
        """
        recorder = get_instance(self.hass)
        first, last = min(hourly_mean_w), max(hourly_mean_w) + 3600

        def _load() -> tuple[str | None, set[float]]:
            with session_scope(session=recorder.get_session()) as session:
                meta = (
                    session
                    .query(StatisticsMeta.id, StatisticsMeta.unit_of_measurement)
                    .filter(StatisticsMeta.statistic_id == statistic_id)
                    .first()
                )
                if meta is None:
                    return None, set()
                present = session.query(Statistics.start_ts).filter(
                    Statistics.metadata_id == meta[0],
                    Statistics.mean.is_not(None),
                    Statistics.start_ts >= first,
                    Statistics.start_ts < last,
                )
                return meta[1], {
                    float(start) for (start,) in present.all() if start is not None
                }

        unit, present = await recorder.async_add_executor_job(_load)
        if unit != UnitOfPower.WATT:
            return 0
        rows = [
            {"start": datetime.fromtimestamp(hour, UTC), "mean": mean}
            for hour, mean in sorted(hourly_mean_w.items())
            if hour not in present
        ]
        if rows:
            async_import_statistics(
                self.hass,
                {
                    "mean_type": StatisticMeanType.ARITHMETIC,
                    "has_sum": False,
                    "name": None,
                    "source": "recorder",
                    "statistic_id": statistic_id,
                    "unit_class": PowerConverter.UNIT_CLASS,
                    "unit_of_measurement": UnitOfPower.WATT,
                },
                cast("list[StatisticData]", rows),
            )
        return len(rows)

    async def _async_import_historical_day_chart_statistics_for_device(
        self,
        *,
        device_id: str,
        payload: dict[str, Any],
        section_sources: dict[str, dict[str, Any]],
    ) -> tuple[bool | None, int]:
        """Fill the energy sensors' missing hours of one closed day.

        Only hours that ended at least two hours ago are used, so the
        recorder's own compile of the previous hour is never raced.
        """
        del payload
        historical_payload = self._historical_day_payload_from_sources(section_sources)
        if not historical_payload:
            return None, 0
        now = self._local_now()
        newest_hour = now.timestamp() - 2 * 3600
        imported_rows = 0
        handled = False
        for section_prefix, stat_key, metric_key, _label in APP_CHART_STAT_METRICS:
            points = self._day_chart_points_for_metric(
                device_id=device_id,
                payload=historical_payload,
                section_prefix=section_prefix,
                stat_key=stat_key,
                metric_key=metric_key,
                bucket_minutes=60,
                now=now,
                use_local_day_guard=False,
            )
            hourly_energy: dict[float, float] = {}
            for point in points:
                value = safe_float(point.value)
                if value is not None and point.start_date.date() < now.date():
                    start = self._local_statistic_start(point.start_date)
                    hourly_energy[start.timestamp()] = value
            if not hourly_energy:
                continue
            day = datetime.fromtimestamp(
                min(hourly_energy), self._local_timezone()
            ).date()
            day_start = self._local_statistic_start(day).timestamp()
            day_end = self._local_statistic_start(day + timedelta(days=1)).timestamp()
            if day_end > newest_hour:
                continue
            hours = [float(hour) for hour in range(int(day_start), int(day_end), 3600)]
            for statistic_id, reset_period in self._energy_statistic_targets(
                device_id, section_prefix, stat_key
            ):
                # Week/month/year sensors carry a state across days: after an
                # outage their first recorded hour already holds the missing
                # day, so only daily sensors are rewritten from day curves.
                if reset_period != DATE_TYPE_DAY:
                    continue
                handled = True
                imported_rows += await self._async_reconcile_statistic_day(
                    statistic_id, hours, hourly_energy
                )
            power_key = _POWER_SENSOR_BY_CHART_METRIC.get(metric_key)
            power_id = power_key and er.async_get(self.hass).async_get_entity_id(
                "sensor", DOMAIN, f"{device_id}_{power_key}"
            )
            if power_id:
                # One hourly bucket's kWh is that hour's mean power in kW.
                imported_rows += await self._async_fill_power_statistic_day(
                    power_id,
                    {hour: kwh * 1000 for hour, kwh in hourly_energy.items()},
                )
        return (True if handled else None), imported_rows

    async def _async_import_month_chart_day(
        self,
        candidate: _HttpDayBackfillCandidate,
        progress: _HttpDayBackfillProgress,
    ) -> bool | None:
        """Fill a day without any curve from its month-chart kWh bucket.

        Day curves end ~90 days back; the month chart still carries one kWh
        value per day back to commissioning (ENERGY_F0_EVIDENCE_2026-09-24.md).
        No hourly shape is invented: the day's energy is booked in its last
        hour, where the day total is known.
        """
        day = candidate.target_day
        key = (
            candidate.device_id,
            candidate.section_prefix,
            day.replace(day=1).isoformat(),
        )
        source = progress.month_sources.get(key)
        if source is None:
            progress.requests += 1
            request = self._historical_app_chart_request(
                {
                    "device_id": candidate.device_id,
                    "system_id": self._system_id_from_payload(
                        candidate.device_id, candidate.payload
                    ),
                    "ct_device_id": self._smart_meter_accessory_device_id(
                        candidate.payload
                    ),
                    "section_prefix": candidate.section_prefix,
                    "date_type": DATE_TYPE_MONTH,
                    "period_start": day.replace(day=1),
                },
                app_month_request_kwargs(day.year, day.month),
            )
            source = {}
            if request is not None:
                try:
                    fetched = await request()
                except (TimeoutError, HomeAssistantError, JackeryError) as err:
                    _LOGGER.debug(
                        "Jackery month chart %s for %s (%s) failed: %s",
                        candidate.section_prefix,
                        candidate.device_id,
                        key[2],
                        exception_debug_message(err),
                    )
                else:
                    source = fetched if isinstance(fetched, dict) else {}
            progress.month_sources[key] = source
        if not source:
            return None
        section = f"{candidate.section_prefix}_{DATE_TYPE_MONTH}"
        day_start = self._local_statistic_start(day).timestamp()
        day_end = self._local_statistic_start(day + timedelta(days=1)).timestamp()
        hours = [float(hour) for hour in range(int(day_start), int(day_end), 3600)]
        imported_rows = 0
        handled = False
        for metric_section, stat_key, _metric_key, _label in APP_CHART_STAT_METRICS:
            if metric_section != candidate.section_prefix:
                continue
            value = chart_value_for_day(source, section, stat_key, today=day)
            if value is None or value < 0:
                continue
            for statistic_id, reset_period in self._energy_statistic_targets(
                candidate.device_id, candidate.section_prefix, stat_key
            ):
                if reset_period != DATE_TYPE_DAY:
                    continue
                handled = True
                imported_rows += await self._async_reconcile_statistic_day(
                    statistic_id, hours, {hours[-1]: value}
                )
        progress.gap_filled_rows += imported_rows
        if not handled:
            return None
        candidate.day_state["source"] = "month_chart"
        return True

    def _verified_historical_day_totals(
        self,
        *,
        device_id: str,
        section_prefix: str,
        source: dict[str, Any],
    ) -> dict[str, float]:
        """Return verified kWh totals from one fetched HTTP day curve.

        This deliberately reuses the Recorder import converter.  A scalar
        without curve points therefore cannot become entity data, while an
        explicit all-zero curve remains valid corroboration for a zero day.
        """
        historical_payload = self._historical_day_payload_from_sources(
            {section_prefix: source},
        )
        now = self._local_now()
        totals: dict[str, float] = {}
        for metric_section, stat_key, metric_key, _label in APP_CHART_STAT_METRICS:
            if metric_section != section_prefix:
                continue
            points = self._day_chart_points_for_metric(
                device_id=device_id,
                payload=historical_payload,
                section_prefix=section_prefix,
                stat_key=stat_key,
                metric_key=metric_key,
                bucket_minutes=60,
                now=now,
                use_local_day_guard=False,
                require_complete_day=True,
            )
            if points:
                totals[stat_key] = round(sum(point.value for point in points), 5)
        return totals

    def _merge_verified_day_totals_update(
        self,
        updates: dict[str, dict[str, Any]],
        *,
        day_totals: dict[str, float],
        **window: Unpack[_VerifiedDayWindow],
    ) -> None:
        """Merge verified totals for one completed day into a batched update."""
        device_id = window["device_id"]
        target_day = window["target_day"]
        section_prefix = window["section_prefix"]
        today = window["today"]
        window_start = min(today.replace(month=1, day=1), window["week_start"])
        if not window_start <= target_day < today:
            return
        if not day_totals:
            return

        device_days = updates.get(device_id)
        if device_days is None:
            current_payload = (self.data or {}).get(device_id)
            current_days = (
                current_payload.get(PAYLOAD_VERIFIED_DAY_STATISTICS)
                if isinstance(current_payload, dict)
                else None
            )
            device_days = {
                day_key: copy.deepcopy(day_value)
                for day_key, day_value in (
                    current_days.items() if isinstance(current_days, dict) else ()
                )
                if window_start.isoformat() <= day_key < today.isoformat()
                and isinstance(day_value, dict)
            }
            updates[device_id] = device_days

        target_sources = device_days.setdefault(target_day.isoformat(), {})
        if isinstance(target_sources, dict):
            retained_totals = target_sources.get(section_prefix)
            target_sources[section_prefix] = {
                **(retained_totals if isinstance(retained_totals, dict) else {}),
                **day_totals,
            }

    @staticmethod
    def _cached_verified_day_totals(
        day_state: dict[str, Any],
        section_prefix: str,
    ) -> dict[str, float]:
        """Read only finite, nonnegative totals certified by the current rule."""
        if (
            day_state.get("verified_totals_rule")
            != _STATISTICS_HTTP_VERIFIED_TOTALS_RULE
        ):
            return {}
        cached_totals = day_state.get(_STATISTICS_HTTP_VERIFIED_TOTALS)
        if not isinstance(cached_totals, dict):
            return {}
        expected_keys = {
            stat_key
            for metric_section, stat_key, _metric_key, _label in APP_CHART_STAT_METRICS
            if metric_section == section_prefix
        }
        return {
            key: value
            for key, raw_value in cached_totals.items()
            if key in expected_keys
            if (value := safe_float(raw_value)) is not None and value >= 0
        }

    def _record_verified_day_totals_update(
        self,
        updates: dict[str, dict[str, Any]],
        *,
        source: dict[str, Any],
        day_state: dict[str, Any],
        **window: Unpack[_VerifiedDayWindow],
    ) -> dict[str, float]:
        """Convert and retain one completed HTTP day for period verification."""
        device_id = window["device_id"]
        target_day = window["target_day"]
        section_prefix = window["section_prefix"]
        today = window["today"]
        day_totals = self._verified_historical_day_totals(
            device_id=device_id,
            section_prefix=section_prefix,
            source=source,
        )
        if day_totals:
            day_totals = {
                **self._cached_verified_day_totals(day_state, section_prefix),
                **day_totals,
            }
        self._merge_verified_day_totals_update(
            updates,
            day_totals=day_totals,
            **window,
        )
        if day_totals and target_day < today:
            # Persist the small derived totals alongside the source/day queue.
            # On restart, an already-imported Recorder bucket can restore
            # entity data without another cloud request.
            day_state[_STATISTICS_HTTP_VERIFIED_TOTALS] = day_totals
            day_state["verified_totals_rule"] = _STATISTICS_HTTP_VERIFIED_TOTALS_RULE
        return day_totals

    def _restore_or_reopen_imported_day_totals(
        self,
        updates: dict[str, dict[str, Any]],
        *,
        state_status: BackfillStatus,
        day_state: dict[str, Any],
        **window: Unpack[_VerifiedDayWindow],
    ) -> tuple[bool, bool, bool]:
        """Restore cached totals without reopening an idempotent successful import.

        Returns ``(skip_candidate, state_changed, has_verified_totals)``.
        """
        target_day = window["target_day"]
        section_prefix = window["section_prefix"]
        today = window["today"]
        in_completed_window = (
            min(today.replace(month=1, day=1), window["week_start"])
            <= target_day
            < today
        )
        usable_totals = (
            self._cached_verified_day_totals(day_state, section_prefix)
            if in_completed_window
            else {}
        )
        has_verified_totals = bool(usable_totals)
        if usable_totals:
            self._merge_verified_day_totals_update(
                updates,
                day_totals=usable_totals,
                **window,
            )
        return state_status is BackfillStatus.IMPORTED, False, has_verified_totals

    def _statistics_backfill_should_stop(self) -> bool:
        """Return whether shutdown or the shared cycle deadline stops work."""
        deadline = getattr(self, "_statistics_backfill_deadline", None)
        return bool(getattr(self, "_shutdown_started", False)) or (
            isinstance(deadline, int | float) and time.monotonic() >= deadline
        )

    def _http_day_backfill_days_state(
        self,
        device_id: str,
        section_prefix: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return normalized persistent state for one day source."""
        device_state = self._statistics_backfill_device_state(device_id)
        queue_state = device_state.setdefault("http_day_backfill", {})
        if not isinstance(queue_state, dict):
            queue_state = {}
            device_state["http_day_backfill"] = queue_state
        sources_state = queue_state.setdefault("sources", {})
        if not isinstance(sources_state, dict):
            sources_state = {}
            queue_state["sources"] = sources_state
        source_state = sources_state.setdefault(section_prefix, {})
        if not isinstance(source_state, dict):
            source_state = {}
            sources_state[section_prefix] = source_state
        days_state = source_state.setdefault("days", {})
        if not isinstance(days_state, dict):
            days_state = {}
            source_state["days"] = days_state
        if source_state.get("curve_rule") != _HTTP_DAY_CURVE_IMPORT_RULE:
            # Days imported while curves were shrunk to a lagging smaller
            # scalar are re-read once; the idempotent upsert rewrites only
            # changed buckets.
            for day_key, day_state in days_state.items():
                if (
                    isinstance(day_state, dict)
                    and day_state.get("status") == BackfillStatus.IMPORTED
                ):
                    days_state[day_key] = {"status": BackfillStatus.PENDING.value}
            source_state["curve_rule"] = _HTTP_DAY_CURVE_IMPORT_RULE
        if source_state.get("empty_rule") != _HTTP_DAY_EMPTY_IMPORT_RULE:
            # Live 2026-09-28: days checked as "empty" by the previous code
            # waited a full day before the month-chart source could fill them.
            for day_state in days_state.values():
                if isinstance(day_state, dict) and day_state.get("status") in {
                    "empty",
                    "unmapped",
                }:
                    day_state.pop("checked_date", None)
            source_state["empty_rule"] = _HTTP_DAY_EMPTY_IMPORT_RULE
        return source_state, days_state

    @staticmethod
    def _http_day_totals_verification_candidate(
        progress: _HttpDayBackfillProgress,
        candidate: _HttpDayBackfillCandidate,
        today: date,
        now_epoch: float,
    ) -> _HttpDayBackfillCandidate | None:
        """Select old completed imports without reopening Recorder work."""
        state = candidate.day_state
        window_start = min(
            today.replace(month=1, day=1), today - timedelta(days=today.weekday())
        )
        if not window_start <= candidate.target_day < today:
            return None
        if state.get("status") != BackfillStatus.IMPORTED.value:
            return None
        expected = {
            stat_key
            for section, stat_key, _metric, _label in APP_CHART_STAT_METRICS
            if section == candidate.section_prefix
        }
        if not expected:
            return None
        totals = JackerySolarVaultCoordinator._cached_verified_day_totals(
            state, candidate.section_prefix
        )
        if expected.issubset(totals):
            return None
        try:
            attempted_at = datetime.fromisoformat(state["totals_last_attempt_at"])
            if (
                attempted_at.tzinfo is not None
                and now_epoch - attempted_at.timestamp()
                < _STATISTICS_HTTP_BACKFILL_INTERVAL_SEC
            ):
                return None
        except (KeyError, TypeError, ValueError):  # fmt: skip
            pass
        progress.pending_sources += 1
        return candidate

    def _http_day_backfill_candidate(
        self,
        progress: _HttpDayBackfillProgress,
        candidate: _HttpDayBackfillCandidate,
        *,
        week_start: date,
        today: date,
        now_epoch: float,
    ) -> _HttpDayBackfillCandidate | None:
        """Select missing days, retaining completed imports and startup progress."""
        day_state = candidate.day_state
        next_day = candidate.target_day + timedelta(days=1)
        ready_epoch = self._local_statistic_start(next_day).timestamp() + 2 * 3600
        if now_epoch < ready_epoch:
            return None
        if progress.verification_only:
            return self._http_day_totals_verification_candidate(
                progress, candidate, today, now_epoch
            )
        key = (
            candidate.device_id,
            candidate.section_prefix,
            candidate.target_day.isoformat(),
        )
        startup = getattr(self, "_statistics_startup_sync_pending", False)
        visited: set[tuple[str, str, str]] = getattr(
            self, "_statistics_startup_fetched", set()
        )
        if startup and key in visited:
            return None
        status = _normalize_backfill_status(day_state.get("status"), closed=True)
        skip, changed, _ = self._restore_or_reopen_imported_day_totals(
            progress.verified_day_updates,
            state_status=status,
            day_state=day_state,
            device_id=candidate.device_id,
            target_day=candidate.target_day,
            section_prefix=candidate.section_prefix,
            week_start=week_start,
            today=today,
        )
        progress.state_changed |= changed
        checked_today = (
            day_state.get("status") in {"empty", "unmapped"}
            and day_state.get("checked_date") == today.isoformat()
        )
        attempted_before_ready = False
        if checked_today:
            try:
                attempted_at = datetime.fromisoformat(day_state["last_attempt_at"])
                attempted_before_ready = (
                    attempted_at.tzinfo is not None
                    and attempted_at.timestamp() < ready_epoch
                )
            except (KeyError, TypeError, ValueError):  # fmt: skip
                pass
        if skip or (checked_today and not attempted_before_ready):
            return None
        day_state["status"] = BackfillStatus.PENDING.value
        day_state.pop(_STATISTICS_HTTP_RETRY_AFTER_EPOCH, None)
        day_state.pop(_STATISTICS_HTTP_EMPTY_DEFERRALS, None)
        progress.state_changed = True
        progress.pending_sources += 1
        return candidate

    def _collect_http_day_backfill_candidates(
        self,
        snapshot: dict[str, dict[str, Any]],
        target_days: list[date],
        *,
        today: date,
        now_epoch: float,
        progress: _HttpDayBackfillProgress,
    ) -> list[_HttpDayBackfillCandidate]:
        """Build the persistent day queue without issuing HTTP requests."""
        week_start = today - timedelta(days=today.weekday())
        candidates: list[_HttpDayBackfillCandidate] = []
        for device_id in sorted(snapshot, key=str):
            payload = snapshot[device_id]
            for section_prefix in self._historical_day_source_prefixes(
                device_id,
                payload,
            ):
                _, days_state = self._http_day_backfill_days_state(
                    device_id,
                    section_prefix,
                )
                for target_day in target_days:
                    target_key = target_day.isoformat()
                    day_state = days_state.setdefault(target_key, {})
                    if not isinstance(day_state, dict):
                        day_state = {}
                        days_state[target_key] = day_state
                    attempt_key = (
                        "totals_last_attempt_at"
                        if progress.verification_only
                        else "last_attempt_at"
                    )
                    last_attempt = str(day_state.get(attempt_key) or "")
                    candidate = self._http_day_backfill_candidate(
                        progress,
                        _HttpDayBackfillCandidate(
                            priority=(0 if week_start <= target_day < today else 1),
                            attempted=int(bool(last_attempt)),
                            last_attempt=last_attempt,
                            target_day=target_day,
                            attempts=0,
                            device_id=str(device_id),
                            section_prefix=section_prefix,
                            payload=payload,
                            day_state=day_state,
                            days_state=days_state,
                        ),
                        week_start=week_start,
                        today=today,
                        now_epoch=now_epoch,
                    )
                    if candidate is not None:
                        candidates.append(candidate)
        candidates.sort(
            key=lambda candidate: (
                candidate.attempted,
                candidate.last_attempt,
                candidate.priority,
                candidate.target_day.toordinal(),
                candidate.attempts,
                candidate.device_id,
                candidate.section_prefix,
            )
        )
        progress.actionable_sources = len(candidates)
        return candidates

    async def _async_verify_imported_day_totals(
        self,
        candidate: _HttpDayBackfillCandidate,
        progress: _HttpDayBackfillProgress,
        *,
        week_start: date,
        today: date,
    ) -> bool:
        """Recover certified entity totals with no Recorder import or status rewrite."""
        progress.requests += 1
        status, source = await self._async_fetch_historical_day_chart_source(
            device_id=candidate.device_id,
            payload=candidate.payload,
            target_day=candidate.target_day,
            section_prefix=candidate.section_prefix,
        )
        state = candidate.day_state
        state["totals_last_attempt_at"] = utc_now().isoformat()
        progress.state_changed = True
        if status not in {"fetched", "empty_ambiguous"}:
            state["totals_last_error"] = status
            progress.rate_limited = status == "rate_limited"
            progress.stopped = status in {"rate_limited", "auth_error"}
            return progress.stopped
        totals = self._record_verified_day_totals_update(
            progress.verified_day_updates,
            device_id=candidate.device_id,
            target_day=candidate.target_day,
            section_prefix=candidate.section_prefix,
            source=source,
            day_state=state,
            week_start=week_start,
            today=today,
        )
        state["totals_checked_date"] = today.isoformat()
        state["totals_last_error"] = None if totals else "incomplete_day_curve"
        if totals:
            progress.source_days += 1
            progress.successful_devices.add(candidate.device_id)
        else:
            progress.unmapped_sources += 1
        progress.pending_sources -= 1
        progress.actionable_sources -= 1
        progress.terminal_transitions += 1
        await asyncio.sleep(0)
        return False

    async def _async_process_http_day_backfill_candidate(
        self,
        candidate: _HttpDayBackfillCandidate,
        progress: _HttpDayBackfillProgress,
        *,
        week_start: date,
        today: date,
    ) -> bool:
        """Fetch one day once and retain usable data independently of scalar totals."""
        progress.requests += 1
        state = candidate.day_state
        status, source = await self._async_fetch_historical_day_chart_source(
            device_id=candidate.device_id,
            payload=candidate.payload,
            target_day=candidate.target_day,
            section_prefix=candidate.section_prefix,
        )
        state.update({
            "last_attempt_at": utc_now().isoformat(),
            "status": BackfillStatus.PENDING.value,
        })
        state.pop(_STATISTICS_HTTP_RETRY_AFTER_EPOCH, None)
        state.pop(_STATISTICS_HTTP_EMPTY_DEFERRALS, None)
        progress.state_changed = True
        if status not in {"fetched", "empty_ambiguous"}:
            state["last_error"] = status
            progress.rate_limited = status == "rate_limited"
            progress.stopped = status in {"rate_limited", "auth_error"}
            return progress.stopped
        imported = progress.gap_filled_rows
        ok: bool | None = False
        if status == "fetched":
            progress.source_days += 1
            state["unimported_source"] = source
            self._record_verified_day_totals_update(
                progress.verified_day_updates,
                device_id=candidate.device_id,
                target_day=candidate.target_day,
                section_prefix=candidate.section_prefix,
                source=source,
                day_state=state,
                week_start=week_start,
                today=today,
            )
            (
                ok,
                imported,
            ) = await self._async_import_historical_day_chart_statistics_for_device(
                device_id=candidate.device_id,
                payload=candidate.payload,
                section_sources={candidate.section_prefix: source},
            )
            progress.gap_filled_rows += imported
            if ok is not True:
                # Keep the fetched source available for inspection and a later fill.
                state["unimported_source"] = source
                if ok is False:
                    state["last_error"] = "recorder_error"
                    return False
        else:
            ok = await self._async_import_month_chart_day(candidate, progress)
            imported = progress.gap_filled_rows - imported
        state["status"] = (
            BackfillStatus.IMPORTED.value
            if ok
            else "unmapped"
            if status == "fetched"
            else "empty"
        )
        state["checked_date"] = today.isoformat()
        if state["status"] == "unmapped":
            state["last_error"] = "no_mapped_points"
            progress.unmapped_sources += 1
        else:
            state.pop("last_error", None)
        if ok:
            state["imported_rows"] = imported
            state["completed_at"] = utc_now().isoformat()
            state.pop("unimported_source", None)
            progress.successful_devices.add(candidate.device_id)
        else:
            state.pop("completed_at", None)
            progress.empty_sources += int(state["status"] == "empty")
        visited = getattr(self, "_statistics_startup_fetched", None)
        if visited is None:
            visited = self._statistics_startup_fetched = set()
        visited.add((
            candidate.device_id,
            candidate.section_prefix,
            candidate.target_day.isoformat(),
        ))
        progress.pending_sources -= 1
        progress.actionable_sources -= 1
        progress.terminal_transitions += 1
        await asyncio.sleep(0)
        return False

    async def _async_process_http_day_backfill_candidates(
        self,
        candidates: list[_HttpDayBackfillCandidate],
        progress: _HttpDayBackfillProgress,
        *,
        request_budget: int | None,
        week_start: date,
        today: date,
    ) -> None:
        """Process all selected days; honour explicit caller limits only."""
        process = (
            self._async_verify_imported_day_totals
            if progress.verification_only
            else self._async_process_http_day_backfill_candidate
        )
        for candidate in (
            candidates
            if request_budget is None
            else candidates[: max(0, request_budget)]
        ):
            if self._statistics_backfill_should_stop():
                break
            try:
                stopped = await process(
                    candidate,
                    progress,
                    week_start=week_start,
                    today=today,
                )
            except JackeryStatisticHistoryPendingError as err:
                candidate.day_state["last_error"] = str(err)
                progress.state_changed = True
                continue
            if stopped:
                break

    async def _async_finalize_http_day_backfill(
        self,
        progress: _HttpDayBackfillProgress,
    ) -> dict[str, Any]:
        """Publish verified totals, persist state, and record day diagnostics."""
        target_days = progress.target_days
        if progress.verified_day_updates:
            self._push_partial_update({
                device_id: {PAYLOAD_VERIFIED_DAY_STATISTICS: device_days}
                for device_id, device_days in progress.verified_day_updates.items()
            })
        if progress.state_changed:
            await self._async_save_statistics_backfill_state()
        if progress.verification_only:
            verification_result = {
                "requests": progress.requests,
                "source_days": progress.source_days,
                "pending_sources": progress.pending_sources,
                "actionable_sources": progress.actionable_sources,
                "rate_limited": progress.rate_limited,
                "stopped": progress.stopped,
                "unmapped_sources": progress.unmapped_sources,
            }
            self._statistics_import_diagnostics["last_http_totals_verification"] = {
                "checked_at": utc_now().isoformat(),
                **verification_result,
            }
            return verification_result
        backfill_had_source = progress.source_days > 0 and bool(
            progress.successful_devices
        )
        retry_after_sec = (
            _STATISTICS_HTTP_BACKFILL_INTERVAL_SEC
            if backfill_had_source
            else _STATISTICS_HTTP_BACKFILL_RETRY_SEC
        )
        self._last_statistics_http_backfill_monotonic = (
            progress.now_monotonic
            - _STATISTICS_HTTP_BACKFILL_INTERVAL_SEC
            + retry_after_sec
        )
        result: dict[str, Any] = {
            "gap_filled_rows": progress.gap_filled_rows,
            "entity_imported_rows": 0,
            "entity_failed_rows": 0,
            "source_days": progress.source_days,
            "successful_devices": len(progress.successful_devices),
            "requests": progress.requests,
            "terminal_transitions": progress.terminal_transitions,
            "pending_sources": progress.pending_sources,
            "actionable_sources": progress.actionable_sources,
            "rate_limited": progress.rate_limited,
            "stopped": progress.stopped,
            "empty_sources": progress.empty_sources,
            "unmapped_sources": progress.unmapped_sources,
        }
        self._statistics_import_diagnostics.update({
            "last_http_backfill_checked_at": utc_now().isoformat(),
            "last_http_backfill_forced": progress.force,
            "last_http_backfill_window_days": progress.window_days,
            "last_http_backfill_include_current_year": (progress.include_current_year),
            "last_http_backfill_day_count": len(target_days),
            "last_http_backfill_oldest_day": (
                target_days[0].isoformat() if target_days else None
            ),
            "last_http_backfill_newest_day": (
                target_days[-1].isoformat() if target_days else None
            ),
            "last_http_backfill_status": (
                "unmapped"
                if progress.unmapped_sources
                else "empty"
                if progress.empty_sources
                else "completed"
                if progress.pending_sources == 0
                else ("progress" if progress.terminal_transitions else "pending")
            ),
            "last_http_backfill_gap_filled_rows": progress.gap_filled_rows,
            "last_http_backfill_entity_imported_rows": 0,
            "last_http_backfill_entity_failed_rows": 0,
            "last_http_backfill_source_days": progress.source_days,
            "last_http_backfill_successful_device_count": len(
                progress.successful_devices
            ),
            "last_http_backfill_requests": progress.requests,
            "last_http_backfill_terminal_transitions": (progress.terminal_transitions),
            "last_http_backfill_pending_sources": progress.pending_sources,
            "last_http_backfill_actionable_sources": progress.actionable_sources,
            "last_http_backfill_rate_limited": progress.rate_limited,
            "next_http_backfill_allowed_in_seconds": retry_after_sec,
        })
        return result

    async def _async_http_backfill_recent_day_statistics(
        self,
        snapshot: dict[str, dict[str, Any]],
        **options: Unpack[_HttpDayBackfillOptions],
    ) -> dict[str, Any]:
        """Fill every selected missing historical day."""
        force = options.get("force", False)
        window_days = options.get("window_days", _STATISTICS_HTTP_BACKFILL_WINDOW_DAYS)
        include_current_year = options.get("include_current_year", False)
        request_budget = options.get("request_budget")
        verification_only = options.get("verification_only", False)
        diag = self._statistics_import_diagnostics
        now_monotonic = time.monotonic()
        since_last = now_monotonic - self._last_statistics_http_backfill_monotonic
        if not force and since_last < _STATISTICS_HTTP_BACKFILL_INTERVAL_SEC:
            diag["last_http_backfill_status"] = "throttled"
            diag["next_http_backfill_allowed_in_seconds"] = round(
                _STATISTICS_HTTP_BACKFILL_INTERVAL_SEC - since_last,
                3,
            )
            return {
                "gap_filled_rows": 0,
                "entity_imported_rows": 0,
                "entity_failed_rows": 0,
                "source_days": 0,
                "successful_devices": 0,
                "requests": 0,
                "terminal_transitions": 0,
                "pending_sources": 0,
            }

        await self._async_ensure_statistics_backfill_state_loaded()
        today = self._local_today()
        target_days = self._statistics_http_backfill_dates(
            today,
            window_days=window_days,
            include_current_year=include_current_year,
        )
        if include_current_year:
            first_day = self._statistics_history_start(snapshot, today)
            target_days = [
                first_day + timedelta(days=offset)
                for offset in range((today - first_day).days)
            ]
        progress = _HttpDayBackfillProgress(
            target_days=target_days,
            force=force,
            window_days=window_days,
            include_current_year=include_current_year,
            now_monotonic=now_monotonic,
            verification_only=verification_only,
        )
        candidates = self._collect_http_day_backfill_candidates(
            snapshot,
            target_days,
            today=today,
            now_epoch=time.time(),
            progress=progress,
        )
        week_start = today - timedelta(days=today.weekday())
        await self._async_process_http_day_backfill_candidates(
            candidates,
            progress,
            request_budget=request_budget,
            week_start=week_start,
            today=today,
        )

        return await self._async_finalize_http_day_backfill(progress)

    def _statistics_history_start(
        self,
        snapshot: dict[str, dict[str, Any]],
        today: date,
    ) -> date:
        """Include earlier device records and persisted history across year changes."""
        starts: list[date] = []
        for device_id, payload in snapshot.items():
            for metadata in (payload.get("device"), payload.get("system")):
                if not isinstance(metadata, dict):
                    continue
                try:
                    created = parse_utc_datetime(metadata.get("createTime", "")).date()
                except (TypeError, ValueError, OverflowError, OSError):  # fmt: skip
                    continue
                if date(1970, 1, 1) < created <= today:
                    starts.append(created)
            state = self._statistics_backfill_device_state(device_id)
            for queue_name in ("http_day_backfill", "http_period_backfill"):
                queue = state.get(queue_name)
                if not isinstance(queue, dict):
                    continue
                sources = queue.get("sources")
                if not isinstance(sources, dict):
                    continue
                period_maps = (
                    periods
                    for source in sources.values()
                    if isinstance(source, dict)
                    for periods in source.values()
                    if isinstance(periods, dict)
                )
                for periods in period_maps:
                    imported_dates = (
                        key
                        for key, bucket in periods.items()
                        if isinstance(bucket, dict)
                        and bucket.get("status") == "imported"
                    )
                    for key in imported_dates:
                        try:
                            recorded = date.fromisoformat(key)
                        except (TypeError, ValueError):  # fmt: skip
                            continue
                        if date(1970, 1, 1) < recorded <= today:
                            starts.append(recorded)
        return min(starts, default=today.replace(month=1, day=1))

    def _http_period_backfill_plan(
        self,
        today: date,
        *,
        from_date: date | None = None,
    ) -> tuple[tuple[str, list[date]], ...]:
        """Return enabled period ranges in queue priority order."""
        from_date = from_date or date(today.year, 1, 1)
        enabled = self._enabled_app_chart_date_types()
        return tuple(
            item
            for item in (
                (DATE_TYPE_MONTH, self._iter_calendar_months(from_date, today)),
                (
                    DATE_TYPE_YEAR,
                    [
                        date(year, 1, 1)
                        for year in self._iter_calendar_years(from_date, today)
                    ],
                ),
                (DATE_TYPE_WEEK, self._iter_calendar_weeks(from_date, today)),
            )
            if item[0] in enabled
        )

    def _http_period_backfill_sources_state(self, device_id: str) -> dict[str, Any]:
        """Return normalized persistent period-source state for one device."""
        device_state = self._statistics_backfill_device_state(device_id)
        queue_state = device_state.setdefault("http_period_backfill", {})
        if not isinstance(queue_state, dict):
            queue_state = {}
            device_state["http_period_backfill"] = queue_state
        sources = queue_state.setdefault("sources", {})
        if not isinstance(sources, dict):
            sources = {}
            queue_state["sources"] = sources
        return sources

    def _collect_http_period_backfill_candidates(
        self,
        snapshot: dict[str, dict[str, Any]],
        period_plan: tuple[tuple[str, list[date]], ...],
        *,
        today: date,
        progress: _HttpPeriodBackfillProgress,
    ) -> list[_HttpPeriodBackfillCandidate]:
        """Build the persistent queue of missing closed App periods."""
        priorities = {DATE_TYPE_MONTH: 0, DATE_TYPE_YEAR: 1, DATE_TYPE_WEEK: 2}
        prefixes = tuple(dict.fromkeys(metric[0] for metric in APP_CHART_STAT_METRICS))
        candidates: list[_HttpPeriodBackfillCandidate] = []
        startup = getattr(self, "_statistics_startup_sync_pending", False)
        visited: set[tuple[str, str, str]] = getattr(
            self, "_statistics_startup_fetched", set()
        )
        for device_id in sorted(snapshot, key=str):  # ruff: ignore[too-many-nested-blocks]
            payload = snapshot[device_id]
            sources = self._http_period_backfill_sources_state(device_id)
            for prefix in prefixes:
                prefix_state = sources.setdefault(prefix, {})
                if not isinstance(prefix_state, dict):
                    prefix_state = {}
                    sources[prefix] = prefix_state
                for date_type, starts in period_plan:
                    type_state = prefix_state.setdefault(date_type, {})
                    if not isinstance(type_state, dict):
                        type_state = {}
                        prefix_state[date_type] = type_state
                    for period_start in starts:
                        key = period_start.isoformat()
                        state = type_state.setdefault(key, {})
                        if not isinstance(state, dict):
                            state = {}
                            type_state[key] = state
                        closed = _backfill_period_is_closed(
                            date_type, period_start, today=today
                        )
                        if not closed:
                            state["period_open"] = True
                            progress.open_sources += 1
                            progress.state_changed = True
                            continue
                        visit_key = (device_id, f"{prefix}:{date_type}", key)
                        if startup and visit_key in visited:
                            continue
                        status = _normalize_backfill_status(
                            state.get("status"), closed=True
                        )
                        if not startup and state.get("period_open") is not True:
                            if status is BackfillStatus.IMPORTED:
                                continue
                            if (
                                state.get("status") in {"empty", "unmapped"}
                                and state.get("checked_date") == today.isoformat()
                            ):
                                continue
                        state.update({"status": "pending", "period_open": False})
                        state.pop(_STATISTICS_HTTP_RETRY_AFTER_EPOCH, None)
                        state.pop(_STATISTICS_HTTP_EMPTY_DEFERRALS, None)
                        progress.pending_sources += 1
                        progress.state_changed = True
                        candidates.append(
                            _HttpPeriodBackfillCandidate(
                                priority=priorities[date_type],
                                attempted=safe_int(state.get("attempts"))
                                or int(bool(state.get("last_attempt_at"))),
                                last_attempt=str(state.get("last_attempt_at") or ""),
                                period_start=period_start,
                                device_id=str(device_id),
                                section_prefix=prefix,
                                date_type=date_type,
                                payload=payload,
                                bucket_state=state,
                                type_state=type_state,
                            )
                        )
        candidates.sort(
            key=lambda item: (
                item.attempted,
                item.last_attempt,
                item.priority,
                item.period_start,
                item.device_id,
                item.section_prefix,
            )
        )
        progress.actionable_sources = len(candidates)
        return candidates

    async def _async_fetch_http_period_backfill_candidate(
        self, candidate: _HttpPeriodBackfillCandidate
    ) -> tuple[str, dict[str, Any]]:
        """Fetch one period while keeping supplementary errors isolated."""
        try:
            fetched = await self._async_fetch_historical_app_chart_source(
                device_id=candidate.device_id,
                system_id=self._system_id_from_payload(
                    candidate.device_id, candidate.payload
                ),
                ct_device_id=(
                    self._smart_meter_accessory_device_id(candidate.payload)
                    or self._smart_meter_accessory_device_id(
                        getattr(self, "_device_index", {}).get(candidate.device_id)
                        or {}
                    )
                ),
                section_prefix=candidate.section_prefix,
                date_type=candidate.date_type,
                period_start=candidate.period_start,
            )
        except JackeryAuthError:
            return "auth_error", {}
        except (TimeoutError, HomeAssistantError, JackeryError) as err:
            if _is_system_busy_error(err):
                self._statistics_rate_limit_until = (
                    time.time() + _rate_limit_retry_after_seconds(err)
                )
                return "rate_limited", {}
            return "transport_error", {}
        except Exception:  # ruff: ignore[catch-exception-or-base-exception]  # Dynamic endpoint errors remain retryable.
            return "transport_error", {}
        if isinstance(fetched, dict) and fetched:
            return "fetched", dict(fetched)
        return "empty_ambiguous", {}

    async def _async_process_http_period_backfill_candidate(
        self,
        candidate: _HttpPeriodBackfillCandidate,
        progress: _HttpPeriodBackfillProgress,
        *,
        today: date,
    ) -> bool:
        """Fetch and import one closed period; return whether the queue must stop."""
        progress.requests += 1
        state = candidate.bucket_state
        status, source = await self._async_fetch_http_period_backfill_candidate(
            candidate
        )
        state.update({
            "attempts": candidate.attempted + 1,
            "last_attempt_at": utc_now().isoformat(),
            "status": "pending",
            "period_open": False,
        })
        if status not in {"fetched", "empty_ambiguous"}:
            state["last_error"] = status
            progress.rate_limited = status == "rate_limited"
            progress.stopped = status in {"rate_limited", "auth_error"}
            return progress.stopped
        repaired = failed = 0
        if status == "fetched":
            period_meta = self._app_chart_period_meta(candidate.date_type)
            repaired, failed = await self._import_collected_repair_buckets(
                device_id=candidate.device_id,
                name_prefix=candidate.device_id,
                collected={
                    (
                        candidate.section_prefix,
                        candidate.date_type,
                        candidate.period_start,
                    ): source
                },
                period_meta_by_type=(
                    {candidate.date_type: period_meta}
                    if period_meta is not None
                    else {}
                ),
                to_date=today,
            )
        if failed:
            state.update({"last_error": "recorder_error", "unimported_source": source})
            return False
        state["status"] = (
            "imported" if repaired else "unmapped" if status == "fetched" else "empty"
        )
        state["checked_date"] = today.isoformat()
        if repaired:
            state.update({
                "imported_rows": repaired,
                "completed_at": utc_now().isoformat(),
            })
            state.pop("last_error", None)
            state.pop("unimported_source", None)
            progress.imported_sources += 1
        elif state["status"] == "unmapped":
            state.update({
                "last_error": "no_mapped_points",
                "unimported_source": source,
            })
            progress.unmapped_sources += 1
        else:
            state.pop("last_error", None)
            progress.empty_sources += 1
        visited = getattr(self, "_statistics_startup_fetched", None)
        if visited is None:
            visited = self._statistics_startup_fetched = set()
        visited.add((
            candidate.device_id,
            f"{candidate.section_prefix}:{candidate.date_type}",
            candidate.period_start.isoformat(),
        ))
        progress.pending_sources -= 1
        progress.actionable_sources -= 1
        progress.terminal_transitions += 1
        await asyncio.sleep(0)
        return False

    async def _async_http_backfill_period_statistics(
        self,
        snapshot: dict[str, dict[str, Any]],
        *,
        request_budget: int | None = None,
    ) -> dict[str, int]:
        """Advance the independent closed week/month/year HTTP queue."""
        await self._async_ensure_statistics_backfill_state_loaded()
        today = self._local_today()
        progress = _HttpPeriodBackfillProgress()
        candidates = self._collect_http_period_backfill_candidates(
            snapshot,
            self._http_period_backfill_plan(
                today, from_date=self._statistics_history_start(snapshot, today)
            ),
            today=today,
            progress=progress,
        )
        selected = (
            candidates
            if request_budget is None
            else candidates[: max(0, request_budget)]
        )
        for candidate in selected:
            if self._statistics_backfill_should_stop():
                progress.stopped = True
                break
            if await self._async_process_http_period_backfill_candidate(
                candidate, progress, today=today
            ):
                break
        if progress.state_changed:
            await self._async_save_statistics_backfill_state()
        self._statistics_import_diagnostics.update({
            "last_period_backfill_requests": progress.requests,
            "last_period_backfill_imported_sources": progress.imported_sources,
            "last_period_backfill_pending_sources": progress.pending_sources,
            "last_period_backfill_actionable_sources": progress.actionable_sources,
            "last_period_backfill_open_sources": progress.open_sources,
            "last_period_backfill_rate_limited": progress.rate_limited,
            "last_period_backfill_empty_sources": progress.empty_sources,
            "last_period_backfill_unmapped_sources": progress.unmapped_sources,
        })
        return {
            "requests": progress.requests,
            "imported_sources": progress.imported_sources,
            "terminal_transitions": progress.terminal_transitions,
            "pending_sources": progress.pending_sources,
            "actionable_sources": progress.actionable_sources,
            "open_sources": progress.open_sources,
            "rate_limited": int(progress.rate_limited),
            "stopped": int(progress.stopped),
            "empty_sources": progress.empty_sources,
            "unmapped_sources": progress.unmapped_sources,
        }

    @property
    def local_mqtt_config_diagnostics(self) -> dict[str, Any]:
        """Device-side 3046/BLE-113 configuration lifecycle."""
        return copy.deepcopy(self._local_mqtt_config_diagnostics)

    @property
    def polling_diagnostics(self) -> dict[str, Any]:
        """The latest HTTP polling/cache diagnostics."""
        return dict(self._polling_diagnostics)

    @property
    def statistics_import_diagnostics(self) -> dict[str, Any]:
        """The latest Recorder import diagnostics."""
        return dict(self._statistics_import_diagnostics)

    @property
    def local_mqtt_client(self) -> JackeryLocalMqttClient | None:
        """The local MQTT client, if active."""
        return self._local_mqtt_client

    def set_local_mqtt_client(
        self,
        client: JackeryLocalMqttClient | None,
    ) -> None:
        """Bind the independently owned direct-broker client for observations.

        The config-entry wiring owns the client's lifecycle. The coordinator
        only retains this non-owning reference so diagnostics and health
        entities inspect the same running instance that forwards frames into
        :meth:`async_handle_local_mqtt_message`.
        """
        self._local_mqtt_client = client

    def _metric_source_candidates(
        self,
        section_prefix: str,
        stat_key: str,
        metric_key: str,
    ) -> list[tuple[str, str]]:
        """Return ordered source candidates for one metric."""
        # No generic per-metric source fallbacks exist: home-energy period/day
        # curves are only equivalent when sourced from home_trends
        # (totalHomeEgy + y-series). device_home_stat is a different metric
        # family (grid-side in/out) and must not be substituted for home-energy
        # chart imports, otherwise Recorder gets false spikes.
        candidates: list[tuple[str, str]] = [(section_prefix, stat_key)]
        if metric_key == "home_energy" and self._derived_home_energy_fallback_enabled():
            candidates.append((APP_SECTION_HOME_STAT, APP_STAT_TOTAL_OUT_GRID_ENERGY))
        deduped: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            deduped.append(candidate)
        return deduped

    def _enabled_app_chart_date_types(self) -> set[str]:
        """Return App period types enabled by the entry options."""
        enabled = {DATE_TYPE_DAY}
        if config_entry_bool_option(
            self.entry, CONF_ENABLE_WEEK_STATISTICS, DEFAULT_ENABLE_WEEK_STATISTICS
        ):
            enabled.add(DATE_TYPE_WEEK)
        if config_entry_bool_option(
            self.entry, CONF_ENABLE_MONTH_STATISTICS, DEFAULT_ENABLE_MONTH_STATISTICS
        ):
            enabled.add(DATE_TYPE_MONTH)
        if config_entry_bool_option(
            self.entry, CONF_ENABLE_YEAR_STATISTICS, DEFAULT_ENABLE_YEAR_STATISTICS
        ):
            enabled.add(DATE_TYPE_YEAR)
        return enabled

    def _derived_home_energy_fallback_enabled(self) -> bool:
        """Return whether derived home-energy fallback may be used."""
        return config_entry_bool_option(
            self.entry,
            CONF_ENABLE_DERIVED_HOME_ENERGY_FALLBACK,
            DEFAULT_ENABLE_DERIVED_HOME_ENERGY_FALLBACK,
        )

    # ------------------------------------------------------------------
    # Smart Mode / AI Schedule
    # ------------------------------------------------------------------

    async def async_check_smart_mode(
        self,
        device_id: str,
        system_id: str,
    ) -> dict[str, Any]:
        """Check if smart mode is configured for a device/system.

        Calls ``/v1/device/smartMode/checkIfSet`` (POST).
        Returns ``SmartConditionData``.
        """
        self._require_home_config_context(device_id, "check smart mode")
        return await self.api.async_check_smart_mode_set(
            device_id=device_id,
            system_id=system_id,
        )

    async def async_get_smart_mode_info(self, system_id: str) -> dict[str, Any]:
        """Get smart mode configuration for a system.

        Calls ``/v1/device/smartMode/getSmartMode`` (GET).
        Returns ``SmartModeInfoData``.
        """
        return await self.api.async_get_smart_mode_info(system_id)

    async def async_get_smart_schedule_prediction(
        self,
        device_id: str,
    ) -> dict[str, Any]:
        """Get AI smart-schedule prediction for a configured device.

        Calls ``/v1/device/stat/getSmartSchedulePrediction`` (GET) using the
        systemId resolved from the coordinator payload.
        """
        payload = (self.data or {}).get(device_id) or {}
        if not self._shadow_has_home_config_context(payload):
            msg = f"smart schedule is not a Home/System feature for {device_id}"
            raise LookupError(msg)
        system_id = self._shadow_system_id(payload)
        if system_id is None:
            msg = f"missing systemId for {device_id}"
            raise LookupError(msg)
        return await self.api.async_get_smart_schedule_prediction(
            system_id=system_id,
        )

    async def async_start_smart_mode(self, system_id: str) -> None:
        """Start or enable smart mode for a system.

        Calls ``/v1/device/smartMode/startSmartMode`` (POST).
        """
        await self.api.async_start_smart_mode(system_id)

    # ------------------------------------------------------------------
    # TOU (Time-of-Use) Plan
    # ------------------------------------------------------------------

    async def async_query_tou_plan(self, device_id: str) -> dict[str, Any]:
        """Query the current TOU schedule plan for a device.

        Calls ``/v1/device/tou/queryTouPlan`` (GET).
        """
        return await self.api.async_query_tou_plan(device_id=device_id)

    async def async_save_tou_plan(
        self,
        device_id: str,
        tasks: list[dict[str, Any]],
    ) -> None:
        """Save a TOU schedule plan for a device.

        Calls ``/v1/device/tou/saveTouPlan`` (POST).
        """
        await self.api.async_save_tou_plan(device_id=device_id, tasks=tasks)
        await self.async_request_refresh()

    async def async_list_currencies(self) -> list[dict[str, Any]]:
        """List currencies supported by the Jackery HTTP API."""
        return await self.api.async_get_currency_list()

    async def async_get_device_currency(self, device_id: str) -> dict[str, Any]:
        """Get the currency payload for a configured device."""
        self._require_home_config_context(device_id, "get device currency")
        return await self.api.async_get_device_currency(device_id)

    async def async_bind_currency(self, device_id: str, currency: str) -> None:
        """Bind a currency to a configured device and refresh."""
        self._require_home_config_context(device_id, "bind device currency")
        system_id = self._resolve_system_id(device_id)
        if not system_id:
            msg = f"Cannot bind currency for {device_id}: missing systemId"
            raise UpdateFailed(msg)
        await self.api.async_bind_currency(
            currency=currency,
            device_id=device_id,
            system_id=system_id,
        )
        await self.async_request_refresh()

    async def async_list_accessories(self, device_id: str) -> list[dict[str, Any]]:
        """List smart accessories for a configured parent device."""
        self._require_home_config_context(device_id, "list accessories")
        return await self.api.async_get_accessories_list(device_id)

    async def async_check_accessories_exist(
        self,
        *,
        devices: str,
        context_device_id: str | None = None,
    ) -> dict[str, Any]:
        """Check whether account accessories exist for a device list payload."""
        if context_device_id is not None:
            self._require_home_config_context(context_device_id, "check accessories")
        return await self.api.async_check_accessories_exist(devices=devices)

    async def async_check_jackery_accessories_exist(
        self,
        *,
        device_sn_infos: str,
        context_device_id: str | None = None,
    ) -> dict[str, Any]:
        """Check Jackery accessory existence for serialized device SN info."""
        if context_device_id is not None:
            self._require_home_config_context(
                context_device_id, "check Jackery accessories"
            )
        return await self.api.async_check_jackery_accessories_exist(
            device_sn_infos=device_sn_infos,
        )

    async def async_set_accessory_name(
        self,
        *,
        accessory_id: str,
        nickname: str,
        context_device_id: str | None = None,
    ) -> None:
        """Rename a smart accessory through the Jackery HTTP API and refresh."""
        if context_device_id is not None:
            self._require_home_config_context(context_device_id, "rename accessory")
        await self.api.async_set_accessories_name(
            device_name=nickname,
            id=accessory_id,
        )
        await self.async_request_refresh()

    async def async_get_dynamic_price_login_url(
        self,
        device_id: str,
        platform_company_id: int,
    ) -> dict[str, Any]:
        """Return a dynamic-price provider login URL for a configured device."""
        self._require_home_config_context(device_id, "get dynamic price login URL")
        system_id = self._resolve_system_id(device_id)
        if not system_id:
            msg = (
                f"Cannot get dynamic price login URL for {device_id}: missing systemId"
            )
            raise UpdateFailed(msg)
        return await self.api.async_get_dynamic_price_login_url(
            platform_company_id=platform_company_id,
            system_id=system_id,
        )

    async def async_list_dynamic_price_contracts(
        self,
        *,
        customer_number: str,
        platform_company_id: int,
    ) -> list[dict[str, Any]]:
        """List dynamic-price contracts for a customer and platform."""
        return await self.api.async_get_contract_list(
            customer_number=customer_number,
            platform_company_id=platform_company_id,
        )

    async def async_save_dynamic_price_contract_auth(
        self,
        device_id: str,
        *,
        contract_id: str,
        custom_id: str,
        platform_company_id: int,
    ) -> dict[str, Any]:
        """Save dynamic-price contract authorization and refresh."""
        self._require_home_config_context(device_id, "save dynamic price contract auth")
        system_id = self._resolve_system_id(device_id)
        if not system_id:
            msg = (
                f"Cannot save dynamic price contract auth for {device_id}: "
                "missing systemId"
            )
            raise UpdateFailed(msg)
        result = await self.api.async_save_contract_auth(
            contract_id=contract_id,
            custom_id=custom_id,
            platform_company_id=platform_company_id,
            system_id=system_id,
        )
        await self.async_request_refresh()
        return result

    async def async_cancel_dynamic_price_contract_auth(
        self,
        device_id: str,
        platform_company_id: int,
    ) -> dict[str, Any]:
        """Cancel dynamic-price contract authorization and refresh."""
        self._require_home_config_context(
            device_id, "cancel dynamic price contract auth"
        )
        system_id = self._resolve_system_id(device_id)
        if not system_id:
            msg = (
                f"Cannot cancel dynamic price contract auth for {device_id}: "
                "missing systemId"
            )
            raise UpdateFailed(msg)
        result = await self.api.async_cancel_contract_auth(
            platform_company_id=platform_company_id,
            system_id=system_id,
        )
        await self.async_request_refresh()
        return result

    async def async_save_dynamic_price_location_id(
        self,
        *,
        connect_token: str,
    ) -> dict[str, Any]:
        """Save a Flatpeak dynamic-price location token and refresh."""
        result = await self.api.async_save_location_id(connect_token=connect_token)
        await self.async_request_refresh()
        return result

    async def async_query_socket_stat(
        self,
        target_device_id: str,
        *,
        date_type: str,
        begin_date: str,
        end_date: str,
        context_device_id: str | None = None,
    ) -> dict[str, Any]:
        """Query app socket chart statistics for an accessory device id."""
        if context_device_id is not None:
            self._require_home_config_context(
                context_device_id, "query socket statistics"
            )
        return await self.api.async_get_device_socket_stat(
            target_device_id,
            date_type=date_type,
            begin_date=begin_date,
            end_date=end_date,
        )

    async def async_list_country_zones(
        self,
    ) -> list[dict[str, Any]]:
        """List country/zone entries used by DIY device setup."""
        return await self.api.async_get_zone_list()

    async def async_list_grid_standards(
        self,
        *,
        country: str,
    ) -> list[dict[str, Any]]:
        """List grid-connection standards for a country code."""
        return await self.api.async_get_gcs_list(country=country)

    async def async_check_system_bound(
        self,
        *,
        bind_key: str,
        device_sn: str,
        guid: str,
    ) -> dict[str, Any]:
        """Check whether a system is already bound for bind-key/SN/GUID."""
        return await self.api.async_check_system_bound(
            bind_key=bind_key,
            device_sn=device_sn,
            guid=guid,
        )

    async def async_get_device_bluetooth_key_payload(
        self,
        *,
        device_sn: str,
        guid: str,
    ) -> dict[str, Any]:
        """Fetch the HTTP-owned Bluetooth-key payload for pairing/bootstrap code.

        The returned payload is sensitive and intentionally not exposed as a HA
        service response. Layer-5 transports only consume cached/known keys; they
        must not call this themselves.
        """
        return await self.api.async_get_device_bluetooth_key(
            device_sn=device_sn,
            guid=guid,
        )

    async def async_save_device_max_power(
        self,
        device_id: str,
        max_power: int,
    ) -> None:
        """Save the documented max-power record for a device and refresh."""
        self._require_home_config_context(device_id, "save device max power")
        accepted = await self.api.async_set_max_power(device_id, max_power)
        if not accepted:
            msg = f"Cannot save max power for {device_id}: API rejected value"
            raise HomeAssistantError(msg)
        await self.async_request_refresh()

    async def async_get_alarm_detail(
        self,
        alarm_key: str,
        *,
        context_device_id: str | None = None,
    ) -> dict[str, Any]:
        """Return detailed alarm information for an alarm key."""
        if context_device_id is not None:
            self._require_home_config_context(context_device_id, "get alarm detail")
        return await self.api.async_get_alarm_detail(alarm_key=alarm_key)

    async def async_list_notifications(
        self,
        *,
        current_time: int,
        device_sn: str,
        page_no: int,
        page_size: int,
    ) -> list[dict[str, Any]]:
        """List Jackery push notifications for the selected account."""
        return await self.api.async_get_notify_list(
            current_time=current_time,
            device_sn=device_sn,
            page_no=page_no,
            page_size=page_size,
        )

    async def async_get_unread_count(self) -> dict[str, Any]:
        """Return unread notification counts for the selected account."""
        return await self.api.async_get_unread_count()

    async def async_get_push_config(self) -> dict[str, Any]:
        """Return push-notification configuration for the selected account."""
        return await self.api.async_get_push_config()

    async def async_set_push_config(self, set_value: int) -> dict[str, Any]:
        """Set push-notification configuration for the selected account."""
        return await self.api.async_set_push_config(set=set_value)

    async def async_sync_alerts(
        self,
        *,
        content: str,
        id: str,
        context_device_id: str | None = None,
    ) -> dict[str, Any]:
        """Sync faults and alarms through the Jackery HTTP API."""
        if context_device_id is not None:
            self._require_home_config_context(context_device_id, "sync alerts")
        result = await self.api.async_sync_alerts(content=content, id=id)
        await self.async_request_refresh()
        return result

    async def async_sync_offline_statistics(
        self,
        body: Mapping[str, Any],
        *,
        context_device_id: str,
    ) -> bool:
        """Upload the supplied original device body using its owning account."""
        self._require_home_config_context(context_device_id, "sync offline statistics")
        return await self.api.async_sync_offline_statistics(body)

    async def async_query_charge_report(
        self,
        *,
        device_sn: str,
        page_index: int,
    ) -> dict[str, Any]:
        """Return charge-report history for a device serial number."""
        return await self.api.async_get_charge_report(
            device_sn=device_sn,
            page_index=page_index,
        )

    async def async_query_cutoff_stat(
        self,
        *,
        device_sn: str,
        begin_date: str,
        end_date: str,
    ) -> dict[str, Any]:
        """Return cutoff/power-outage statistics for a device serial number."""
        return await self.api.async_get_cutoff_stat(
            device_sn=device_sn,
            begin_date=begin_date,
            end_date=end_date,
        )

    async def async_query_soc_stat(self, device_id: str) -> dict[str, Any]:
        """Return SOC statistics for a configured device id."""
        return await self.api.async_get_soc_stat(device_id=device_id)

    async def async_query_carbon_stat(self, device_sn: str) -> dict[str, Any]:
        """Return carbon-offset statistics for a device serial number."""
        return await self.api.async_get_carbon_stat(device_sn=device_sn)

    async def async_query_profit_stat(self, device_id: str) -> dict[str, Any]:
        """Return profit/revenue statistics for a configured device id."""
        return await self.api.async_get_profit_stat(device_id=device_id)

    async def async_query_box_stat(
        self,
        *,
        device_sn: str,
        date_type: str,
        begin_date: str,
        end_date: str,
        key: str,
    ) -> dict[str, Any]:
        """Return generic box electricity statistics for a device serial number."""
        return await self.api.async_get_box_stat(
            device_sn=device_sn,
            date_type=date_type,
            begin_date=begin_date,
            end_date=end_date,
            key=key,
        )

    async def async_check_app_version(
        self,
        *,
        type: str,
        version_name: str,
    ) -> dict[str, Any]:
        """Return Jackery app-version metadata for the selected account."""
        return await self.api.async_check_app_version(
            type=type,
            version_name=version_name,
        )

    async def async_list_banners(self) -> list[dict[str, Any]]:
        """Return Jackery app banner entries for the selected account."""
        return await self.api.async_get_banner_list()

    async def async_submit_feedback(
        self,
        *,
        contact_info: str,
        content: str,
        device_sn: str,
    ) -> dict[str, Any]:
        """Submit user feedback through the Jackery HTTP API."""
        return await self.api.async_submit_feedback(
            contact_info=contact_info,
            content=content,
            device_sn=device_sn,
        )

    async def async_list_faqs(self) -> list[dict[str, Any]]:
        """Return Jackery FAQ entries for the selected account."""
        return await self.api.async_get_faq_list()

    async def async_list_faq_answers(self) -> list[dict[str, Any]]:
        """Return Jackery FAQ answer entries for the selected account."""
        return await self.api.async_get_faq_answer()

    async def async_check_privacy_update(self) -> dict[str, Any]:
        """Return whether updated privacy consent is required."""
        return await self.api.async_check_privacy_update()

    async def async_agree_privacy_consent(
        self,
        *,
        pending_agree_version_ids: list[int],
    ) -> dict[str, Any]:
        """Record privacy consent agreement through the Jackery HTTP API."""
        return await self.api.async_agree_privacy_consent(
            pending_agree_version_ids=pending_agree_version_ids,
        )

    async def async_get_product_instruction(
        self,
        *,
        device_sn: str,
        type: str,
    ) -> dict[str, Any]:
        """Return product-instruction payload for a device serial number."""
        return await self.api.async_get_product_instruction(
            dev_sn=device_sn,
            type=type,
        )

    async def async_get_user_info(self) -> dict[str, Any]:
        """Return authenticated-user profile information for the selected account."""
        return await self.api.async_get_user_info()

    async def async_update_user_info(self, nick_name: str) -> None:
        """Update the account display nickname via the primary HTTP API.

        The nickname is account-scoped and never ingested into coordinator data,
        so there is no local patch to apply.
        """
        await self.api.async_update_user_info(nick_name=nick_name)


__all__ = [
    "JackerySolarVaultCoordinator",
    "RejectionMetrics",
    "stable_payload_debug_signature",
]

stable_payload_debug_signature = _stable_payload_debug_signature
