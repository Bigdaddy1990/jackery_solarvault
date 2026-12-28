"""Tests for uncovered paths in button.py to increase coverage."""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault.button import (
    JackeryDeleteStormAlertButton,
    JackeryQueryButton,
    JackeryQueryButtonDescription,
    JackeryReadScheduleButton,
    JackeryRebootButton,
    JackeryRefreshWeatherPlanButton,
    async_setup_entry,
)
from custom_components.jackery_solarvault.const import (
    ACTION_ID_DELETE_STORM_ALERT,
    ACTION_ID_QUERY_WEATHER_PLAN,
    ACTION_ID_REBOOT_DEVICE,
    FIELD_ALERT_ID,
    FIELD_REBOOT,
    MQTT_CMD_DEVICE_PROPERTY_CHANGE,
    MQTT_CMD_NONE,
    MQTT_CMD_QUERY_WEATHER_PLAN,
    MQTT_MESSAGE_CANCEL_WEATHER_ALERT,
    MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
    MQTT_MESSAGE_QUERY_WEATHER_PLAN,
    TIMER_TASK_TYPE_CUSTOM_MODE,
    TIMER_TASK_TYPE_SMART_PLUG,
    TIMER_TASK_TYPE_TIME_ELEC,
)
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError

if TYPE_CHECKING:
    from custom_components.jackery_solarvault.descriptions.button import (
        JackeryButtonDescription,
    )


class TestJackeryQueryButton:
    """Test JackeryQueryButton class."""

    def _create_coordinator(self, data=None) -> MagicMock:  # ruff: ignore[unused-self]  # ruff: ignore[unannotated-parameter]
        """Create a mock coordinator."""
        coordinator = MagicMock()
        coordinator.data = data or {}
        coordinator.config_entry = MagicMock()
        coordinator.config_entry.entry_id = "test_entry"
        coordinator.config_entry.runtime_data = MagicMock()
        coordinator.async_query_system_info = AsyncMock()
        coordinator.async_refresh_documented_http_read = AsyncMock(return_value=True)
        return coordinator

    def _create_query_description(  # ruff: ignore[unused-self]
        self, key: str = "refresh_system_info"
    ) -> JackeryButtonDescription:
        """Create a query button description for testing."""
        return JackeryQueryButtonDescription(
            # pyrefly: ignore [unexpected-keyword]
            key=key,
            # pyrefly: ignore [unexpected-keyword]
            translation_key=key,
            # pyrefly: ignore [bad-argument-type]
            action=lambda c, d: None,
            message_type="test_type",
            action_id=1,
            cmd=2,
        )

    def test_creation(self) -> None:
        """Test query button creation."""
        coordinator = self._create_coordinator()
        description = self._create_query_description()
        sensor = JackeryQueryButton(
            coordinator=coordinator, device_id="test_device", description=description
        )
        assert sensor is not None
        assert sensor._query_description.key == "refresh_system_info"  # ruff: ignore[private-member-access]

    def test_extra_state_attributes(self) -> None:
        """Test extra_state_attributes property."""
        coordinator = self._create_coordinator()
        description = self._create_query_description()
        sensor = JackeryQueryButton(
            coordinator=coordinator, device_id="test_device", description=description
        )
        attrs = sensor.extra_state_attributes
        assert "actionId" in attrs
        assert "cmd" in attrs
        assert "messageType" in attrs


def _mock_publish(coordinator: MagicMock) -> AsyncMock:
    """Capture commands at the coordinator's asynchronous dispatcher boundary."""
    publish = AsyncMock(return_value=None)
    coordinator.configure_mock(_async_publish_command_ble_first=publish)
    return publish


class _CommandButtonTests:
    """Build the same Home device and source availability for command buttons."""

    @staticmethod
    def _create_coordinator(data: dict[str, object] | None = None) -> MagicMock:
        """Create a coordinator double with an explicit transport state."""
        coordinator = MagicMock()
        coordinator.data = data if data is not None else {"test_device": {}}
        coordinator.config_entry = MagicMock()
        coordinator.config_entry.entry_id = "test_entry"
        coordinator.config_entry.runtime_data = MagicMock()
        coordinator.is_entity_source_available.return_value = True
        return coordinator


