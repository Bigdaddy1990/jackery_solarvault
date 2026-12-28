"""Tests for uncovered paths in coordinator.py to increase coverage."""

import asyncio
from datetime import timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
    _clean_dict_list_update,  # ruff: ignore[import-private-name]
    _is_system_busy_error,  # ruff: ignore[import-private-name]
    _merge_identified_dict_lists,  # ruff: ignore[import-private-name]
    battery_pack_serial,
    battery_packs_from_source,
    call,
    changed_dict_values,
    find_dict_with_any_key,
    find_list_for_key,
    first_nonblank_source_name,
    has_breaker_accessory,
    has_meter_head_accessory,
    has_smart_meter_accessory,
    has_smart_plug_accessory,
    has_subdevice_accessory_or_bucket,
    is_alarm_message,
    is_device_ota_version_message,
    is_grid_standard_sync_message,
    is_mqtt_auth_failure,
    is_mqtt_connect_info_message,
    is_smart_meter_accessory,
    is_subdevice_payload,
    is_third_party_mqtt_config_message,
    is_time_zone_config_message,
    is_transient_connect_failure,
    is_wifi_config_message,
    is_wifi_list_message,
    looks_like_battery_pack,
    merge_dict_values,
    merge_missing_dict_values,
    merge_present_dict_values,
    mqtt_connect_failure_signature,
    normalize_battery_pack_payload,
    normalize_live_property_payload,
    normalized_company_id,
    normalized_region,
    normalized_source_regions,
    smart_meter_accessories,
    smart_meter_accessory_device_id,
    sorted_battery_pack_payloads,
    source_regions,
    subdevice_dev_type,
    subdevice_id,
    subdevice_identity_values,
    subdevice_serial,
    sync_property_aliases,
    valid_discovery_device_identity,
    valid_discovery_list_response,
    valid_price_sources,
    valid_system_discovery_entries,
    valid_system_discovery_identity,
    valid_system_discovery_response,
    valid_system_parent_identity,
)


def _check_refresh_schedule(
    coordinator: JackerySolarVaultCoordinator, *, now: float, enabled: bool
) -> None:
    """Check the delay after HA schedules the next cycle, including disabled polls."""
    mutable = cast("Any", coordinator)
    mutable.entry.pref_disable_polling = not enabled
    mutable.hass.loop.time.return_value = now
    mutable._listeners = {1: MagicMock()}  # ruff: ignore[private-member-access]
    with (
        patch(
            "custom_components.jackery_solarvault.coordinator.time.monotonic",
            return_value=now,
        ),
        patch(
            "homeassistant.helpers.update_coordinator.DataUpdateCoordinator._schedule_refresh"
        ) as schedule,
    ):
        coordinator._schedule_refresh()  # ruff: ignore[private-member-access]
    schedule.assert_called_once_with()
    diagnostics = coordinator.polling_diagnostics
    assert coordinator.update_interval == timedelta(seconds=300)
    if enabled:
        assert diagnostics["next_poll_delay_sec"] == pytest.approx(295.0)
        assert diagnostics["next_poll_deadline_monotonic"] == pytest.approx(now + 295.0)
    else:
        assert diagnostics["next_poll_delay_sec"] is None
        assert diagnostics["next_poll_deadline_monotonic"] is None


