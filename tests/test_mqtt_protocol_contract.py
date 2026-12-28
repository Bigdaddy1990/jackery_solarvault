"""Source-level MQTT protocol contract checks."""

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from custom_components.jackery_solarvault.const import DOMAIN

if TYPE_CHECKING:
    import pytest

from custom_components.jackery_solarvault.filters import sanitize_main_properties

ROOT = Path(__file__).resolve().parents[1]
COORDINATOR_PATH = ROOT / "custom_components" / "jackery_solarvault" / "coordinator.py"
DISPATCHER_PATH = COORDINATOR_PATH.parent / "client" / "command_dispatcher.py"
MQTT_PUSH_PATH = (
    ROOT / "custom_components" / "jackery_solarvault" / "client" / "mqtt_push.py"
)
CONST_PATH = ROOT / "custom_components" / "jackery_solarvault" / "const.py"
API_PATH = ROOT / "custom_components" / "jackery_solarvault" / "client" / "api.py"
SENSOR_PATH = ROOT / "custom_components" / "jackery_solarvault" / "sensor.py"


def _read(path: Path) -> str:
    """Read the text contents of a file, decoded as UTF-8.

    Parameters:
        path (Path): Path to the file to read.

    Returns:
        str: The file's contents decoded using UTF-8.
    """
    return path.read_text(encoding="utf-8")


def _function_source(path: Path, name: str) -> str:
    """Return the exact source text for a top-level function or async function defined in a Python file.

    Parameters:
        path (Path): Path to the Python source file to read.
        name (str): Name of the function or async function to extract.

    Returns:
        str: The source code lines comprising the named function, including its signature and body.

    Raises:
        AssertionError: If the named function is not found in the given file.
    """  # ruff: ignore[line-too-long]  # isort: skip
    source = _read(path)
    tree = ast.parse(source)
    lines = source.splitlines()
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        ):
            assert node.end_lineno is not None
            return "\n".join(lines[node.lineno - 1 : node.end_lineno])
    raise AssertionError(f"{name} not found in {path}")  # ruff: ignore[raise-exception-with-message]  # isort: skip


def test_mqtt_setter_commands_match_app_protocol() -> None:
    """Setter actionIds must match the Jackery app smali HomeCmdAction.smali.

    Smali authority:
      3022 = CONTROL_AC_OFF_GRID_SWITCH (EPS toggle, body ``swEps``)
      3023 = CONTROL_STANDBY            (standby mode, body ``standby``)
      3024 = SUB_CONTROL_SOCKET_SWITCH  (cmd=111 ControlSubDevice)
      3025 = SUB_CONTROL_SOCKET_PRI_ENABLE (cmd=111 ControlSubDevice)
      3026 = SUB_SET_CT_SCHEDULE_PHASE  (cmd=111 ControlSubDevice)
      3028 = SET_CHARGE_DISCHARGE_LINE  (both SOC limits in one frame)
    Earlier packet captures had 3022/3023 and the SOC actionIds wrong; the
    smali is the source of truth.
    """
    assert DOMAIN == "jackery_solarvault"
    eps = _function_source(DISPATCHER_PATH, "async_set_eps")
    assert "action_id=ACTION_ID_EPS_ENABLED" in eps
    assert "FIELD_SW_EPS" in eps
    const_source = _read(CONST_PATH)
    assert "ACTION_ID_EPS_ENABLED: Final = 3022" in const_source
    assert "ACTION_ID_STANDBY: Final = 3023" in const_source

    # 3038 maxOutPw routes via DevicePropertyChange (cmd=107).
    max_output = _function_source(DISPATCHER_PATH, "async_set_max_output_power")
    assert "message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE" in max_output
    assert "cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE" in max_output

    # 3028 carries BOTH SOC limits in one frame — verified against smali.
    soc_limits = _function_source(DISPATCHER_PATH, "async_set_soc_limits")
    assert "ACTION_ID_SOC_LIMITS" in soc_limits
    assert "ACTION_ID_SOC_CHARGE_LIMIT" not in soc_limits
    assert "ACTION_ID_SOC_DISCHARGE_LIMIT" not in soc_limits
    assert "FIELD_SOC_CHG_LIMIT" in soc_limits
    assert "FIELD_SOC_DISCHG_LIMIT" in soc_limits
    assert "ACTION_ID_SOC_LIMITS: Final = 3028" in const_source

    # 3026 SUB_SET_CT_SCHEDULE_PHASE — body verified 2026-05-14.
    ct_phase = _function_source(DISPATCHER_PATH, "async_set_ct_phase")
    assert "MQTT_MESSAGE_CONTROL_SUB_DEVICE" in ct_phase
    assert "ACTION_ID_CT_PHASE" in ct_phase
    assert "MQTT_CMD_CONTROL_SUB_DEVICE" in ct_phase
    assert "SUBDEVICE_DEV_TYPE_CT" in ct_phase
    assert "FIELD_SCHE_PHASE" in ct_phase

    query_combine = _function_source(DISPATCHER_PATH, "async_query_system_info")
    assert "ACTION_ID_QUERY_COMBINE_DATA" in query_combine
    assert "cmd=MQTT_CMD_QUERY_COMBINE_DATA" in query_combine

    query_device = _function_source(DISPATCHER_PATH, "async_query_device_info")
    assert "MQTT_MESSAGE_QUERY_DEVICE_PROPERTY" in query_device
    assert "ACTION_ID_QUERY_DEVICE_PROPERTY" in query_device
    assert "cmd=MQTT_CMD_QUERY_DEVICE_PROPERTY" in query_device

    query_backfill = _function_source(
        COORDINATOR_PATH, "_async_query_system_info_for_missing"
    )
    assert "async_query_device_info" in query_backfill


