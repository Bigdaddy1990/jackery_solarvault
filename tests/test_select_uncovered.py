"""Tests for uncovered paths in select.py to increase coverage."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault.select import (
    JackerySelect,
    JackerySelectDescription,
    _ct_phase_current,  # ruff: ignore[import-private-name]
    _island_auto_off_current,  # ruff: ignore[import-private-name]
    _portable_ac1_priority_current,  # ruff: ignore[import-private-name]
    _portable_ac2_priority_current,  # ruff: ignore[import-private-name]
    _portable_ac_output_mode_current,  # ruff: ignore[import-private-name]
    _portable_battery_mode_current,  # ruff: ignore[import-private-name]
    _portable_charge_mode_current,  # ruff: ignore[import-private-name]
    _portable_dc_priority_current,  # ruff: ignore[import-private-name]
    _portable_output_priority_current,  # ruff: ignore[import-private-name]
    _portable_power_mode_current,  # ruff: ignore[import-private-name]
    _portable_screen_current,  # ruff: ignore[import-private-name]
    _portable_ups_model_current,  # ruff: ignore[import-private-name]
    _price_mode_current,  # ruff: ignore[import-private-name]
    _price_mode_dynamic_available,  # ruff: ignore[import-private-name]
    _price_provider_current,  # ruff: ignore[import-private-name]
    _price_provider_options,  # ruff: ignore[import-private-name]
    _price_source_label,  # ruff: ignore[import-private-name]
    _price_source_matches_current,  # ruff: ignore[import-private-name]
    _price_source_regions,  # ruff: ignore[import-private-name]
    _price_sources_from_payload,  # ruff: ignore[import-private-name]
    _storm_minutes_current,  # ruff: ignore[import-private-name]
    _storm_minutes_current_value,  # ruff: ignore[import-private-name]
    _storm_minutes_fallback,  # ruff: ignore[import-private-name]
    _storm_minutes_label,  # ruff: ignore[import-private-name]
    _storm_minutes_options,  # ruff: ignore[import-private-name]
    _storm_minutes_value,  # ruff: ignore[import-private-name]
    _temp_unit_current,  # ruff: ignore[import-private-name]
    _work_mode_current,  # ruff: ignore[import-private-name]
    async_setup_entry,
)


class TestStormMinutesHelpers:
    """Test storm minutes helper functions."""

    def test_storm_minutes_value_from_properties(self) -> None:  # ruff: ignore[unused-self]
        """Test storm minutes from properties."""
        properties: dict[str, object] = {"wpc": 60}
        weather_plan: dict[str, object] = {}
        task_plan: dict[str, object] = {}
        # pyrefly: ignore [bad-argument-type]
        assert _storm_minutes_value(properties, weather_plan, task_plan) == 60  # ruff: ignore[magic-value-comparison]

    def test_storm_minutes_value_from_weather_plan(self) -> None:  # ruff: ignore[unused-self]
        """Test storm minutes from weather plan."""
        properties: dict[str, object] = {}
        weather_plan: dict[str, object] = {"minsInterval": 120}
        task_plan: dict[str, object] = {}
        # pyrefly: ignore [bad-argument-type]
        assert _storm_minutes_value(properties, weather_plan, task_plan) == 120  # ruff: ignore[magic-value-comparison]

    def test_storm_minutes_value_below_min_valid(self) -> None:  # ruff: ignore[unused-self]
        """Test storm minutes below minimum valid returns None."""
        properties: dict[str, object] = {"wpc": 1}
        weather_plan: dict[str, object] = {}
        task_plan: dict[str, object] = {}
        # pyrefly: ignore [bad-argument-type]
        assert _storm_minutes_value(properties, weather_plan, task_plan) is None

    def test_storm_minutes_fallback_with_wps(self) -> None:  # ruff: ignore[unused-self]
        """Test fallback with WPS enabled."""
        properties: dict[str, object] = {"wps": 1}
        weather_plan: dict[str, object] = {}
        task_plan: dict[str, object] = {}
        from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
            DEFAULT_STORM_WARNING_MINUTES,
        )

        assert (
            # pyrefly: ignore [bad-argument-type]
            _storm_minutes_fallback(properties, weather_plan, task_plan)
            == DEFAULT_STORM_WARNING_MINUTES
        )

    def test_storm_minutes_label(self) -> None:  # ruff: ignore[unused-self]
        """Test storm minutes label format."""
        assert _storm_minutes_label(10) == "min_10"
        assert _storm_minutes_label(30) == "min_30"


class TestPriceSourceHelpers:
    """Test price source helper functions."""

    def test_price_source_label(self) -> None:  # ruff: ignore[unused-self]
        """Test price source label generation."""
        source: dict[str, object] = {
            "platformCompanyId": "123",
            "companyName": "Test Provider",
            "country": "DE",
        }
        # pyrefly: ignore [bad-argument-type]
        label = _price_source_label(source)
        assert "Test Provider" in label
        assert "DE" in label
        assert "#123" in label

    def test_price_source_regions(self) -> None:  # ruff: ignore[unused-self]
        """Test price source regions extraction."""
        source: dict[str, object] = {"country": "DE,FR"}
        # pyrefly: ignore [bad-argument-type]
        regions = _price_source_regions(source)
        assert "DE" in regions or "FR" in regions

    def test_price_source_matches_current(self) -> None:  # ruff: ignore[unused-self]
        """Test price source matches current."""
        source: dict[str, object] = {"platformCompanyId": "123", "country": "DE"}
        # pyrefly: ignore [bad-argument-type]
        assert _price_source_matches_current(source, "123", "DE") is True
        # pyrefly: ignore [bad-argument-type]
        assert _price_source_matches_current(source, "456", "DE") is False

    def test_price_sources_from_payload(self) -> None:  # ruff: ignore[unused-self]
        """Test price sources from payload."""
        payload: dict[str, object] = {
            "price_sources": [
                {
                    "platformCompanyId": "123",
                    "companyName": "Provider1",
                    "country": "DE",
                },
                {
                    "platformCompanyId": "456",
                    "companyName": "Provider2",
                    "country": "FR",
                },
            ]
        }
        # pyrefly: ignore [bad-argument-type]
        sources = _price_sources_from_payload(payload)
        assert len(sources) == 2  # ruff: ignore[magic-value-comparison]

    def test_price_mode_dynamic_available(self) -> None:  # ruff: ignore[unused-self]
        """Test price mode dynamic available."""
        entity = MagicMock()
        entity._price = {"platformCompanyId": "123", "systemRegion": "DE"}  # ruff: ignore[private-member-access]
        entity._payload = {}  # ruff: ignore[private-member-access]
        assert _price_mode_dynamic_available(entity) is True


class TestWorkModeCurrent:
    """Test work mode current function."""

    def test_work_mode_current_from_properties(self) -> None:  # ruff: ignore[unused-self]
        """Test work mode from properties."""
        entity = MagicMock()
        entity._properties = {"workModel": 7}  # ruff: ignore[private-member-access]
        entity._task_plan = {}  # ruff: ignore[private-member-access]
        entity._price = {}  # ruff: ignore[private-member-access]
        entity._warn_unknown_once = MagicMock()  # ruff: ignore[private-member-access]
        result = _work_mode_current(entity)
        assert result is not None

    def test_work_mode_current_unknown_logs_warning(self) -> None:  # ruff: ignore[unused-self]
        """Test unknown work mode logs warning."""
        entity = MagicMock()
        entity._properties = {"workModel": 99}  # ruff: ignore[private-member-access]
        entity._task_plan = {}  # ruff: ignore[private-member-access]
        entity._price = {}  # ruff: ignore[private-member-access]
        entity._warn_unknown_once = MagicMock()  # ruff: ignore[private-member-access]
        _work_mode_current(entity)
        entity._warn_unknown_once.assert_called_once_with(99)  # ruff: ignore[private-member-access]


class TestTempUnitCurrent:
    """Test temp unit current function."""

    def test_temp_unit_current(self) -> None:  # ruff: ignore[unused-self]
        """Test temp unit current."""
        entity = MagicMock()
        entity._properties = {"tempUnit": 0}  # ruff: ignore[private-member-access]
        result = _temp_unit_current(entity)
        assert result == "celsius"


class TestIslandAutoOffCurrent:
    """Test island auto off current function."""

    def test_island_auto_off_current_from_properties(self) -> None:  # ruff: ignore[unused-self]
        """Test island auto off from properties."""
        entity = MagicMock()
        entity._properties = {"offGridTime": 2}  # ruff: ignore[private-member-access]
        entity._task_plan = {}  # ruff: ignore[private-member-access]
        result = _island_auto_off_current(entity)
        assert result == "h_2"

    def test_island_auto_off_current_from_task_plan(self) -> None:  # ruff: ignore[unused-self]
        """Test island auto off from task plan."""
        entity = MagicMock()
        entity._properties = {}  # ruff: ignore[private-member-access]
        entity._task_plan = {"offGridDownTime": 8}  # ruff: ignore[private-member-access]
        result = _island_auto_off_current(entity)
        assert result == "h_8"


class TestStormMinutesCurrent:
    """Test storm minutes current functions."""

    def test_storm_minutes_current_value(self) -> None:  # ruff: ignore[unused-self]
        """Test storm minutes current value."""
        entity = MagicMock()
        entity._properties = {"wpc": 120}  # ruff: ignore[private-member-access]
        entity._weather_plan = {}  # ruff: ignore[private-member-access]
        entity._task_plan = {}  # ruff: ignore[private-member-access]
        result = _storm_minutes_current_value(entity)
        assert result == 120  # ruff: ignore[magic-value-comparison]

    def test_storm_minutes_options(self) -> None:  # ruff: ignore[unused-self]
        """Test storm minutes options."""
        entity = MagicMock()
        entity._properties = {"wpc": 120}  # ruff: ignore[private-member-access]
        entity._weather_plan = {}  # ruff: ignore[private-member-access]
        entity._task_plan = {}  # ruff: ignore[private-member-access]
        options = _storm_minutes_options(entity)
        # Default options include 60 (1h) to 1440 (24h) in 60-min increments
        assert "min_60" in options
        assert "min_120" in options
        assert "min_1440" in options

    def test_storm_minutes_current(self) -> None:  # ruff: ignore[unused-self]
        """Test storm minutes current."""
        entity = MagicMock()
        entity._properties = {"wpc": 120}  # ruff: ignore[private-member-access]
        entity._weather_plan = {}  # ruff: ignore[private-member-access]
        entity._task_plan = {}  # ruff: ignore[private-member-access]
        result = _storm_minutes_current(entity)
        assert result == "min_120"


class TestPriceModeCurrent:
    """Test price mode current function."""

    def test_price_mode_current_dynamic(self) -> None:  # ruff: ignore[unused-self]
        """Test price mode current dynamic."""
        entity = MagicMock()
        entity._price = {"dynamicOrSingle": 1}  # ruff: ignore[private-member-access]
        entity._task_plan = {}  # ruff: ignore[private-member-access]
        entity._properties = {}  # ruff: ignore[private-member-access]
        entity._warn_unknown_once = MagicMock()  # ruff: ignore[private-member-access]
        result = _price_mode_current(entity)
        assert result == "dynamic"


class TestPriceProviderHelpers:
    """Test price provider helper functions."""

    def test_price_provider_options(self) -> None:  # ruff: ignore[unused-self]
        """Test price provider options."""
        entity = MagicMock()
        entity._payload = {  # ruff: ignore[private-member-access]
            "price_sources": [
                {
                    "platformCompanyId": "123",
                    "companyName": "Provider1",
                    "country": "DE",
                },
            ]
        }
        entity.current_option = None
        options = _price_provider_options(entity)
        assert len(options) == 1
        assert "Provider1" in options[0]
        assert "DE" in options[0]
        assert "#123" in options[0]

    def test_price_provider_current(self) -> None:  # ruff: ignore[unused-self]
        """Test price provider current."""
        entity = MagicMock()
        entity._price = {  # ruff: ignore[private-member-access]
            "platformCompanyId": "123",
            "systemRegion": "DE",
            "companyName": "Test",
        }
        entity._payload = {  # ruff: ignore[private-member-access]
            "price_sources": [
                {
                    "platformCompanyId": "123",
                    "companyName": "Provider1",
                    "country": "DE",
                },
            ]
        }
        result = _price_provider_current(entity)
        assert isinstance(result, str)
        assert "Provider1" in result


class TestCtPhaseCurrent:
    """Test CT phase current function."""

    def test_ct_phase_current(self) -> None:  # ruff: ignore[unused-self]
        """Test CT phase current."""
        from custom_components.jackery_solarvault.const import PAYLOAD_CT_METER  # ruff: ignore[import-outside-top-level]

        entity = MagicMock()
        entity._payload = {PAYLOAD_CT_METER: {"schePhase": 1}}  # ruff: ignore[private-member-access]
        result = _ct_phase_current(entity)
        assert result == "phase_1"


class TestPortableSelectCurrent:
    """Test portable select current functions."""

    def test_portable_ups_model_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable UPS model current."""
        entity = MagicMock()
        entity._properties = {"ups": 1}  # ruff: ignore[private-member-access]
        result = _portable_ups_model_current(entity)
        assert result == "lifepo4"

    def test_portable_ups_model_current_standard(self) -> None:  # ruff: ignore[unused-self]
        """Test portable UPS model current standard."""
        entity = MagicMock()
        entity._properties = {"ups": 0}  # ruff: ignore[private-member-access]
        result = _portable_ups_model_current(entity)
        assert result == "standard"

    def test_portable_battery_mode_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable battery mode current."""
        entity = MagicMock()
        entity._properties = {"lps": 0}  # ruff: ignore[private-member-access]
        result = _portable_battery_mode_current(entity)
        assert result == "normal"

    def test_portable_charge_mode_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable charge mode current."""
        entity = MagicMock()
        entity._properties = {"cs": 0}  # ruff: ignore[private-member-access]
        result = _portable_charge_mode_current(entity)
        assert result == "fast"

    def test_portable_power_mode_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable power mode current."""
        entity = MagicMock()
        entity._properties = {"pm": 1}  # ruff: ignore[private-member-access]
        result = _portable_power_mode_current(entity)
        assert result == "eco"

    def test_portable_screen_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable screen current."""
        entity = MagicMock()
        entity._properties = {"sltb": 2}  # ruff: ignore[private-member-access]
        result = _portable_screen_current(entity)
        assert result == "2min"

    def test_portable_ac_output_mode_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable AC output mode current."""
        entity = MagicMock()
        entity._properties = {"acmode": 1}  # ruff: ignore[private-member-access]
        result = _portable_ac_output_mode_current(entity)
        assert result == "quiet"

    def test_portable_output_priority_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable output priority current."""
        entity = MagicMock()
        entity._properties = {"outPrio": 1}  # ruff: ignore[private-member-access]
        result = _portable_output_priority_current(entity)
        assert result == "grid-first"

    def test_portable_ac1_priority_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable AC1 priority current."""
        entity = MagicMock()
        entity._properties = {"oac1Prio": 1}  # ruff: ignore[private-member-access]
        result = _portable_ac1_priority_current(entity)
        assert result == "grid-first"

    def test_portable_ac2_priority_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable AC2 priority current."""
        entity = MagicMock()
        entity._properties = {"oac2Prio": 1}  # ruff: ignore[private-member-access]
        result = _portable_ac2_priority_current(entity)
        assert result == "grid-first"

    def test_portable_dc_priority_current(self) -> None:  # ruff: ignore[unused-self]
        """Test portable DC priority current."""
        entity = MagicMock()
        entity._properties = {"odcPrio": 1}  # ruff: ignore[private-member-access]
        result = _portable_dc_priority_current(entity)
        assert result == "grid-first"