class TestJackeryRebootButton(_CommandButtonTests):
    """Test JackeryRebootButton class."""

    def test_creation(self) -> None:
        """Test reboot button creation."""
        coordinator = self._create_coordinator()
        sensor = JackeryRebootButton(coordinator=coordinator, device_id="test_device")
        assert sensor is not None
        assert sensor._attr_translation_key == "reboot_device"  # ruff: ignore[private-member-access]

    @pytest.mark.asyncio()
    async def test_async_press(self) -> None:
        """Publish the reboot command and apply its local state after success."""
        coordinator = self._create_coordinator()
        publish = _mock_publish(coordinator)
        apply_patch = MagicMock()
        coordinator.configure_mock(_apply_local_property_patch=apply_patch)
        sensor = JackeryRebootButton(coordinator=coordinator, device_id="test_device")

        await sensor.async_press()

        publish.assert_awaited_once_with(
            "test_device",
            message_type=MQTT_MESSAGE_DEVICE_PROPERTY_CHANGE,
            action_id=ACTION_ID_REBOOT_DEVICE,
            cmd=MQTT_CMD_DEVICE_PROPERTY_CHANGE,
            body_fields={FIELD_REBOOT: 1},
            allow_ble=True,
            allow_cloud=True,
            allow_local_mqtt=False,
        )
        apply_patch.assert_called_once_with("test_device", {FIELD_REBOOT: 1})

    @pytest.mark.asyncio()
    async def test_rejected_reboot_does_not_patch_state(self) -> None:
        """Propagate authentication failure before changing the local state."""
        coordinator = self._create_coordinator()
        publish = _mock_publish(coordinator)
        publish.side_effect = ConfigEntryAuthFailed("invalid session")
        apply_patch = MagicMock()
        coordinator.configure_mock(_apply_local_property_patch=apply_patch)
        sensor = JackeryRebootButton(coordinator=coordinator, device_id="test_device")

        with pytest.raises(ConfigEntryAuthFailed):
            await sensor.async_press()

        publish.assert_awaited_once()
        apply_patch.assert_not_called()


class TestJackeryRefreshWeatherPlanButton(_CommandButtonTests):
    """Test JackeryRefreshWeatherPlanButton class."""

    def test_creation(self) -> None:
        """Test weather plan button creation."""
        coordinator = self._create_coordinator()
        sensor = JackeryRefreshWeatherPlanButton(
            coordinator=coordinator, device_id="test_device"
        )
        assert sensor is not None
        assert sensor._attr_translation_key == "refresh_weather_plan"  # ruff: ignore[private-member-access]

    @pytest.mark.asyncio()
    async def test_async_press(self) -> None:
        """Query the weather plan over BLE and cloud MQTT without a write body."""
        coordinator = self._create_coordinator()
        publish = _mock_publish(coordinator)
        sensor = JackeryRefreshWeatherPlanButton(
            coordinator=coordinator, device_id="test_device"
        )

        await sensor.async_press()

        publish.assert_awaited_once_with(
            "test_device",
            message_type=MQTT_MESSAGE_QUERY_WEATHER_PLAN,
            action_id=ACTION_ID_QUERY_WEATHER_PLAN,
            cmd=MQTT_CMD_QUERY_WEATHER_PLAN,
            body_fields={},
            allow_ble=True,
            allow_cloud=True,
            allow_local_mqtt=False,
        )

    @pytest.mark.asyncio()
    async def test_unavailable_weather_query_does_not_publish(self) -> None:
        """Reject a query when its command sources are unavailable."""
        coordinator = self._create_coordinator()
        coordinator.is_entity_source_available.return_value = False
        publish = _mock_publish(coordinator)
        sensor = JackeryRefreshWeatherPlanButton(
            coordinator=coordinator, device_id="test_device"
        )

        assert not sensor.available
        with pytest.raises(HomeAssistantError) as exc_info:
            await sensor.async_press()

        assert exc_info.value.translation_key == "entity_action_failed"
        publish.assert_not_called()


class TestJackeryReadScheduleButton(_CommandButtonTests):
    """Test JackeryReadScheduleButton class."""

    def test_creation(self) -> None:
        """Test read schedule button creation."""
        coordinator = self._create_coordinator()
        sensor = JackeryReadScheduleButton(
            coordinator=coordinator,
            device_id="test_device",
            config=(1, "test_schedule", "test_schedule"),
        )
        assert sensor is not None
        assert sensor._task_type == 1  # ruff: ignore[private-member-access]

    def test_extra_state_attributes(self) -> None:
        """Test extra_state_attributes property."""
        coordinator = self._create_coordinator()
        sensor = JackeryReadScheduleButton(
            coordinator=coordinator,
            device_id="test_device",
            config=(1, "test_schedule", "test_schedule"),
            plug_sn="plug123",
        )
        attrs = sensor.extra_state_attributes
        assert attrs["taskType"] == 1
        assert attrs["deviceSn"] == "plug123"

    @pytest.mark.parametrize(
        ["task_type", "plug_sn"],
        [
            [TIMER_TASK_TYPE_SMART_PLUG, ""],
            [TIMER_TASK_TYPE_SMART_PLUG, "plug123"],
            [TIMER_TASK_TYPE_CUSTOM_MODE, ""],
            [TIMER_TASK_TYPE_TIME_ELEC, ""],
        ],
    )
    @pytest.mark.asyncio()
    async def test_async_press(self, task_type: int, plug_sn: str) -> None:
        """Forward the schedule bucket, plug identity and both App transports."""
        coordinator = self._create_coordinator()
        coordinator.async_read_device_schedule = AsyncMock(return_value=None)
        sensor = JackeryReadScheduleButton(
            coordinator=coordinator,
            device_id="test_device",
            config=(task_type, "test_schedule", "test_schedule"),
            plug_sn=plug_sn,
        )

        await sensor.async_press()

        coordinator.async_read_device_schedule.assert_awaited_once_with(
            "test_device",
            task_type=task_type,
            plug_sn=plug_sn,
            allow_ble=True,
            allow_cloud=True,
        )