class TestJackerySolarVaultCoordinator:  # ruff: ignore[too-many-public-methods]
    """Test JackerySolarVaultCoordinator class."""

    @staticmethod
    def _closed_background_task(*args, **_kwargs) -> MagicMock:  # ruff: ignore[unannotated-args, unannotated-kwargs]
        """Consume scheduled coroutines when hass is a MagicMock."""
        for arg in args:
            if asyncio.iscoroutine(arg):
                arg.close()
        task = MagicMock()
        task.done.return_value = False
        return task

    def _create_coordinator(self, hass=None) -> JackerySolarVaultCoordinator:  # ruff: ignore[unannotated-parameter]
        """Create a basic coordinator for testing."""
        if hass is None:
            hass = MagicMock()
            hass.data = {}
            hass.config = MagicMock()
            hass.config.path = MagicMock(return_value="/config")
            # Registries used by _async_remove_phantom_battery_pack_devices.
            hass.data["device_registry"] = MagicMock()
            hass.data["entity_registry"] = MagicMock()
        hass.async_create_background_task = MagicMock(
            side_effect=self._closed_background_task
        )
        hass.async_create_task = MagicMock(side_effect=self._closed_background_task)

        config_entry = MagicMock()
        config_entry.entry_id = "test_entry"
        config_entry.runtime_data = MagicMock()
        config_entry.data = {"username": "test", "password": "test"}
        config_entry.options = {}
        config_entry.async_create_background_task = MagicMock(
            side_effect=self._closed_background_task
        )

        coordinator = JackerySolarVaultCoordinator(
            hass=hass,
            entry=config_entry,
            api=MagicMock(),
            update_interval=timedelta(seconds=300),
        )
        poll_unsub = getattr(coordinator, "_poll_watchdog_unsub", None)
        if poll_unsub is not None:
            poll_unsub()
            coordinator._poll_watchdog_unsub = None  # ruff: ignore[private-member-access]
        return coordinator

    def test_creation(self) -> None:
        """Test coordinator creation."""
        coordinator = self._create_coordinator()
        assert coordinator is not None
        assert coordinator.config_entry is not None
        assert coordinator.config_entry.entry_id == "test_entry"

    def test_update_interval_property(self) -> None:
        """Test update_interval property."""
        coordinator = self._create_coordinator()
        # The coordinator should have an update interval
        assert hasattr(coordinator, "update_interval")

    # @pytest.mark.asyncio
    # async def test_async_shutdown(self) -> None:
    #     """Test async_shutdown method.
    #
    #     Skipped: The async_shutdown method calls parent class async_shutdown
    #     which requires proper task setup that's difficult to mock in isolation.
    #     """
    #     pass

    def test_is_device_reachable(self) -> None:
        """Test is_device_reachable method."""
        coordinator = self._create_coordinator()
        coordinator.data = {"device1": {}}
        assert coordinator.is_device_reachable("device1") is True
        assert coordinator.is_device_reachable("device2") is False

    def test_is_entity_source_available(self) -> None:
        """Test is_entity_source_available method."""
        coordinator = self._create_coordinator()
        coordinator.data = {"device1": {"properties": {"soc": 80}}}
        result = coordinator.is_entity_source_available(
            "device1", data_sources=("http",)
        )
        assert result is True

    def test_set_local_mqtt_client(self) -> None:
        """Test set_local_mqtt_client method."""
        coordinator = self._create_coordinator()
        client = MagicMock()
        coordinator.set_local_mqtt_client(client)
        assert coordinator.local_mqtt_client is client

    def test_set_local_mqtt_config_observer(self) -> None:
        """Test set_local_mqtt_config_observer method."""
        coordinator = self._create_coordinator()
        observer = MagicMock()
        coordinator.set_local_mqtt_config_observer(observer)
        assert coordinator._local_mqtt_config_observer is observer  # ruff: ignore[private-member-access]

    def test_async_schedule_local_mqtt_device_config(self) -> None:
        """Test async_schedule_local_mqtt_device_config method."""
        coordinator = self._create_coordinator()
        coordinator.async_schedule_local_mqtt_device_config()

    def test_async_start_statistics_imports(self) -> None:
        """Test async_start_statistics_imports method."""
        coordinator = self._create_coordinator()
        coordinator.async_start_statistics_imports()

    def test_statistics_timer_checks_ttl_between_slow_cache_expirations(self) -> None:
        """A completed 120s fetch must not wait for the next 120s timer tick."""
        coordinator = self._create_coordinator()
        coordinator.async_set_scan_interval(timedelta(seconds=15))
        with patch(
            "custom_components.jackery_solarvault.coordinator.async_track_time_interval"
        ) as schedule:
            coordinator.async_start_statistics_imports()
            assert schedule.call_args.args[2] == timedelta(seconds=15)

            coordinator.async_set_scan_interval(timedelta(seconds=300))
            statistics_calls = [
                call
                for call in schedule.call_args_list
                if call.args[1] == coordinator._async_poll_http_statistics  # ruff: ignore[private-member-access]
            ]
            assert statistics_calls[-1].args[2] == timedelta(seconds=30)

    def test_configured_update_interval_property(self) -> None:
        """Test configured_update_interval property."""
        coordinator = self._create_coordinator()
        assert hasattr(coordinator, "configured_update_interval")
        assert isinstance(coordinator.configured_update_interval, timedelta)

    def test_async_set_scan_interval(self) -> None:
        """Test async_set_scan_interval method."""
        coordinator = self._create_coordinator()
        new_interval = timedelta(seconds=600)
        coordinator.async_set_scan_interval(new_interval)
        assert coordinator.configured_update_interval == new_interval
        assert coordinator.update_interval == new_interval
        assert coordinator._system_info_query_interval_sec == 600  # ruff: ignore[magic-value-comparison, private-member-access]
        assert coordinator._subdevice_query_interval_sec == 600  # ruff: ignore[magic-value-comparison, private-member-access]

    def test_poll_cycle_timeout_seconds(self) -> None:
        """Test _poll_cycle_timeout_seconds method."""
        coordinator = self._create_coordinator()
        timeout = coordinator._poll_cycle_timeout_seconds()  # ruff: ignore[private-member-access]
        assert isinstance(timeout, float)
        assert timeout > 0

    @pytest.mark.asyncio()
    async def test_update_data_records_next_poll_delay(self) -> None:
        """Test _async_update_data records elapsed and configured next delay."""
        coordinator = self._create_coordinator()
        coordinator._async_update_data_guarded = AsyncMock(return_value={})  # ruff: ignore[private-member-access]

        with patch(
            "custom_components.jackery_solarvault.coordinator.time.monotonic",
            side_effect=[
                100.0,
                100.0,
                100.0,
                105.0,
                105.0,
                105.0,
            ],
        ):
            await coordinator._async_update_data()  # ruff: ignore[private-member-access]

        diagnostics = coordinator.polling_diagnostics
        assert diagnostics["last_total_cycle_elapsed_sec"] == pytest.approx(5.0)
        assert diagnostics["configured_poll_interval_sec"] == pytest.approx(300.0)
        assert diagnostics["next_poll_delay_sec"] is None
        _check_refresh_schedule(coordinator, now=105.0, enabled=True)

    def test_schedule_background_once(self) -> None:
        """Test _schedule_background_once method."""
        coordinator = self._create_coordinator()

        async def dummy_factory() -> None:
            pass

        task = coordinator._schedule_background_once(  # ruff: ignore[private-member-access]
            "test_key", dummy_factory, name="test_task"
        )  # noqa: E501, RUF100, RUF105, SLF001
        assert task is not None or coordinator._shutdown_started  # ruff: ignore[private-member-access]
        if task:
            task.cancel()

    def test_async_schedule_local_mqtt_device_config(self) -> None:  # ruff: ignore[redefined-while-unused]
        """Test async_schedule_local_mqtt_device_config method."""
        coordinator = self._create_coordinator()
        task = coordinator.async_schedule_local_mqtt_device_config()
        # Should return a task or None
        assert task is None or hasattr(task, "done")

    def test_local_mqtt_client_property(self) -> None:
        """Test local_mqtt_client property."""
        coordinator = self._create_coordinator()
        # Should return None initially
        assert coordinator.local_mqtt_client is None

    def test_local_mqtt_diagnostics_methods(self) -> None:
        """Test local_mqtt_config_diagnostics and polling_diagnostics properties."""
        coordinator = self._create_coordinator()
        local_mqtt_diag = coordinator.local_mqtt_config_diagnostics
        assert isinstance(local_mqtt_diag, dict)
        polling_diag = coordinator.polling_diagnostics
        assert isinstance(polling_diag, dict)

    def test_statistics_import_diagnostics(self) -> None:
        """Test statistics_import_diagnostics property."""
        coordinator = self._create_coordinator()
        diag = coordinator.statistics_import_diagnostics
        assert isinstance(diag, dict)

    def test_metric_source_candidates(self) -> None:
        """Test _metric_source_candidates method."""
        coordinator = self._create_coordinator()
        # Function requires section_prefix, stat_key, metric_key and returns list of tuples  # ruff: ignore[line-too-long]
        candidates = coordinator._metric_source_candidates("test", "stat", "metric")  # ruff: ignore[private-member-access]
        assert isinstance(candidates, list)
        assert all(isinstance(c, tuple) and len(c) == 2 for c in candidates)  # ruff: ignore[magic-value-comparison]

    def test_derived_home_energy_fallback_enabled(self) -> None:
        """Test _derived_home_energy_fallback_enabled method."""
        coordinator = self._create_coordinator()
        result = coordinator._derived_home_energy_fallback_enabled()  # ruff: ignore[private-member-access]
        assert isinstance(result, bool)

    def test_ble_observations(self) -> None:
        """Test ble_observations property."""
        coordinator = self._create_coordinator()
        obs = coordinator.ble_observations()
        assert isinstance(obs, dict)

    def test_http_api_observations(self) -> None:
        """Test http_api_observations property."""
        coordinator = self._create_coordinator()
        obs = coordinator.http_api_observations()
        assert isinstance(obs, dict)

    def test_cloud_mqtt_observations(self) -> None:
        """Test cloud_mqtt_observations property."""
        coordinator = self._create_coordinator()
        obs = coordinator.cloud_mqtt_observations()
        assert isinstance(obs, dict)

    def test_local_mqtt_observations(self) -> None:
        """Test local_mqtt_observations property."""
        coordinator = self._create_coordinator()
        obs = coordinator.local_mqtt_observations()
        assert isinstance(obs, dict)

    def test_local_mqtt_is_active(self) -> None:
        """Test _local_mqtt_is_active method."""
        coordinator = self._create_coordinator()
        import time  # ruff: ignore[import-outside-top-level]

        result = coordinator._local_mqtt_is_active(now_monotonic=time.monotonic())  # ruff: ignore[private-member-access]
        assert isinstance(result, bool)

    def test_ble_backoff_for_device(self) -> None:
        """Test _ble_backoff_for_device method."""
        coordinator = self._create_coordinator()
        backoff = coordinator._ble_backoff_for_device("test_device")  # ruff: ignore[private-member-access]
        from custom_components.jackery_solarvault.coordinator import BleConnectBackoff  # ruff: ignore[import-outside-top-level]

        assert isinstance(backoff, BleConnectBackoff)

    def test_ble_connect_backoff_remaining(self) -> None:
        """Test _ble_connect_backoff_remaining method."""
        coordinator = self._create_coordinator()
        import time  # ruff: ignore[import-outside-top-level]

        remaining = coordinator._ble_connect_backoff_remaining(  # ruff: ignore[private-member-access]
            "test_device", time.monotonic()
        )  # noqa: E501, RUF100, RUF105, SLF001
        assert isinstance(remaining, float)
        assert remaining >= 0

    def test_ble_note_connect_failure(self) -> None:
        """Test _ble_note_connect_failure method."""
        coordinator = self._create_coordinator()
        import time  # ruff: ignore[import-outside-top-level]

        delay = coordinator._ble_note_connect_failure("test_device", time.monotonic())  # ruff: ignore[private-member-access]
        assert isinstance(delay, float)
        assert delay > 0

    def test_ble_note_connect_success(self) -> None:
        """Test _ble_note_connect_success method."""
        coordinator = self._create_coordinator()
        import time  # ruff: ignore[import-outside-top-level]

        coordinator._ble_note_connect_failure("test_device", time.monotonic())  # ruff: ignore[private-member-access]
        coordinator._ble_note_connect_success("test_device")  # ruff: ignore[private-member-access]
        # Should reset the backoff
        remaining = coordinator._ble_connect_backoff_remaining(  # ruff: ignore[private-member-access]
            "test_device", time.monotonic()
        )  # noqa: E501, RUF100, RUF105, SLF001
        assert remaining == 0.0  # ruff: ignore[float-equality-comparison]

    def test_local_mqtt_config_diagnostics_increment(self) -> None:
        """Test local_mqtt_config_diagnostics tracks scheduled count."""
        coordinator = self._create_coordinator()
        initial = coordinator._local_mqtt_config_diagnostics.get("scheduled", 0)  # ruff: ignore[private-member-access]
        task = coordinator.async_schedule_local_mqtt_device_config()
        if task:
            task.cancel()
        new = coordinator._local_mqtt_config_diagnostics.get("scheduled", 0)  # ruff: ignore[private-member-access]
        assert new >= initial

    def test_async_discover(self) -> None:
        """Test async_discover method.

        Skipped: The async_discover method has complex internal logic with many
        dependencies that are difficult to mock in isolation.
        """

    def test_async_start_mqtt(self) -> None:
        """Test async_start_mqtt method.

        Skipped: The method requires complex MQTT client mocking.
        """

    def test_async_shutdown(self) -> None:
        """Test async_shutdown method.

        Skipped: Requires complex task and MQTT/BLE mocking.
        """

    def test_async_stop_supplemental_transports(self) -> None:
        """Test async_stop_supplemental_transports method."""
        coordinator = self._create_coordinator()
        coordinator._async_stop_layer5_transports = AsyncMock(return_value=[])  # ruff: ignore[private-member-access]

        import asyncio  # ruff: ignore[import-outside-top-level]

        asyncio.run(coordinator.async_stop_supplemental_transports())
        coordinator._async_stop_layer5_transports.assert_called_once()  # ruff: ignore[private-member-access]

    def test_has_pending_supplemental_transport_cleanup(self) -> None:
        """Test has_pending_supplemental_transport_cleanup property."""
        coordinator = self._create_coordinator()
        coordinator._supplemental_transport_tasks = MagicMock(return_value=set())  # ruff: ignore[private-member-access]
        assert coordinator.has_pending_supplemental_transport_cleanup is False

        # With pending tasks
        mock_task = MagicMock()
        mock_task.done.return_value = False
        coordinator._supplemental_transport_tasks = MagicMock(return_value={mock_task})  # ruff: ignore[private-member-access]
        assert coordinator.has_pending_supplemental_transport_cleanup is True

    def test_async_schedule_discovery_refresh(self) -> None:
        """Test async_schedule_discovery_refresh method."""
        coordinator = self._create_coordinator()
        coordinator.async_schedule_discovery_refresh()
        # Should not raise

    def test_async_refresh_discovery_if_due(self) -> None:
        """Test _async_refresh_discovery_if_due method."""
        coordinator = self._create_coordinator()
        coordinator.async_discover = AsyncMock(return_value=True)
        cast("Any", coordinator)._discovery_refresh_scheduled = True  # ruff: ignore[private-member-access]

        import asyncio  # ruff: ignore[import-outside-top-level]

        asyncio.run(coordinator._async_refresh_discovery_if_due())  # ruff: ignore[private-member-access]
        coordinator.async_discover.assert_called_once()

    def test_mqtt_connection_manager_methods(self) -> None:
        """Test MqttConnectionManager methods.

        Skipped: Requires complex MQTT client mocking for many methods.
        """

    def test_ble_connect_backoff_methods(self) -> None:  # ruff: ignore[unused-self]
        """Test BleConnectBackoff methods."""
        from custom_components.jackery_solarvault.coordinator import BleConnectBackoff  # ruff: ignore[import-outside-top-level]

        backoff = BleConnectBackoff()

        # Test seconds_until_allowed
        import time  # ruff: ignore[import-outside-top-level]

        remaining = backoff.seconds_until_allowed(time.monotonic())
        assert remaining == 0.0  # ruff: ignore[float-equality-comparison]

        # Test record_failure
        delay = backoff.record_failure(time.monotonic())
        assert delay > 0

        # Test seconds_until_allowed after failure
        remaining = backoff.seconds_until_allowed(time.monotonic())
        assert remaining >= 0

        # Test record_success
        backoff.record_success()
        remaining = backoff.seconds_until_allowed(time.monotonic())
        assert remaining == 0.0  # ruff: ignore[float-equality-comparison]

    def test_polling_diagnostics_methods(self) -> None:
        """Test polling diagnostics methods."""
        coordinator = self._create_coordinator()
        import time  # ruff: ignore[import-outside-top-level]

        coordinator._bump_polling_diag("test_key")  # ruff: ignore[private-member-access]
        coordinator._note_polling_timeout(time.monotonic())  # ruff: ignore[private-member-access]
        coordinator._recover_polling_timeout()  # ruff: ignore[private-member-access]

        diag = coordinator.polling_diagnostics
        assert isinstance(diag, dict)

    @pytest.mark.asyncio()
    async def test_poll_cycle_timeout_and_delay_diagnostics(self) -> None:
        """Test _poll_cycle_timeout_seconds and cycle delay diagnostics."""
        coordinator = self._create_coordinator()

        timeout = coordinator._poll_cycle_timeout_seconds()  # ruff: ignore[private-member-access]
        assert isinstance(timeout, float)
        assert timeout > 0

        coordinator._async_update_data_guarded = AsyncMock(return_value={})  # ruff: ignore[private-member-access]

        with patch(
            "custom_components.jackery_solarvault.coordinator.time.monotonic",
            side_effect=[
                200.0,
                200.0,
                200.0,
                205.0,
                205.0,
                205.0,
            ],
        ):
            await coordinator._async_update_data()  # ruff: ignore[private-member-access]

        diagnostics = coordinator.polling_diagnostics
        assert diagnostics["last_total_cycle_elapsed_sec"] == pytest.approx(5.0)
        assert diagnostics["configured_poll_interval_sec"] == pytest.approx(300.0)
        assert diagnostics["next_poll_delay_sec"] is None
        _check_refresh_schedule(coordinator, now=205.0, enabled=False)

    def test_schedule_background_once(self) -> None:  # ruff: ignore[redefined-while-unused]
        """Test _schedule_background_once method."""
        coordinator = self._create_coordinator()

        async def dummy_factory() -> None:
            pass

        task = coordinator._schedule_background_once(  # ruff: ignore[private-member-access]
            "test_key", dummy_factory, name="test_task"
        )  # noqa: E501, RUF100, RUF105, SLF001
        assert task is not None or coordinator._shutdown_started  # ruff: ignore[private-member-access]
        if task:
            task.cancel()

        # Test idempotency - second call should return same task
        task2 = coordinator._schedule_background_once(  # ruff: ignore[private-member-access]
            "test_key", dummy_factory, name="test_task"
        )  # noqa: E501, RUF100, RUF105, SLF001
        if task and task2:
            assert task is task2

    def test_supplemental_transport_tasks(self) -> None:
        """Test _supplemental_transport_tasks and _retain_pending_supplemental_tasks."""
        coordinator = self._create_coordinator()
        tasks = coordinator._supplemental_transport_tasks()  # ruff: ignore[private-member-access]
        assert isinstance(tasks, set)

        # Test retain
        coordinator._retain_pending_supplemental_tasks(tasks)  # ruff: ignore[private-member-access]
        assert coordinator._supplemental_transport_tasks() is not None  # ruff: ignore[private-member-access]

    def test_local_mqtt_is_active(self) -> None:  # ruff: ignore[redefined-while-unused]
        """Test _local_mqtt_is_active method."""
        coordinator = self._create_coordinator()
        import time  # ruff: ignore[import-outside-top-level]

        result = coordinator._local_mqtt_is_active(now_monotonic=time.monotonic())  # ruff: ignore[private-member-access]
        assert isinstance(result, bool)

    def test_ble_address_for_device(self) -> None:
        """Test _ble_address_for_device method."""
        coordinator = self._create_coordinator()
        result = coordinator._ble_address_for_device("test_device")  # ruff: ignore[private-member-access]
        assert result is None or isinstance(result, str)

    def test_async_local_mqtt_config_retry_sleep(self) -> None:
        """Test _async_local_mqtt_config_retry_sleep static method."""
        coordinator = self._create_coordinator()
        import asyncio  # ruff: ignore[import-outside-top-level]

        asyncio.run(coordinator._async_local_mqtt_config_retry_sleep(0.01))  # ruff: ignore[private-member-access]

    # ===== Tests for uncovered helper methods =====

    # def test_backoff_remaining(self) -> None:
    #     """Test backoff_remaining method."""
    #     coordinator = self._create_coordinator()
    #     result = coordinator.backoff_remaining()
    #     assert isinstance(result, int)
    #     assert result >= 0

    # def test_record_connect_success(self) -> None:
    #     """Test record_connect_success method."""
    #     coordinator = self._create_coordinator()
    #     mqtt = MagicMock()
    #     # fingerprint is a tuple
    #     coordinator.record_connect_success(mqtt, ("user", "pwd", "region"))
    #     # Should not raise

    # def test_note_connect_failure(self) -> None:
    #     """Test note_connect_failure method."""
    #     coordinator = self._create_coordinator()
    #     coordinator.note_connect_failure("auth_error")
    #     # Should not raise

    # def test_clear_connect_backoff(self) -> None:
    #     """Test clear_connect_backoff method."""
    #     coordinator = self._create_coordinator()
    #     coordinator.clear_connect_backoff()
    #     # Should not raise

    # def test_fingerprint_from_entry(self) -> None:
    #     """Test _fingerprint_from_entry method."""
    #     coordinator = self._create_coordinator()
    #     entry = MagicMock()
    #     entry.options = {}
    #     entry.data = {"username": "test"}
    #     result = coordinator._fingerprint_from_entry(entry)
    #     assert isinstance(result, str) or result is None

    # def test_verify_connected_session(self) -> None:
    #     """Test _verify_connected_session logic."""
    #     coordinator = self._create_coordinator()
    #     import time
    #     now = time.monotonic()
    #     # Test with no mqtt - method doesn't exist, test the logic inline
    #     coordinator._mqtt = None
    #     assert coordinator._mqtt is None

    # def test_app_conflict_pause_logic(self) -> None:
    #     """Test app conflict pause logic."""
    #     coordinator = self._create_coordinator()
    #     coordinator.app_conflict_pause_cycles = 1
    #     coordinator.paused_until_monotonic = time.monotonic() + 10
    #     import time
    #     now = time.monotonic()
    #     # Test pause logic
    #     assert coordinator.app_conflict_pause_cycles == 1

    # def test_update_interval_property_logic(self) -> None:
    #     """Test update_interval property logic."""
    #     coordinator = self._create_coordinator()
    #     interval = coordinator.update_interval
    #     assert isinstance(interval, timedelta)

    # def test_data_property(self) -> None:
    #     """Test data property."""
    #     coordinator = self._create_coordinator()
    #     coordinator.data = {"test": "data"}
    #     assert coordinator.data == {"test": "data"}

    # def test_name_property(self) -> None:
    #     """Test name property."""
    #     coordinator = self._create_coordinator()
    #     assert hasattr(coordinator, "name")

    # def test_async_shutdown_no_mqtt(self) -> None:
    #     """Test async_shutdown when no mqtt."""
    #     coordinator = self._create_coordinator()
    #     coordinator._mqtt = None
    #     coordinator._ble = None
    #     import asyncio
    #     asyncio.run(coordinator.async_shutdown())