def test_third_party_mqtt_response_does_not_pollute_main_properties() -> None:
    """Third-party MQTT config responses belong in their own payload bucket."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
        FIELD_ACTION_ID,
        FIELD_BODY,
        FIELD_CMD,
        FIELD_MESSAGE_TYPE,
        FIELD_THIRD_PARTY_MQTT_ENABLE,
        FIELD_THIRD_PARTY_MQTT_IP,
        FIELD_THIRD_PARTY_MQTT_PASSWORD,
        FIELD_THIRD_PARTY_MQTT_PORT,
        FIELD_THIRD_PARTY_MQTT_USERNAME,
        MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG,
        MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG,
        PAYLOAD_PROPERTIES,
        PAYLOAD_THIRD_PARTY_MQTT_CONFIG,
    )
    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    async def _run() -> None:
        """Exercise the coordinator's third-party MQTT query handling and assert correct bucketing of response payload.

        Creates a minimal JackerySolarVaultCoordinator instance with required stubs, injects a QueryThirdPartMQTTConfig MQTT message, and verifies the coordinator:
        - does not merge third-party MQTT fields into the main `properties` map,
        - stores the full third-party config under `third_party_mqtt_config`,
        - and that `_sanitize_main_properties` returns an empty dict for the provided body.

        Raises:
            AssertionError: If any of the expected storage or sanitization conditions are not met.
        """  # ruff: ignore[line-too-long]  # isort: skip
        self = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
        self.data = {"dev": {PAYLOAD_PROPERTIES: {"soc": 40}}}
        self._device_index = {"dev": {}}
        self._property_overrides = {}
        self._mqtt = None
        self._mqtt_session_generation = 0
        self._mqtt_session_actions_seen = set()
        self._cloud_mqtt_command_failures = {}
        self._cloud_mqtt_command_attempts = {}
        captured: dict[str, object] = {}

        async def _debug_event(_event_or_factory: object) -> None:  # ruff: ignore[unused-async]  # isort: skip
            """Act as a no-op placeholder for emitting or producing debug events.

            Parameters:
                _event_or_factory (object): An event object or a zero-argument factory callable that would produce an event when the debug mechanism is active. This function currently ignores the argument and returns without side effects.
            """  # ruff: ignore[line-too-long]  # isort: skip
            return

        def _push_partial_update(
            new_data: dict[str, object], **_kwargs: object
        ) -> None:
            """Store a partial update payload into the test capture dictionary.

            Parameters:
                new_data (dict[str, object]): Partial update payload to capture under the key "data".
            """  # ruff: ignore[line-too-long]  # isort: skip
            captured["data"] = new_data

        raw_self = cast("Any", self)
        raw_self._async_payload_debug_event = _debug_event  # ruff: ignore[private-member-access]  # isort: skip
        raw_self._push_partial_update = _push_partial_update  # ruff: ignore[private-member-access]  # isort: skip
        raw_self._schedule_battery_pack_ota_enrichment = lambda _device_id: None  # ruff: ignore[private-member-access]  # isort: skip

        body = {
            FIELD_CMD: MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG,
            FIELD_THIRD_PARTY_MQTT_ENABLE: 1,
            FIELD_THIRD_PARTY_MQTT_IP: "192.0.2.10",
            FIELD_THIRD_PARTY_MQTT_PORT: 1883,
            FIELD_THIRD_PARTY_MQTT_USERNAME: "user",
            FIELD_THIRD_PARTY_MQTT_PASSWORD: "secret",
        }
        await JackerySolarVaultCoordinator.async_handle_mqtt_message(
            self,
            "hb/app/user/device",
            {
                FIELD_ACTION_ID: ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
                FIELD_BODY: body,
                FIELD_MESSAGE_TYPE: MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG,
            },
        )

        data = captured["data"]
        assert isinstance(data, dict)
        entry = data["dev"]
        assert isinstance(entry, dict)
        properties = entry.get(PAYLOAD_PROPERTIES, {})
        assert isinstance(properties, dict)
        assert FIELD_THIRD_PARTY_MQTT_IP not in properties
        assert FIELD_THIRD_PARTY_MQTT_PORT not in properties
        assert FIELD_THIRD_PARTY_MQTT_ENABLE not in properties
        assert entry[PAYLOAD_THIRD_PARTY_MQTT_CONFIG] == {
            key: value for key, value in body.items() if key != FIELD_CMD
        }
        assert sanitize_main_properties(body) == {}  # isort: skip

    asyncio.run(_run())


def test_smart_plug_subdevice_protocol_is_wired() -> None:
    """Smart-plug query and setter use the app-captured subdevice protocol."""
    const_source = _read(CONST_PATH)
    assert "ACTION_ID_SUBDEVICE_3032" in const_source
    assert "ACTION_ID_CONTROL_SOCKET_SWITCH" in const_source
    assert "ACTION_ID_CONTROL_SOCKET_PRIORITY" in const_source
    assert "SUBDEVICE_DEV_TYPE_SOCKET: Final = 6" in const_source

    query = _function_source(DISPATCHER_PATH, "async_query_smart_plugs")
    assert "ACTION_ID_SUBDEVICE_3032" in query
    assert "MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY" in query
    assert "SUBDEVICE_DEV_TYPE_SOCKET" in query

    setter = _function_source(DISPATCHER_PATH, "async_set_smart_plug_switch")
    assert "MQTT_MESSAGE_CONTROL_SUB_DEVICE" in setter
    assert "ACTION_ID_CONTROL_SOCKET_SWITCH" in setter
    assert "MQTT_CMD_CONTROL_SUB_DEVICE" in setter
    assert "FIELD_DEVICE_SN: plug_sn" in setter
    assert "FIELD_SYS_SWITCH: 1 if on else 0" in setter

    priority = _function_source(DISPATCHER_PATH, "async_set_smart_plug_priority")
    assert "MQTT_MESSAGE_CONTROL_SUB_DEVICE" in priority
    assert "ACTION_ID_CONTROL_SOCKET_PRIORITY" in priority
    assert "MQTT_CMD_CONTROL_SUB_DEVICE" in priority
    assert "FIELD_DEVICE_SN: plug_sn" in priority
    assert "FIELD_SOCKET_PRIORITY: 1 if enabled else 0" in priority


def test_meter_head_subdevice_protocol_is_wired() -> None:
    """Meter-head/collector query uses the app-captured subdevice protocol."""
    const_source = _read(CONST_PATH)
    coordinator_source = _read(COORDINATOR_PATH)
    sensor_source = _read(SENSOR_PATH)
    assert "ACTION_ID_SUBDEVICE_3033" in const_source
    assert "SUBDEVICE_DEV_TYPE_METER_HEAD: Final = 4" in const_source
    assert 'PAYLOAD_METER_HEADS: Final = "meter_heads"' in const_source
    assert "DEVICE_METER_STAT_PATH" in const_source
    assert '"/v1/device/stat/meter"' in const_source
    assert 'FIELD_CHARGING_ENERGY: Final = "chargingEnergy"' in const_source
    assert 'FIELD_DISCHARGING_ENERGY: Final = "dischargingEnergy"' in const_source

    query = _function_source(DISPATCHER_PATH, "async_query_meter_heads")
    assert "ACTION_ID_SUBDEVICE_3033" in query
    assert "MQTT_CMD_QUERY_SUBDEVICE_GROUP_PROPERTY" in query
    assert "SUBDEVICE_DEV_TYPE_METER_HEAD" in query

    panel = _function_source(API_PATH, "async_get_device_meter_stat")
    assert "DEVICE_METER_STAT_PATH" in panel
    assert "FIELD_DEVICE_ID" in panel
    assert "_get_json" in panel

    merge = _function_source(COORDINATOR_PATH, "_merge_meter_head_updates")
    # The HomeSubBody.CollectorBody array key is ``collectors`` (verified
    # against the Jackery app smali); the integration looks it up via the
    # named ``FIELD_COLLECTORS`` constant.
    assert "FIELD_COLLECTORS" in merge
    assert 'FIELD_COLLECTORS: Final = "collectors"' in const_source
    assert "PAYLOAD_METER_HEADS" in merge
    assert "_merge_subdevice_lists_by_sn" in merge

    query_backfill = _function_source(COORDINATOR_PATH, "_subdevice_query_operations")
    assert "_has_meter_head_accessory" in query_backfill
    assert "async_query_meter_heads" in query_backfill

    assert "_enrich_meter_head_statistics" in coordinator_source
    assert "async_get_device_meter_stat" in coordinator_source
    assert "_subdevice_stat_id" in coordinator_source
    assert "FIELD_CHARGING_ENERGY" in coordinator_source
    assert "FIELD_DISCHARGING_ENERGY" in coordinator_source

    assert "METER_HEAD_SENSOR_DESCRIPTIONS" in sensor_source
    assert "JackeryMeterHeadSensor" in sensor_source
    assert "meter_head_charging_energy" in sensor_source
    assert "meter_head_discharging_energy" in sensor_source
    assert "_attr_entity_registry_enabled_default = False" in sensor_source


def test_enum_only_subdevice_types_are_not_queried_speculatively() -> None:
    """Only app-confirmed SubDeviceGroupProperty actionIds are queried."""
    const_source = _read(CONST_PATH)

    for name in (
        "SUBDEVICE_DEV_TYPE_METER: Final = 5",
        "SUBDEVICE_DEV_TYPE_BREAKER: Final = 7",
        "SUBDEVICE_DEV_TYPE_SMOKE: Final = 8",
        "SUBDEVICE_DEV_TYPE_TEMP_HUMIDITY: Final = 9",
        "SUBDEVICE_DEV_TYPE_WATER_LEAK: Final = 10",
    ):
        assert name in const_source

    assert "SUBDEVICE_DEV_TYPES_WITH_QUERY_ACTION" in const_source
    assert "SUBDEVICE_DEV_TYPES_ENUM_ONLY" in const_source
    queryable = const_source.split("SUBDEVICE_DEV_TYPES_WITH_QUERY_ACTION", 1)[1].split(
        "SUBDEVICE_DEV_TYPES_ENUM_ONLY", 1
    )[0]
    enum_only = const_source.split("SUBDEVICE_DEV_TYPES_ENUM_ONLY", 1)[1].split(
        "# Sets used",
        1,
    )[0]
    for name in (
        "SUBDEVICE_DEV_TYPE_METER",
        "SUBDEVICE_DEV_TYPE_BREAKER",
        "SUBDEVICE_DEV_TYPE_SMOKE",
        "SUBDEVICE_DEV_TYPE_TEMP_HUMIDITY",
        "SUBDEVICE_DEV_TYPE_WATER_LEAK",
    ):
        assert f"{name}," not in queryable
        assert f"{name}," in enum_only

    assert (
        "MQTT_ACTION_IDS_SUBDEVICE: Final = frozenset({3014, 3031, 3032, 3033, 3037})"
        in const_source
    )


def test_mqtt_handler_accepts_text_cmd_for_action_topic_routing() -> None:
    """MQTT command routing tolerates text cmd IDs from payloads."""
    import asyncio  # ruff: ignore[import-outside-top-level]  # isort: skip
    from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        FIELD_BODY,
        FIELD_CMD,
        MQTT_CMD_QUERY_DEVICE_PROPERTY,
        PAYLOAD_PROPERTIES,
    )
    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    async def _run() -> None:
        """Run a minimal coordinator test that sends an MQTT action message containing a text-form command and verifies the device property update is applied.

        This helper constructs a minimal JackerySolarVaultCoordinator instance with stubbed debug and push callbacks, delivers an MQTT "action" payload whose `FIELD_CMD` is a text string (e.g., "{MQTT_CMD_QUERY_DEVICE_PROPERTY}.0") and a body containing a `new` property, and asserts the coordinator merges that `new` value into the device's `PAYLOAD_PROPERTIES` and that a partial update was pushed.
        """  # ruff: ignore[line-too-long]  # isort: skip
        self = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
        self.data = {"dev": {PAYLOAD_PROPERTIES: {"old": 1}}}
        self._device_index = {"dev": {}}
        self._property_overrides = {}
        captured: dict[str, object] = {}

        async def _debug_event(_event_or_factory: object) -> None:  # ruff: ignore[unused-async]  # isort: skip
            """Act as a no-op placeholder for emitting or producing debug events.

            Parameters:
                _event_or_factory (object): An event object or a zero-argument factory callable that would produce an event when the debug mechanism is active. This function currently ignores the argument and returns without side effects.
            """  # ruff: ignore[line-too-long]  # isort: skip
            return

        def _push_partial_update(
            new_data: dict[str, object], **_kwargs: object
        ) -> None:
            """Store a partial update payload into the test capture dictionary.

            Parameters:
                new_data (dict[str, object]): Partial update payload to capture under the key "data".
            """  # ruff: ignore[line-too-long]  # isort: skip
            captured["data"] = new_data

        raw_self = cast("Any", self)
        raw_self._async_payload_debug_event = _debug_event  # ruff: ignore[private-member-access]  # isort: skip
        raw_self._push_partial_update = _push_partial_update  # ruff: ignore[private-member-access]  # isort: skip
        raw_self._schedule_battery_pack_ota_enrichment = lambda _device_id: None  # ruff: ignore[private-member-access]  # isort: skip

        await JackerySolarVaultCoordinator.async_handle_mqtt_message(
            self,
            "hb/app/user/action",
            {
                FIELD_BODY: {
                    FIELD_CMD: f"{MQTT_CMD_QUERY_DEVICE_PROPERTY}.0",
                    "new": 2,
                }
            },
        )

        data = captured["data"]
        assert isinstance(data, dict)
        assert data["dev"][PAYLOAD_PROPERTIES]["new"] == 2  # ruff: ignore[magic-value-comparison]  # isort: skip

    asyncio.run(_run())


def test_subdevice_payload_accepts_text_action_id_and_rejects_bad_values() -> None:
    """Verify _is_subdevice_payload accepts numeric action IDs provided as strings and rejects invalid non-numeric values.

    Asserts that string forms `"3032"` and `"3032.0"` are treated as valid subdevice action IDs, while `True` and `float('nan')` are rejected.
    """  # ruff: ignore[line-too-long]  # isort: skip
    from custom_components.jackery_solarvault.const import FIELD_ACTION_ID  # ruff: ignore[import-outside-top-level]  # isort: skip
    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )

    assert JackerySolarVaultCoordinator._is_subdevice_payload(  # ruff: ignore[private-member-access]  # isort: skip
        {FIELD_ACTION_ID: "3032"},
        {},
    )
    assert JackerySolarVaultCoordinator._is_subdevice_payload(  # ruff: ignore[private-member-access]  # isort: skip
        {FIELD_ACTION_ID: "3032.0"},
        {},
    )
    assert not JackerySolarVaultCoordinator._is_subdevice_payload(  # ruff: ignore[private-member-access]  # isort: skip
        {FIELD_ACTION_ID: True},
        {},
    )
    assert not JackerySolarVaultCoordinator._is_subdevice_payload(  # ruff: ignore[private-member-access]  # isort: skip
        {FIELD_ACTION_ID: float("nan")},
        {},
    )


def test_mqtt_payload_buckets_survive_http_refresh() -> None:
    """MQTT-only accessory buckets must not disappear on a slow HTTP refresh."""
    const_source = _read(CONST_PATH)
    preserved = const_source.split("PRESERVED_FAST_PAYLOAD_KEYS", 1)[1].split(
        ")",
        1,
    )[0]
    assert "PAYLOAD_CT_METER" in preserved
    assert "PAYLOAD_METER_HEADS" in preserved
    assert "PAYLOAD_SMART_PLUGS" in preserved


def test_http_refresh_keeps_fresh_mqtt_live_soc_over_stale_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stale HTTP property snapshots must not create SOC spikes."""
    from datetime import timedelta  # ruff: ignore[import-outside-top-level]  # isort: skip
    import time  # ruff: ignore[import-outside-top-level]  # isort: skip
    from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        FIELD_BAT_OUT_PW,
        FIELD_BAT_SOC,
        FIELD_SOC,
        FIELD_WNAME,
    )
    from custom_components.jackery_solarvault.coordinator import (  # ruff: ignore[import-outside-top-level]  # isort: skip
        JackerySolarVaultCoordinator,
    )
    from custom_components.jackery_solarvault.ingest import TransportSource  # ruff: ignore[import-outside-top-level]  # isort: skip

    self = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    self._configured_update_interval = timedelta(seconds=15)
    self._property_overrides = {}
    self._property_source_state = {}
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now)
    mqtt_values = self._merge_main_properties_for_device(
        "dev-1",
        {},
        {
            FIELD_SOC: 49,
            FIELD_BAT_SOC: 51,
            FIELD_BAT_OUT_PW: 300,
            FIELD_WNAME: "old-wifi",
        },
        source=TransportSource.CLOUD_MQTT,
    )
    guarded = self._merge_main_properties_for_device(
        "dev-1",
        mqtt_values,
        {
            FIELD_SOC: 78,
            FIELD_BAT_SOC: 74,
            FIELD_BAT_OUT_PW: 163,
            FIELD_WNAME: "new-wifi",
        },
        source=TransportSource.HTTP,
    )

    assert guarded[FIELD_SOC] == 49  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert guarded[FIELD_BAT_SOC] == 51  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert guarded[FIELD_BAT_OUT_PW] == 300  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert guarded[FIELD_WNAME] == "new-wifi"

    monkeypatch.setattr(time, "monotonic", lambda: now + 120.0)
    unguarded = self._merge_main_properties_for_device(
        "dev-1",
        guarded,
        {
            FIELD_SOC: 78,
            FIELD_BAT_SOC: 74,
            FIELD_BAT_OUT_PW: 163,
        },
        source=TransportSource.HTTP,
    )

    assert unguarded[FIELD_SOC] == 78  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert unguarded[FIELD_BAT_SOC] == 74  # ruff: ignore[magic-value-comparison]  # isort: skip
    assert unguarded[FIELD_BAT_OUT_PW] == 163  # ruff: ignore[magic-value-comparison]  # isort: skip