class TestJackerySelect:
    """Test JackerySelect class."""

    def _create_coordinator(self, data=None) -> MagicMock:  # ruff: ignore[unused-self]  # ruff: ignore[unannotated-parameter]
        """Create a mock coordinator."""
        coordinator = MagicMock()
        coordinator.data = data or {}
        coordinator.config_entry = MagicMock()
        coordinator.config_entry.entry_id = "test_entry"
        coordinator.config_entry.runtime_data = MagicMock()
        coordinator.device_supports_advanced = MagicMock(return_value=True)
        coordinator.async_set_work_model = AsyncMock()
        coordinator.async_set_temp_unit = AsyncMock()
        coordinator.async_set_off_grid_time = AsyncMock()
        coordinator.async_set_storm_minutes = AsyncMock()
        coordinator.async_set_price_mode_dynamic = AsyncMock()
        coordinator.async_set_price_mode_single = AsyncMock()
        coordinator.async_set_price_source = AsyncMock()
        coordinator.async_set_ct_phase = AsyncMock()
        coordinator.async_portable_set_select = AsyncMock()
        coordinator.async_set_storm_warning = AsyncMock()
        return coordinator

    def _create_select(  # ruff: ignore[unused-self]
        self, coordinator: MagicMock, key: str = "work_mode_select"
    ) -> JackerySelect:
        """Create a select instance for testing."""
        # Use an actual description from the module
        from custom_components.jackery_solarvault.select import SELECT_DESCRIPTIONS  # ruff: ignore[import-outside-top-level]

        desc = next((d for d in SELECT_DESCRIPTIONS if d.key == key), None)
        if desc is None:
            # Fallback to a simple description
            # pyrefly: ignore [missing-argument]
            desc = JackerySelectDescription(
                # pyrefly: ignore [unexpected-keyword]
                key=key,
                # pyrefly: ignore [unexpected-keyword]
                translation_key=key,
                options=["option1", "option2"],
                value_fn=lambda e: "option1",
                # pyrefly: ignore [bad-argument-type]
                select_fn=AsyncMock(),
            )
        return JackerySelect(
            coordinator=coordinator, device_id="test_device", description=desc
        )

    def test_creation(self) -> None:
        """Test select creation."""
        coordinator = self._create_coordinator()
        sensor = self._create_select(coordinator)
        assert sensor is not None

    def test_options_property(self) -> None:
        """Test options property."""
        coordinator = self._create_coordinator()
        sensor = self._create_select(coordinator, "temp_unit_select")
        assert "celsius" in sensor.options

    def test_current_option(self) -> None:
        """Test current_option property."""
        coordinator = self._create_coordinator({
            "test_device": {"properties": {"workModel": 7}}
        })
        sensor = self._create_select(coordinator, "work_mode_select")
        result = sensor.current_option
        assert result is not None

    @pytest.mark.asyncio()
    async def test_async_select_option_valid(self) -> None:
        """Test async_select_option with valid option."""
        coordinator = self._create_coordinator()
        sensor = self._create_select(coordinator, "temp_unit_select")

        await sensor.async_select_option("celsius")
        coordinator.async_set_temp_unit.assert_called_once()

    @pytest.mark.asyncio()
    async def test_async_select_option_invalid(self) -> None:
        """Test async_select_option with invalid option."""
        from homeassistant.exceptions import ServiceValidationError  # ruff: ignore[import-outside-top-level]

        coordinator = self._create_coordinator()
        sensor = self._create_select(coordinator, "temp_unit_select")

        with pytest.raises(ServiceValidationError) as exc_info:
            await sensor.async_select_option("invalid_option")
        assert exc_info.value.translation_key == "invalid_select_option"