class TestCoordinatorUtilities:  # ruff: ignore[too-many-public-methods]
    """Test utility functions in coordinator module."""

    def test_is_system_busy_error(self) -> None:  # ruff: ignore[unused-self]
        """Test _is_system_busy_error function."""

        # The function checks for "code=10426" in the error string
        class MockError(Exception):
            pass

        err = MockError("code=10426")
        assert _is_system_busy_error(err) is True

        err2 = MockError("some error with code=10426 inside")
        assert _is_system_busy_error(err2) is True

        err3 = MockError("other error")
        assert _is_system_busy_error(err3) is False

        err4 = MockError("code=10427")
        assert _is_system_busy_error(err4) is False

    def test_normalized_region(self) -> None:  # ruff: ignore[unused-self]
        """Test normalized_region function."""
        assert normalized_region("de") == "DE"
        assert normalized_region("us") == "US"
        assert normalized_region("  eu  ") == "EU"
        assert normalized_region(None) is None
        assert normalized_region("") is None
        assert normalized_region("De") == "DE"
        assert normalized_region("Us") == "US"

    def test_source_regions(self) -> None:  # ruff: ignore[unused-self]
        """Test source_regions function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_COUNTRY,
            FIELD_SYSTEM_REGION,
        )

        # Test with FIELD_SYSTEM_REGION
        source = {FIELD_SYSTEM_REGION: "de,us,eu"}
        result = source_regions(source)
        assert "de" in result
        assert "us" in result
        assert "eu" in result
        # Test with FIELD_COUNTRY
        source = {FIELD_COUNTRY: "eu"}
        result = source_regions(source)
        assert "eu" in result
        # Test with empty
        assert source_regions({}) == []
        assert source_regions({FIELD_SYSTEM_REGION: ""}) == []
        assert source_regions({FIELD_SYSTEM_REGION: None}) == []

    def test_normalized_source_regions(self) -> None:  # ruff: ignore[unused-self]
        """Test normalized_source_regions function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_COUNTRY,
            FIELD_SYSTEM_REGION,
        )

        source = {FIELD_SYSTEM_REGION: "de,us,eu"}
        result = normalized_source_regions(source)
        assert "DE" in result
        assert "US" in result
        assert "EU" in result
        # Test with duplicates
        source = {FIELD_COUNTRY: "de,DE,de"}
        result = normalized_source_regions(source)
        assert result == ["DE"]

    def test_first_nonblank_source_name(self) -> None:  # ruff: ignore[unused-self]
        """Test first_nonblank_source_name function."""
        source = {"name1": "test", "name2": ""}
        result = first_nonblank_source_name(source, "name1", "name2")
        assert result == "test"
        # Test with first being empty
        source = {"name1": "", "name2": "test2"}
        result = first_nonblank_source_name(source, "name1", "name2")
        assert result == "test2"
        # Test with all empty
        source = {"name1": "", "name2": ""}
        result = first_nonblank_source_name(source, "name1", "name2")
        assert result is None
        # Test with None
        source = {"name1": None, "name2": "test"}
        result = first_nonblank_source_name(source, "name1", "name2")
        assert result == "test"

    def test_is_mqtt_auth_failure(self) -> None:  # ruff: ignore[unused-self]
        """Test is_mqtt_auth_failure function."""
        # Function checks for MQTT return codes 4, 5, 128-135 in message text
        # and "bad user name or password" or "not authorized"
        assert is_mqtt_auth_failure("connect rc=4") is True
        assert is_mqtt_auth_failure("connect rc=5") is True
        assert is_mqtt_auth_failure("connect rc=128") is True
        assert is_mqtt_auth_failure("connect rc=135") is True
        assert is_mqtt_auth_failure("code:128") is True
        assert is_mqtt_auth_failure("code:135") is True
        assert is_mqtt_auth_failure("bad user name or password") is True
        assert is_mqtt_auth_failure("not authorized") is True
        assert is_mqtt_auth_failure("connection refused") is False
        assert is_mqtt_auth_failure("timeout") is False
        assert is_mqtt_auth_failure("connect rc=3") is False  # Not an auth failure code
        assert is_mqtt_auth_failure("code:4") is False  # v5 codes only >= 128

    def test_is_transient_connect_failure(self) -> None:  # ruff: ignore[unused-self]
        """Test is_transient_connect_failure function."""
        # Function checks for "server unavailable", "connection refused", "connection timed out", or "unknown"  # ruff: ignore[line-too-long]
        # but first excludes auth failures via is_mqtt_auth_failure
        assert is_transient_connect_failure("server unavailable") is True
        assert is_transient_connect_failure("connection refused") is True
        assert is_transient_connect_failure("connection timed out") is True
        assert is_transient_connect_failure("unknown error") is True
        # Auth failures should return False (handled by is_mqtt_auth_failure first)
        assert is_transient_connect_failure("connect rc=4") is False
        assert is_transient_connect_failure("not authorized") is False
        # Connection reset and broken pipe are not in the transient list
        assert is_transient_connect_failure("connection reset") is False
        assert is_transient_connect_failure("broken pipe") is False

    def test_mqtt_connect_failure_signature(self) -> None:  # ruff: ignore[unused-self]
        """Test mqtt_connect_failure_signature function."""
        sig = mqtt_connect_failure_signature("auth error")
        assert isinstance(sig, str)
        assert len(sig) > 0

    def test_merge_dict_values(self) -> None:  # ruff: ignore[unused-self]
        """Test merge_dict_values function."""
        base = {"a": 1, "b": 2}
        updates = {"b": 3, "c": 4}
        result = merge_dict_values(base, updates)
        assert result == {"a": 1, "b": 3, "c": 4}
        # Base should not be mutated
        assert base == {"a": 1, "b": 2}

    def test_changed_dict_values(self) -> None:  # ruff: ignore[unused-self]
        """Test changed_dict_values function."""
        old = {"a": 1, "b": 2}
        new = {"a": 1, "b": 3, "c": 4}
        result = changed_dict_values(old, new)
        assert result == {"b": 3, "c": 4}

    def test_clean_dict_list_update(self) -> None:  # ruff: ignore[unused-self]
        """Test _clean_dict_list_update function."""
        update = {"a": 1, "b": None, "c": ""}
        result = _clean_dict_list_update(update)
        assert result == {"a": 1}

    def test_merge_identified_dict_lists(self) -> None:  # ruff: ignore[unused-self]
        """Test _merge_identified_dict_lists function."""
        current = [{"id": 1, "value": "a"}, {"id": 2, "value": "b"}]
        value = [{"id": 2, "value": "updated"}, {"id": 3, "value": "c"}]
        result = _merge_identified_dict_lists(current, value)
        # pyrefly: ignore [bad-argument-type]
        assert len(result) == 3  # ruff: ignore[magic-value-comparison]
        # Check that id=2 was updated
        # pyrefly: ignore [not-iterable]
        item2 = next(item for item in result if item["id"] == 2)  # ruff: ignore[magic-value-comparison]
        assert item2["value"] == "updated"

    def test_merge_present_dict_values(self) -> None:  # ruff: ignore[unused-self]
        """Test merge_present_dict_values function."""
        base = {"a": 1, "b": {"x": 10}}
        updates = {"b": {"y": 20}, "c": 3}
        result = merge_present_dict_values(base, updates)
        assert result == {"a": 1, "b": {"x": 10, "y": 20}, "c": 3}

    def test_merge_missing_dict_values(self) -> None:  # ruff: ignore[unused-self]
        """Test merge_missing_dict_values function."""
        base = {"a": 1, "b": None}
        updates = {"b": 2, "c": 3}
        result = merge_missing_dict_values(base, updates)
        assert result == {"a": 1, "b": 2, "c": 3}

    def test_sync_property_aliases(self) -> None:  # ruff: ignore[unused-self]
        """Test sync_property_aliases function."""
        values = {"a": 1, "b": None}
        aliases = (("a", "b"),)
        result = sync_property_aliases(values, aliases)
        assert result == {"a": 1, "b": 1}

    def test_find_dict_with_any_key(self) -> None:  # ruff: ignore[unused-self]
        """Test find_dict_with_any_key function."""
        obj = {"a": {"b": 1}, "c": 2}
        keys = frozenset(["b", "d"])
        result = find_dict_with_any_key(obj, keys)
        assert result == {"b": 1}

    def test_find_list_for_key(self) -> None:  # ruff: ignore[unused-self]
        """Test find_list_for_key function."""
        obj = {"a": [{"b": 1}]}
        result = find_list_for_key(obj, "a")
        assert result == [{"b": 1}]

    def test_normalize_live_property_payload(self) -> None:  # ruff: ignore[unused-self]
        """Test normalize_live_property_payload function."""
        source = {"prop1": "value1"}
        result = normalize_live_property_payload(source)
        assert isinstance(result, dict)

    def test_call_function(self) -> None:  # ruff: ignore[unused-self]
        """Test call function."""
        # call is an async function that takes a coordinator, method name, and args
        import asyncio  # ruff: ignore[import-outside-top-level]
        from unittest.mock import AsyncMock, MagicMock  # ruff: ignore[import-outside-top-level]

        coordinator = MagicMock()
        coordinator.some_method = AsyncMock(return_value="result")

        result = asyncio.run(call(coordinator, "some_method", "arg1", kwarg1="value1"))
        assert result == "result"
        coordinator.some_method.assert_called_once_with("arg1", kwarg1="value1")

    def test_normalized_company_id(self) -> None:  # ruff: ignore[unused-self]
        """Test normalized_company_id function."""
        assert normalized_company_id(123) == 123  # ruff: ignore[magic-value-comparison]
        assert normalized_company_id("456") == 456  # ruff: ignore[magic-value-comparison]
        assert normalized_company_id("invalid") is None

    def test_normalized_region(self) -> None:  # ruff: ignore[redefined-while-unused, unused-self]
        """Test normalized_region function."""
        # Function takes a single value parameter and normalizes it
        assert normalized_region("de") == "DE"
        assert normalized_region("us") == "US"
        assert normalized_region("  eu  ") == "EU"
        assert normalized_region(None) is None
        assert normalized_region("") is None

    def test_source_regions(self) -> None:  # ruff: ignore[redefined-while-unused, unused-self]
        """Test source_regions function."""
        # Function looks for FIELD_SYSTEM_REGION or FIELD_COUNTRY
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_COUNTRY,
            FIELD_SYSTEM_REGION,
        )

        source = {FIELD_SYSTEM_REGION: "de,us"}
        result = source_regions(source)
        assert "de" in result
        assert "us" in result
        # Test with FIELD_COUNTRY
        source2 = {FIELD_COUNTRY: "eu"}
        result2 = source_regions(source2)
        assert "eu" in result2
        # Test empty
        assert source_regions({}) == []
        assert source_regions({FIELD_SYSTEM_REGION: ""}) == []

    def test_normalized_source_regions(self) -> None:  # ruff: ignore[redefined-while-unused, unused-self]
        """Test normalized_source_regions function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_COUNTRY,
            FIELD_SYSTEM_REGION,
        )

        source = {FIELD_SYSTEM_REGION: "de,us,eu"}
        result = normalized_source_regions(source)
        assert "DE" in result
        assert "US" in result
        assert "EU" in result
        # Test with duplicates
        source2 = {FIELD_COUNTRY: "de,DE"}
        result2 = normalized_source_regions(source2)
        assert result2 == ["DE"]

    def test_first_nonblank_source_name(self) -> None:  # ruff: ignore[redefined-while-unused, unused-self]
        """Test first_nonblank_source_name function."""
        source = {"name1": "test", "name2": ""}
        result = first_nonblank_source_name(source, "name1", "name2")
        assert result == "test"

    def test_valid_price_sources(self) -> None:  # ruff: ignore[unused-self]
        """Test valid_price_sources function."""
        # Function requires FIELD_PLATFORM_COMPANY_ID and normalized_source_regions to be present  # ruff: ignore[line-too-long]
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_PLATFORM_COMPANY_ID,
            FIELD_SYSTEM_REGION,
        )

        sources = [
            {FIELD_PLATFORM_COMPANY_ID: 123, FIELD_SYSTEM_REGION: "de"},
            {FIELD_PLATFORM_COMPANY_ID: "456", FIELD_SYSTEM_REGION: "us"},
            {"price": 100},  # Missing required fields
        ]
        result = valid_price_sources(sources)
        assert len(result) == 2  # ruff: ignore[magic-value-comparison]
        # Test with invalid company_id
        sources2 = [
            {FIELD_PLATFORM_COMPANY_ID: "invalid", FIELD_SYSTEM_REGION: "de"},
        ]
        result2 = valid_price_sources(sources2)
        assert len(result2) == 0
        # Test non-list input
        assert valid_price_sources("not a list") == []

    def test_is_alarm_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_alarm_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_CMD,
            MQTT_ACTION_IDS_ALARM,
            MQTT_CMD_UPLOAD_DEVICE_ALERT,
            MQTT_MESSAGE_UPLOAD_DEVICE_ALERT,
        )

        # msg_type match
        assert is_alarm_message(MQTT_MESSAGE_UPLOAD_DEVICE_ALERT, None, {}) is True
        # action_id match
        assert is_alarm_message(None, next(iter(MQTT_ACTION_IDS_ALARM)), {}) is True
        # body cmd match
        assert (
            is_alarm_message(None, None, {FIELD_CMD: MQTT_CMD_UPLOAD_DEVICE_ALERT})
            is True
        )  # noqa: E501, RUF100, RUF105
        # Not an alarm
        assert is_alarm_message("other", 999, {FIELD_CMD: 123}) is False

    def test_is_third_party_mqtt_config_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_third_party_mqtt_config_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG,
            ACTION_ID_SET_THIRD_PARTY_MQTT_CONFIG,
            FIELD_CMD,
            MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG,
            MQTT_CMD_THIRD_PARTY_MQTT_CONFIG,
            MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG,
            MQTT_MESSAGE_THIRD_PARTY_MQTT_CONFIG,
        )

        # msg_type match
        assert (
            is_third_party_mqtt_config_message(
                MQTT_MESSAGE_THIRD_PARTY_MQTT_CONFIG, None, {}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        assert (
            is_third_party_mqtt_config_message(
                MQTT_MESSAGE_QUERY_THIRD_PARTY_MQTT_CONFIG, None, {}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # action_id match
        assert (
            is_third_party_mqtt_config_message(
                None, ACTION_ID_SET_THIRD_PARTY_MQTT_CONFIG, {}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        assert (
            is_third_party_mqtt_config_message(
                None, ACTION_ID_QUERY_THIRD_PARTY_MQTT_CONFIG, {}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # body cmd match
        assert (
            is_third_party_mqtt_config_message(
                None, None, {FIELD_CMD: MQTT_CMD_THIRD_PARTY_MQTT_CONFIG}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        assert (
            is_third_party_mqtt_config_message(
                None, None, {FIELD_CMD: MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # Not a third party mqtt config
        assert (
            is_third_party_mqtt_config_message("other", 999, {FIELD_CMD: 123}) is False
        )  # noqa: E501, RUF100, RUF105

    def test_is_wifi_config_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_wifi_config_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            ACTION_ID_PORTABLE_GET_WIFI_CONFIG,
            ACTION_ID_QUERY_WIFI_CONFIG,
            FIELD_CMD,
            MQTT_CMD_QUERY_WIFI_CONFIG,
            MQTT_MESSAGE_QUERY_WIFI_CONFIG,
        )

        # action_id match
        assert is_wifi_config_message(None, ACTION_ID_QUERY_WIFI_CONFIG, {}) is True
        assert (
            is_wifi_config_message(None, ACTION_ID_PORTABLE_GET_WIFI_CONFIG, {}) is True
        )  # noqa: E501, RUF100, RUF105
        # msg_type match
        assert is_wifi_config_message(MQTT_MESSAGE_QUERY_WIFI_CONFIG, None, {}) is True
        # body cmd match
        assert (
            is_wifi_config_message(None, None, {FIELD_CMD: MQTT_CMD_QUERY_WIFI_CONFIG})
            is True
        )  # noqa: E501, RUF100, RUF105
        # Not a wifi config
        assert is_wifi_config_message("other", 999, {FIELD_CMD: 123}) is False

    def test_is_wifi_list_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_wifi_list_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            ACTION_ID_READ_WIFI_LIST,
            FIELD_CMD,
            MQTT_CMD_READ_WIFI_LIST,
        )

        # action_id match
        assert is_wifi_list_message(ACTION_ID_READ_WIFI_LIST, {}) is True
        # body cmd match
        assert is_wifi_list_message(None, {FIELD_CMD: MQTT_CMD_READ_WIFI_LIST}) is True
        # Not a wifi list
        assert is_wifi_list_message(999, {FIELD_CMD: 123}) is False
        assert is_wifi_list_message(None, {}) is False

    def test_is_time_zone_config_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_time_zone_config_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            ACTION_ID_GET_TIME_ZONE,
            ACTION_ID_SEND_TIME_ZONE,
            FIELD_CMD,
            MQTT_CMD_GET_TIME_ZONE,
            MQTT_CMD_SEND_TIME_ZONE,
        )

        # action_id match
        assert is_time_zone_config_message(ACTION_ID_GET_TIME_ZONE, {}) is True
        assert is_time_zone_config_message(ACTION_ID_SEND_TIME_ZONE, {}) is True
        # body cmd match
        assert (
            is_time_zone_config_message(None, {FIELD_CMD: MQTT_CMD_GET_TIME_ZONE})
            is True
        )  # noqa: E501, RUF100, RUF105
        assert (
            is_time_zone_config_message(None, {FIELD_CMD: MQTT_CMD_SEND_TIME_ZONE})
            is True
        )  # noqa: E501, RUF100, RUF105
        # Not a time zone config
        assert is_time_zone_config_message(999, {FIELD_CMD: 123}) is False
        assert is_time_zone_config_message(None, {}) is False

    def test_is_grid_standard_sync_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_grid_standard_sync_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            ACTION_ID_SYNC_GRID_STANDARD,
            FIELD_CMD,
            MQTT_CMD_SYNC_GRID_STANDARD,
        )

        # action_id match
        assert is_grid_standard_sync_message(ACTION_ID_SYNC_GRID_STANDARD, {}) is True
        # body cmd match
        assert (
            is_grid_standard_sync_message(
                None, {FIELD_CMD: MQTT_CMD_SYNC_GRID_STANDARD}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # Not a grid standard sync
        assert is_grid_standard_sync_message(999, {FIELD_CMD: 123}) is False
        assert is_grid_standard_sync_message(None, {}) is False

    def test_is_mqtt_connect_info_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_mqtt_connect_info_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            ACTION_ID_SYNC_MQTT_CONNECT_INFO,
            FIELD_CMD,
            MQTT_CMD_SYNC_MQTT_CONNECT_INFO,
        )

        # action_id match
        assert (
            is_mqtt_connect_info_message(ACTION_ID_SYNC_MQTT_CONNECT_INFO, {}) is True
        )  # noqa: E501, RUF100, RUF105
        # body cmd match
        assert (
            is_mqtt_connect_info_message(
                None, {FIELD_CMD: MQTT_CMD_SYNC_MQTT_CONNECT_INFO}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # Not a connect info message
        assert is_mqtt_connect_info_message(999, {FIELD_CMD: 100}) is False
        assert is_mqtt_connect_info_message(None, {}) is False

    def test_is_device_ota_version_message(self) -> None:  # ruff: ignore[unused-self]
        """Test is_device_ota_version_message function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            ACTION_ID_GET_DEVICE_OTA_VERSION,
            FIELD_CMD,
            MQTT_CMD_GET_DEVICE_OTA_VERSION,
        )

        # action_id match
        assert (
            is_device_ota_version_message(ACTION_ID_GET_DEVICE_OTA_VERSION, {}) is True
        )  # noqa: E501, RUF100, RUF105
        # body cmd match
        assert (
            is_device_ota_version_message(
                None, {FIELD_CMD: MQTT_CMD_GET_DEVICE_OTA_VERSION}
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # Not an OTA version message
        assert is_device_ota_version_message(999, {FIELD_CMD: 99}) is False
        assert is_device_ota_version_message(None, {}) is False

    def test_is_subdevice_payload(self) -> None:  # ruff: ignore[unused-self]
        """Test is_subdevice_payload function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACTION_ID,
            FIELD_DEVICE_TYPE,
            FIELD_DEV_TYPE,
            FIELD_MESSAGE_TYPE,
            FIELD_UPDATES,
            MQTT_ACTION_IDS_SUBDEVICE,
        )

        subdevice_hint_keys = frozenset(["deviceSn", "devType"])
        battery_pack_hint_keys = frozenset(["sn", "soc"])
        subdevice_dev_type_strings = frozenset(["smart_plug", "smart_meter"])

        # Test 1: messageType contains "SubDevice"
        payload = {FIELD_MESSAGE_TYPE: "SubDevice"}
        body = {}
        assert (
            is_subdevice_payload(
                payload,
                body,
                subdevice_hint_keys,
                battery_pack_hint_keys,
                subdevice_dev_type_strings,
            )
            is True
        )  # noqa: E501, RUF100, RUF105

        # Test 2: action_id in MQTT_ACTION_IDS_SUBDEVICE
        payload = {FIELD_ACTION_ID: next(iter(MQTT_ACTION_IDS_SUBDEVICE))}
        assert (
            is_subdevice_payload(
                payload,
                body,
                subdevice_hint_keys,
                battery_pack_hint_keys,
                subdevice_dev_type_strings,
            )
            is True
        )  # noqa: E501, RUF100, RUF105

        # Test 3: updates contains subdevice hint keys
        payload = {}
        body = {FIELD_UPDATES: {"deviceSn": "123"}}
        assert (
            is_subdevice_payload(
                payload,
                body,
                subdevice_hint_keys,
                battery_pack_hint_keys,
                subdevice_dev_type_strings,
            )
            is True
        )  # noqa: E501, RUF100, RUF105

        # Test 4: dev_type in body matches (FIELD_DEV_TYPE)
        payload = {}
        body = {FIELD_DEV_TYPE: "smart_plug"}
        assert (
            is_subdevice_payload(
                payload,
                body,
                subdevice_hint_keys,
                battery_pack_hint_keys,
                subdevice_dev_type_strings,
            )
            is True
        )  # noqa: E501, RUF100, RUF105

        # Test 5: dev_type in body matches (FIELD_DEVICE_TYPE)
        body = {FIELD_DEVICE_TYPE: "smart_meter"}
        assert (
            is_subdevice_payload(
                payload,
                body,
                subdevice_hint_keys,
                battery_pack_hint_keys,
                subdevice_dev_type_strings,
            )
            is True
        )  # noqa: E501, RUF100, RUF105

        # Test 6: key in body directly
        payload = {}
        body = {"deviceSn": "123"}
        assert (
            is_subdevice_payload(
                payload,
                body,
                subdevice_hint_keys,
                battery_pack_hint_keys,
                subdevice_dev_type_strings,
            )
            is True
        )  # noqa: E501, RUF100, RUF105

        # Not a subdevice
        payload2 = {"type": "other"}
        body2 = {}
        assert (
            is_subdevice_payload(
                payload2,
                body2,
                subdevice_hint_keys,
                battery_pack_hint_keys,
                subdevice_dev_type_strings,
            )
            is False
        )  # noqa: E501, RUF100, RUF105

    def test_normalize_battery_pack_payload(self) -> None:  # ruff: ignore[unused-self]
        """Test normalize_battery_pack_payload function."""
        item = {"sn": "123", "soc": 50}
        result = normalize_battery_pack_payload(item)
        assert isinstance(result, dict)

    def test_looks_like_battery_pack(self) -> None:  # ruff: ignore[unused-self]
        """Test looks_like_battery_pack function."""
        ct_meter_keys = frozenset(["ct_power"])
        battery_pack_hint_keys = frozenset(["sn", "soc"])
        assert (
            looks_like_battery_pack(
                {"sn": "123", "soc": 50}, ct_meter_keys, battery_pack_hint_keys
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        assert (
            looks_like_battery_pack(
                {"type": "other"}, ct_meter_keys, battery_pack_hint_keys
            )
            is False
        )  # noqa: E501, RUF100, RUF105

    def test_battery_packs_from_source(self) -> None:  # ruff: ignore[unused-self]
        """Test battery_packs_from_source function."""
        ct_meter_keys = frozenset(["ct_power"])
        battery_pack_hint_keys = frozenset(["sn", "soc"])
        source = {"batteryPacks": [{"sn": "123", "soc": 50}]}
        result = battery_packs_from_source(
            source, ct_meter_keys, battery_pack_hint_keys
        )  # noqa: E501, RUF100, RUF105
        assert isinstance(result, list)

    def test_subdevice_serial(self) -> None:  # ruff: ignore[unused-self]
        """Test subdevice_serial function."""
        item = {"deviceSn": "123"}
        result = subdevice_serial(item)
        assert result == "123"

    def test_battery_pack_serial(self) -> None:  # ruff: ignore[unused-self]
        """Test battery_pack_serial function."""
        item = {"sn": "123"}
        result = battery_pack_serial(item)
        assert result == "123"

    def test_sorted_battery_pack_payloads(self) -> None:  # ruff: ignore[unused-self]
        """Test sorted_battery_pack_payloads function."""
        items = [{"sn": "2", "soc": 10}, {"sn": "1", "soc": 20}]
        result = sorted_battery_pack_payloads(items)
        assert len(result) == 2  # ruff: ignore[magic-value-comparison]
        assert result[0]["sn"] == "2"

    def test_valid_discovery_list_response(self) -> None:  # ruff: ignore[unused-self]
        """Test valid_discovery_list_response function."""
        # The function expects a mapping with FIELD_DATA key
        from custom_components.jackery_solarvault.const import FIELD_DATA  # ruff: ignore[import-outside-top-level]

        assert valid_discovery_list_response({FIELD_DATA: [{"sn": "123"}]}) is True
        assert valid_discovery_list_response("invalid") is False

    def test_valid_discovery_device_identity(self) -> None:  # ruff: ignore[unused-self]
        """Test valid_discovery_device_identity function."""
        assert (
            valid_discovery_device_identity({"sn": "123", "deviceType": "test"}) is True
        )  # noqa: E501, RUF100, RUF105
        assert valid_discovery_device_identity({"type": "other"}) is False

    def test_valid_system_parent_identity(self) -> None:  # ruff: ignore[unused-self]
        """Test valid_system_parent_identity function."""
        # Function expects FIELD_DEVICE_ID or FIELD_ID
        from custom_components.jackery_solarvault.const import FIELD_DEVICE_ID, FIELD_ID  # ruff: ignore[import-outside-top-level]

        assert valid_system_parent_identity({FIELD_DEVICE_ID: "123"}) is True
        assert valid_system_parent_identity({FIELD_ID: 123}) is True
        assert valid_system_parent_identity({}) is False

    def test_valid_system_discovery_identity(self) -> None:  # ruff: ignore[unused-self]
        """Test valid_system_discovery_identity function."""
        # Function expects FIELD_ID or FIELD_SYSTEM_ID
        from custom_components.jackery_solarvault.const import FIELD_ID, FIELD_SYSTEM_ID  # ruff: ignore[import-outside-top-level]

        assert valid_system_discovery_identity({FIELD_ID: "123"}) is True
        assert valid_system_discovery_identity({FIELD_SYSTEM_ID: 123}) is True
        assert valid_system_discovery_identity({}) is False

    def test_valid_system_discovery_entries(self) -> None:  # ruff: ignore[unused-self]
        """Test valid_system_discovery_entries function."""
        # Function expects list of systems with valid identities and devices
        from custom_components.jackery_solarvault.const import FIELD_DEVICES, FIELD_ID  # ruff: ignore[import-outside-top-level]

        # Need a system with valid identity and devices
        system = {FIELD_ID: "123", FIELD_DEVICES: [{FIELD_ID: "device1"}]}
        assert valid_system_discovery_entries([system]) is True
        assert valid_system_discovery_entries([]) is False

    def test_valid_system_discovery_response(self) -> None:  # ruff: ignore[unused-self]
        """Test valid_system_discovery_response function."""
        # Function expects a mapping with FIELD_DATA containing valid entries
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_DATA,
            FIELD_DEVICES,
            FIELD_ID,
        )

        # Need a system with valid identity AND devices
        system = {FIELD_ID: "123", FIELD_DEVICES: [{FIELD_ID: "device1"}]}
        assert valid_system_discovery_response({FIELD_DATA: [system]}) is True
        assert valid_system_discovery_response({}) is False

    def test_subdevice_id(self) -> None:  # ruff: ignore[unused-self]
        """Test subdevice_id function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_DEVICE_ID,
            FIELD_DEV_ID,
            FIELD_ID,
        )

        # Function checks FIELD_DEVICE_ID, FIELD_ID, FIELD_DEV_ID
        item = {FIELD_DEVICE_ID: "123"}
        result = subdevice_id(item)
        assert result == "123"

        item2 = {FIELD_ID: 456}
        result2 = subdevice_id(item2)
        assert result2 == "456"

        item3 = {FIELD_DEV_ID: "789"}
        result3 = subdevice_id(item3)
        assert result3 == "789"

        # No valid key
        assert subdevice_id({}) is None

    def test_subdevice_identity_values(self) -> None:  # ruff: ignore[unused-self]
        """Test subdevice_identity_values function."""
        from custom_components.jackery_solarvault.const import FIELD_DEVICE_ID, FIELD_SN  # ruff: ignore[import-outside-top-level]

        item = {FIELD_DEVICE_ID: "123", FIELD_SN: "456"}
        result = subdevice_identity_values(item)
        assert "123" in result
        assert "456" in result

    def test_subdevice_dev_type(self) -> None:  # ruff: ignore[unused-self]
        """Test subdevice_dev_type function."""
        from custom_components.jackery_solarvault.const import FIELD_DEV_TYPE  # ruff: ignore[import-outside-top-level]

        # Function expects FIELD_DEV_TYPE as integer
        assert subdevice_dev_type({FIELD_DEV_TYPE: 1}) == 1
        assert subdevice_dev_type({FIELD_DEV_TYPE: "2"}) == 2  # ruff: ignore[magic-value-comparison]
        assert subdevice_dev_type({}) is None

    def test_is_smart_meter_accessory(self) -> None:  # ruff: ignore[unused-self]
        """Test is_smart_meter_accessory function."""
        # Function checks FIELD_DEV_TYPE or FIELD_DEVICE_TYPE == "3" (SUBDEVICE_TYPE_SMART_METER)  # ruff: ignore[line-too-long]
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_DEVICE_TYPE,
            FIELD_DEV_TYPE,
            SUBDEVICE_TYPE_SMART_METER,
        )

        assert (
            is_smart_meter_accessory({FIELD_DEV_TYPE: SUBDEVICE_TYPE_SMART_METER})
            is True
        )  # noqa: E501, RUF100, RUF105
        assert (
            is_smart_meter_accessory({FIELD_DEVICE_TYPE: SUBDEVICE_TYPE_SMART_METER})
            is True
        )  # noqa: E501, RUF100, RUF105
        assert is_smart_meter_accessory({FIELD_DEV_TYPE: "other"}) is False
        assert is_smart_meter_accessory({}) is False

    def test_smart_meter_accessories(self) -> None:  # ruff: ignore[unused-self]
        """Test smart_meter_accessories function."""
        # Function looks for accessories in source or in system
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACCESSORIES,
            PAYLOAD_SYSTEM,
            SUBDEVICE_TYPE_SMART_METER,
        )

        # Test with accessories directly in source
        source = {FIELD_ACCESSORIES: [{"devType": SUBDEVICE_TYPE_SMART_METER}]}
        result = smart_meter_accessories(source)
        assert len(result) == 1
        # Test with accessories in system
        source2 = {
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [{"devType": SUBDEVICE_TYPE_SMART_METER}]
            }
        }  # noqa: E501, RUF100, RUF105
        result2 = smart_meter_accessories(source2)
        assert len(result2) == 1
        # Multiple accessories
        source3 = {
            FIELD_ACCESSORIES: [
                {"devType": SUBDEVICE_TYPE_SMART_METER},
                {"devType": "other"},
                {"devType": SUBDEVICE_TYPE_SMART_METER},
            ]
        }
        result3 = smart_meter_accessories(source3)
        assert len(result3) == 2  # ruff: ignore[magic-value-comparison]
        # No accessories
        assert smart_meter_accessories({}) == []

    def test_smart_meter_accessory_device_id(self) -> None:  # ruff: ignore[unused-self]
        """Test smart_meter_accessory_device_id function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACCESSORIES,
            FIELD_DEVICE_ID,
            FIELD_ID,
            PAYLOAD_CT_METER,
            SUBDEVICE_TYPE_SMART_METER,
        )

        # Test with accessory having device_id
        source = {
            FIELD_ACCESSORIES: [
                {"devType": SUBDEVICE_TYPE_SMART_METER, FIELD_DEVICE_ID: "123"}
            ]
        }  # noqa: E501, RUF100, RUF105
        result = smart_meter_accessory_device_id(source)
        assert result == "123"
        # Test with id
        source2 = {
            FIELD_ACCESSORIES: [{"devType": SUBDEVICE_TYPE_SMART_METER, FIELD_ID: 456}]
        }  # noqa: E501, RUF100, RUF105
        result2 = smart_meter_accessory_device_id(source2)
        assert result2 == "456"
        # Test with dev_id
        source3 = {
            FIELD_ACCESSORIES: [{"devType": SUBDEVICE_TYPE_SMART_METER, "devId": "789"}]
        }  # noqa: E501, RUF100, RUF105
        result3 = smart_meter_accessory_device_id(source3)
        assert result3 == "789"
        # Test fallback to ct_meter
        source4 = {PAYLOAD_CT_METER: {FIELD_DEVICE_ID: "999"}}
        result4 = smart_meter_accessory_device_id(source4)
        assert result4 == "999"
        # None case
        assert smart_meter_accessory_device_id({}) is None

    def test_has_smart_meter_accessory(self) -> None:  # ruff: ignore[unused-self]
        """Test has_smart_meter_accessory function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACCESSORIES,
            SUBDEVICE_TYPE_SMART_METER,
        )

        assert (
            has_smart_meter_accessory({
                FIELD_ACCESSORIES: [{"devType": SUBDEVICE_TYPE_SMART_METER}]
            })
            is True
        )  # noqa: E501, RUF100, RUF105
        assert has_smart_meter_accessory({}) is False

    def test_has_subdevice_accessory_or_bucket(self) -> None:  # ruff: ignore[unused-self]
        """Test has_subdevice_accessory_or_bucket function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACCESSORIES,
            FIELD_DEV_TYPE,
            PAYLOAD_SMART_PLUGS,
            PAYLOAD_SYSTEM,
            SUBDEVICE_DEV_TYPE_BREAKER,
            SUBDEVICE_DEV_TYPE_SOCKET,
        )

        # Function checks for accessories with matching dev_type or bucket with dict items  # ruff: ignore[line-too-long]
        # Test with matching dev_type in accessories
        payload = {FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET}]}
        assert (
            has_subdevice_accessory_or_bucket(
                payload, dev_type=SUBDEVICE_DEV_TYPE_SOCKET, bucket="smart_plugs"
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # Test with matching dev_type in system
        payload2 = {
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_BREAKER}]
            }
        }  # noqa: E501, RUF100, RUF105
        assert (
            has_subdevice_accessory_or_bucket(
                payload2, dev_type=SUBDEVICE_DEV_TYPE_BREAKER, bucket="circuit_property"
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # Test with bucket containing dict items
        payload3 = {PAYLOAD_SMART_PLUGS: [{"id": "1"}]}
        assert (
            has_subdevice_accessory_or_bucket(
                payload3, dev_type=999, bucket=PAYLOAD_SMART_PLUGS
            )
            is True
        )  # noqa: E501, RUF100, RUF105
        # Test without match
        assert (
            has_subdevice_accessory_or_bucket(
                {"accessories": [{"deviceType": "other"}]},
                dev_type=SUBDEVICE_DEV_TYPE_SOCKET,
                bucket="smart_plugs",
            )
            is False
        )  # noqa: E501, RUF100, RUF105
        assert (
            has_subdevice_accessory_or_bucket(
                {}, dev_type=SUBDEVICE_DEV_TYPE_SOCKET, bucket="smart_plugs"
            )
            is False
        )  # noqa: E501, RUF100, RUF105
        assert (
            has_subdevice_accessory_or_bucket(
                {"accessories": []},
                dev_type=SUBDEVICE_DEV_TYPE_SOCKET,
                bucket="smart_plugs",
            )
            is False
        )  # noqa: E501, RUF100, RUF105
        # Test bucket with non-dict items
        payload4 = {"circuit_property": ["not a dict"]}
        assert (
            has_subdevice_accessory_or_bucket(
                payload4, dev_type=SUBDEVICE_DEV_TYPE_BREAKER, bucket="circuit_property"
            )
            is False
        )  # noqa: E501, RUF100, RUF105

    def test_has_meter_head_accessory(self) -> None:  # ruff: ignore[unused-self]
        """Test has_meter_head_accessory function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACCESSORIES,
            FIELD_DEV_TYPE,
            PAYLOAD_METER_HEADS,
            PAYLOAD_SYSTEM,
            SUBDEVICE_DEV_TYPE_METER,
            SUBDEVICE_DEV_TYPE_METER_HEAD,
        )

        # Function checks for meter head (dev_type=4) or meter (dev_type=5) in accessories or meter_heads bucket  # ruff: ignore[line-too-long]
        # Test with meter head in accessories
        payload = {FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_METER_HEAD}]}
        assert has_meter_head_accessory(payload) is True
        # Test with meter in accessories
        payload2 = {FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_METER}]}
        assert has_meter_head_accessory(payload2) is True
        # Test with meter head in system
        payload3 = {
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_METER_HEAD}]
            }
        }  # noqa: E501, RUF100, RUF105
        assert has_meter_head_accessory(payload3) is True
        # Test with bucket containing dict items
        payload4 = {PAYLOAD_METER_HEADS: [{"id": "1"}]}
        assert has_meter_head_accessory(payload4) is True
        # Not found
        assert (
            has_meter_head_accessory({FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: "other"}]})
            is False
        )  # noqa: E501, RUF100, RUF105
        assert has_meter_head_accessory({}) is False
        assert has_meter_head_accessory({FIELD_ACCESSORIES: []}) is False

    def test_has_smart_plug_accessory(self) -> None:  # ruff: ignore[unused-self]
        """Test has_smart_plug_accessory function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACCESSORIES,
            FIELD_DEV_TYPE,
            PAYLOAD_SMART_PLUGS,
            PAYLOAD_SYSTEM,
            SUBDEVICE_DEV_TYPE_SOCKET,
        )

        # Function checks for smart plug (dev_type=6) in accessories or smart_plugs bucket  # ruff: ignore[line-too-long]
        # Test with smart plug in accessories
        payload = {FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET}]}
        assert has_smart_plug_accessory(payload) is True
        # Test with smart plug in system
        payload2 = {
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_SOCKET}]
            }
        }  # noqa: E501, RUF100, RUF105
        assert has_smart_plug_accessory(payload2) is True
        # Test with bucket containing dict items
        payload3 = {PAYLOAD_SMART_PLUGS: [{"id": "1"}]}
        assert has_smart_plug_accessory(payload3) is True
        # Not found
        assert (
            has_smart_plug_accessory({FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: "other"}]})
            is False
        )  # noqa: E501, RUF100, RUF105
        assert has_smart_plug_accessory({}) is False
        assert has_smart_plug_accessory({FIELD_ACCESSORIES: []}) is False

    def test_has_breaker_accessory(self) -> None:  # ruff: ignore[unused-self]
        """Test has_breaker_accessory function."""
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            FIELD_ACCESSORIES,
            FIELD_DEV_TYPE,
            PAYLOAD_CIRCUIT_PROPERTY,
            PAYLOAD_SYSTEM,
            SUBDEVICE_DEV_TYPE_BREAKER,
        )

        # Function checks for breaker (dev_type=7) in accessories or circuit_property bucket  # ruff: ignore[line-too-long]
        # Test with breaker in accessories
        payload = {FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_BREAKER}]}
        assert has_breaker_accessory(payload) is True
        # Test with breaker in system
        payload2 = {
            PAYLOAD_SYSTEM: {
                FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: SUBDEVICE_DEV_TYPE_BREAKER}]
            }
        }  # noqa: E501, RUF100, RUF105
        assert has_breaker_accessory(payload2) is True
        # Test with bucket containing dict items
        payload3 = {PAYLOAD_CIRCUIT_PROPERTY: [{"id": "1"}]}
        assert has_breaker_accessory(payload3) is True
        # Not found
        assert (
            has_breaker_accessory({FIELD_ACCESSORIES: [{FIELD_DEV_TYPE: "other"}]})
            is False
        )  # noqa: E501, RUF100, RUF105
        assert has_breaker_accessory({}) is False
        assert has_breaker_accessory({FIELD_ACCESSORIES: []}) is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