def test_mqtt_uses_captured_qos_zero() -> None:
    """Verify MQTT publish and subscribe usage is configured to QoS 0.

    Asserts that the mqtt_push module declares a captured QoS of 0, that subscriptions use `qos=0`, and that the coordinator publishes JSON messages with `qos=0` and `retain=False`.
    """  # ruff: ignore[line-too-long]  # isort: skip
    mqtt_source = _read(MQTT_PUSH_PATH)
    dispatcher_source = _read(DISPATCHER_PATH)

    assert "MqttMessageSpec(" in mqtt_source
    assert "topic_suffixes=MQTT_TOPIC_SUFFIXES, qos=0, retain=False" in mqtt_source
    assert "qos=MQTT_MESSAGE_SPECS[MqttMessageType.SUBSCRIPTION].qos" in mqtt_source
    assert (
        "async_publish_json(topic, payload, qos=0, retain=False)" in dispatcher_source
    )


def test_cloud_mqtt_command_body_matches_app_json_object() -> None:
    """App 2.4.0 formats cloud command bodies as JSON objects."""
    publish = _function_source(DISPATCHER_PATH, "_async_publish_command")

    assert "FIELD_BODY: body" in publish
    assert "encrypt_mqtt_body" not in publish
    assert "payload_body" not in publish