class TestAsyncSetupEntry:
    """Test async_setup_entry function."""

    @pytest.mark.asyncio()
    async def test_async_setup_entry(self) -> None:  # ruff: ignore[unused-self]
        """Test async_setup_entry creates select entities."""
        hass = MagicMock()
        config_entry = MagicMock()
        config_entry.entry_id = "test_entry"
        config_entry.async_on_unload = MagicMock()

        async_add_entities = MagicMock()

        # Mock coordinator (entry.runtime_data IS the coordinator)
        coordinator = MagicMock()
        coordinator.data = {
            "test_device": {
                "properties": {"workModel": 7, "tempUnit": 0},
            }
        }
        coordinator.device_supports_advanced = MagicMock(return_value=True)
        coordinator.async_set_work_model = AsyncMock()
        coordinator.async_set_temp_unit = AsyncMock()
        coordinator.async_set_off_grid_time = AsyncMock()
        coordinator.async_set_storm_minutes = AsyncMock()
        coordinator.async_set_price_mode_dynamic = AsyncMock()
        coordinator.async_set_price_mode_single = AsyncMock()
        coordinator.async_set_price_source = AsyncMock()
        coordinator.async_set_ct_phase = AsyncMock()
        coordinator.async_portable_set_select = AsyncMock()
        coordinator.async_set_storm_warning = AsyncMock()
        coordinator.async_add_listener = MagicMock(return_value=lambda: None)
        config_entry.runtime_data = coordinator

        await async_setup_entry(hass, config_entry, async_add_entities)

        # Verify async_add_entities was called
        assert async_add_entities.called
        args = async_add_entities.call_args
        sensors = args[0][0]
        assert len(sensors) > 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