class TestJackeryDeleteStormAlertButton(_CommandButtonTests):
    """Test JackeryDeleteStormAlertButton class."""

    def test_creation(self) -> None:
        """Test delete storm alert button creation."""
        coordinator = self._create_coordinator()
        sensor = JackeryDeleteStormAlertButton(
            coordinator=coordinator,
            device_id="test_device",
            alert_id="alert123",
        )
        assert sensor is not None
        assert sensor._alert_id == "alert123"  # ruff: ignore[private-member-access]

    def test_available_property(self) -> None:
        """Test available property."""
        coordinator = self._create_coordinator({
            "test_device": {"weather_plan": {"storm": [{"alertId": "alert123"}]}}
        })
        sensor = JackeryDeleteStormAlertButton(
            coordinator=coordinator,
            device_id="test_device",
            alert_id="alert123",
        )
        assert sensor.available is True

    @pytest.mark.asyncio()
    async def test_async_press(self) -> None:
        """Cancel only the selected storm alert through the App transports."""
        coordinator = self._create_coordinator({
            "test_device": {"weather_plan": {"storm": [{"alertId": "alert123"}]}}
        })
        publish = _mock_publish(coordinator)
        sensor = JackeryDeleteStormAlertButton(
            coordinator=coordinator,
            device_id="test_device",
            alert_id="alert123",
        )

        await sensor.async_press()

        publish.assert_awaited_once_with(
            "test_device",
            message_type=MQTT_MESSAGE_CANCEL_WEATHER_ALERT,
            action_id=ACTION_ID_DELETE_STORM_ALERT,
            cmd=MQTT_CMD_NONE,
            body_fields={FIELD_ALERT_ID: "alert123"},
            allow_ble=True,
            allow_cloud=True,
            allow_local_mqtt=False,
        )

    @pytest.mark.parametrize("plan_loaded", [True, False])
    @pytest.mark.asyncio()
    async def test_missing_alert_is_not_deleted(self, plan_loaded: bool) -> None:
        """Never delete an unconfirmed alert, even when the plan is unknown."""
        coordinator = self._create_coordinator({
            "test_device": {"weather_plan": {"storm": [{"alertId": "alert123"}]}}
        })
        publish = _mock_publish(coordinator)
        sensor = JackeryDeleteStormAlertButton(
            coordinator=coordinator,
            device_id="test_device",
            alert_id="alert123",
        )
        assert sensor.available
        if plan_loaded:
            coordinator.data["test_device"]["weather_plan"]["storm"] = [
                {"alertId": "alert456"}
            ]
            assert not sensor.available
        else:
            del coordinator.data["test_device"]["weather_plan"]
            assert sensor.available

        with pytest.raises(HomeAssistantError) as exc_info:
            await sensor.async_press()

        assert exc_info.value.translation_key == "entity_action_failed"
        publish.assert_not_called()


class TestAsyncSetupEntry:
    """Test async_setup_entry function."""

    def test_async_setup_entry(self) -> None:  # ruff: ignore[unused-self]
        """Test async_setup_entry function signature and structure."""
        # This test validates the function signature and basic structure
        # Full integration test is complex due to signature caching logic
        # Just verify the function exists and is callable
        assert async_setup_entry.__name__ == "async_setup_entry"
        assert callable(async_setup_entry)
        # Check it has the right number of parameters via __code__
        assert async_setup_entry.__code__.co_argcount == 3  # ruff: ignore[magic-value-comparison]
        varnames = async_setup_entry.__code__.co_varnames[:3]
        assert "hass" in varnames
        assert "entry" in varnames
        assert "async_add_entities" in varnames


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