def test_mqtt_payload_data_field_is_normalized_to_body() -> None:
    """Verify MQTT payloads using the 'data' field are normalized to the 'body' field across the codebase.

    Asserts that the relevant constants for `data`/`body` and the ControlCombine message/cmd exist in const.py, and that mqtt_push and the coordinator normalize `FIELD_DATA` into `FIELD_BODY` by reading `data.get(FIELD_DATA)` and assigning it to `data[FIELD_BODY]` / `payload[FIELD_DATA]`.
    """  # ruff: ignore[line-too-long]  # isort: skip
    mqtt_source = _read(MQTT_PUSH_PATH)
    coordinator_source = _read(COORDINATOR_PATH)
    const_source = _read(CONST_PATH)

    assert 'FIELD_DATA: Final = "data"' in const_source
    assert 'FIELD_BODY: Final = "body"' in const_source
    assert 'MQTT_MESSAGE_CONTROL_COMBINE: Final = "ControlCombine"' in const_source
    assert "MQTT_CMD_CONTROL_COMBINE: Final = 121" in const_source
    assert "alt_body = data.get(FIELD_DATA)" in mqtt_source
    assert "data[FIELD_BODY] = alt_body" in mqtt_source
    assert "alt_body = payload.get(FIELD_DATA)" in coordinator_source


def test_mqtt_topics_follow_documented_app_layout() -> None:
    """Guard the hb/app/<userId>/... topic layout."""
    const_source = _read(CONST_PATH)
    mqtt_source = _read(MQTT_PUSH_PATH)
    dispatcher_source = _read(DISPATCHER_PATH)

    assert 'MQTT_TOPIC_PREFIX: Final = "hb/app"' in const_source
    for name, suffix in {
        "MQTT_TOPIC_DEVICE": "device",
        "MQTT_TOPIC_ALERT": "alert",
        "MQTT_TOPIC_CONFIG": "config",
        "MQTT_TOPIC_NOTICE": "notice",
        "MQTT_TOPIC_COMMAND": "command",
        "MQTT_TOPIC_ACTION": "action",
    }.items():
        assert f'{name}: Final = "{suffix}"' in const_source
    for name in (
        "MQTT_TOPIC_DEVICE",
        "MQTT_TOPIC_ALERT",
        "MQTT_TOPIC_CONFIG",
        "MQTT_TOPIC_NOTICE",
    ):
        assert name in const_source
    assert "MQTT_TOPIC_PREFIX" in mqtt_source
    assert "MQTT_TOPIC_SUFFIXES" in mqtt_source
    assert "MQTT_TOPIC_COMMAND" in dispatcher_source


def test_mqtt_connect_requests_full_app_snapshot() -> None:
    """On reconnect the integration asks the app protocol for a fresh snapshot."""
    connected = _function_source(COORDINATOR_PATH, "_async_mqtt_connected")
    assert "async_schedule_local_mqtt_device_config" in connected
    assert "_async_mqtt_poll_queries" in connected

    shared_poll = _function_source(COORDINATOR_PATH, "_async_mqtt_poll_queries")
    assert "_async_query_third_party_mqtt_configs" in shared_poll
    assert "_async_query_system_info_for_missing" in shared_poll
    assert "_async_query_weather_plan_for_missing" in shared_poll
    assert "_async_query_subdevices_for_missing" in shared_poll
    assert "force=force_birth_snapshot" in shared_poll
    assert "ensure_mqtt=False" in shared_poll

    layer5 = _function_source(
        ROOT / "custom_components" / "jackery_solarvault" / "__init__.py",
        "_async_start_layer5_transports",
    )
    assert "async_apply_local_mqtt_config_to_devices" not in layer5


def test_setup_passes_configured_login_context_to_api() -> None:
    """Setup must honor stored app login context for cloud and MQTT parity."""
    init_source = _read(
        ROOT / "custom_components" / "jackery_solarvault" / "__init__.py"
    )
    assert "CONF_MQTT_MAC_ID" in init_source
    assert "CONF_REGION_CODE" in init_source
    assert "mqtt_mac_id=entry.data.get(CONF_MQTT_MAC_ID)" in init_source
    assert "region_code=entry.data.get(CONF_REGION_CODE)" in init_source


def test_write_retries_rebuild_auth_headers_after_relogin() -> None:
    """PUT/POST retry paths must use the refreshed token after re-login."""
    api_path = ROOT / "custom_components" / "jackery_solarvault" / "client" / "api.py"
    for name in ("_put_json", "_post_form"):
        source = _function_source(api_path, name)
        assert "def _request_headers()" in source
        assert "headers=_request_headers()" in source
        assert "_perform_authenticated_json_request(" in source
        assert "token_used=token_used" in source
        assert "await self._ensure_token()" in source


def test_main_battery_soc_never_becomes_system_soc() -> None:
    """Live 2026-09-27: batSoc 92 was mirrored into soc while the system was at 78 %.

    batSoc is the main battery's internal SOC, soc the system SOC
    (WIRING_REFERENCE.md); a frame carrying only batSoc must leave soc unset.
    """
    clean = sanitize_main_properties({"batSoc": 92, "batInPw": 300})

    assert clean["batSoc"] == 92  # ruff: ignore[magic-value-comparison]
    assert "soc" not in clean
    assert "batterySoc" not in clean
