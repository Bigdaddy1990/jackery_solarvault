"""Unit tests for coordinator price writer behavior."""

from typing import Any, cast

import pytest

from custom_components.jackery_solarvault.const import (
    FIELD_COMPANY_NAME,
    FIELD_COUNTRY,
    FIELD_CURRENCY,
    FIELD_NAME,
    FIELD_PLATFORM_COMPANY_ID,
    FIELD_SINGLE_PRICE,
    FIELD_SYSTEM_ID,
    FIELD_SYSTEM_REGION,
    PAYLOAD_PRICE,
    PAYLOAD_SYSTEM,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
)
from homeassistant.exceptions import HomeAssistantError


class _RejectingPriceApi:
    async def async_set_single_mode(  # ruff: ignore[unused-self]
        self,
        *,
        system_id: str,
        single_price: float,
        currency: str,
    ) -> bool:
        return False

    async def async_set_dynamic_mode(  # ruff: ignore[unused-self]
        self,
        *,
        system_id: str,
        platform_company_id: int,
        system_region: str,
    ) -> bool:
        return False


class _AcceptingPriceApi:
    def __init__(self) -> None:
        self.dynamic_calls: list[tuple[str, int, str]] = []

    async def async_set_dynamic_mode(
        self,
        *,
        system_id: str,
        platform_company_id: int,
        system_region: str,
    ) -> bool:
        self.dynamic_calls.append((system_id, platform_company_id, system_region))
        return True


def _coordinator() -> JackerySolarVaultCoordinator:
    """Create a JackerySolarVaultCoordinator configured for unit tests of price-write behavior.

    The returned coordinator uses a rejecting price API, contains a single device "dev1" with EUR currency,
    single price 0.25, platform company id 7, and system region "DE". The device index maps "dev1" to system id "sys1".
    Internal slow cache and price overrides are empty. The coordinator's partial-update writer is replaced with a
    function that raises AssertionError to ensure tests fail if a rejected write attempts to patch local price data.

    Returns:
        JackerySolarVaultCoordinator: A coordinator instance preconfigured for price write tests.
    """  # ruff: ignore[line-too-long]
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    obj = cast("Any", coordinator)
    obj.api = _RejectingPriceApi()
    coordinator.data = {
        "dev1": {
            # Price setters are Home/System-only; the system-id context marks
            # dev1 as such so _require_home_config_context lets the write through
            # to the (rejecting) API rather than aborting on device type.
            PAYLOAD_SYSTEM: {FIELD_SYSTEM_ID: "sys1"},
            PAYLOAD_PRICE: {
                FIELD_CURRENCY: "EUR",
                FIELD_SINGLE_PRICE: 0.25,
                FIELD_PLATFORM_COMPANY_ID: 7,
                FIELD_SYSTEM_REGION: "DE",
            },
        }
    }
    coordinator._device_index = {"dev1": {FIELD_SYSTEM_ID: "sys1"}}  # ruff: ignore[private-member-access]
    coordinator._slow_cache = {}  # ruff: ignore[private-member-access]
    coordinator._endpoint_backoff = {}  # ruff: ignore[private-member-access]
    coordinator._price_overrides = {}  # ruff: ignore[private-member-access]

    def _fail_push(_data: object) -> None:
        """Assert handler used to ensure no local data patch occurs when a write is rejected.

        Parameters:
            _data (object): Ignored placeholder for the attempted patch payload.

        Raises:
            AssertionError: Always raised to signal that a rejected writer attempted to modify local price data.
        """  # ruff: ignore[line-too-long]
        raise AssertionError("rejected writer must not patch local price data")  # ruff: ignore[raise-exception-with-message]

    obj._push_partial_update = _fail_push  # ruff: ignore[private-member-access]
    return coordinator  # pyrefly: ignore [no-any-return-implicit]


async def test_single_price_rejects_false_api_response() -> None:
    """Rejected single-price writes must not update local price state."""
    with pytest.raises(HomeAssistantError, match="single tariff"):
        await _coordinator().async_set_single_price("dev1", 0.30)


async def test_single_price_rejects_invalid_value_before_api_call() -> None:
    """Invalid single-price writes must stop before API/local state mutation."""
    with pytest.raises(HomeAssistantError, match="invalid singlePrice"):
        await _coordinator().async_set_single_price("dev1", float("nan"))


async def test_single_price_mode_rejects_invalid_cached_price() -> None:
    """Switching to single mode must not cast corrupt cached prices directly."""
    coordinator = _coordinator()
    coordinator.data["dev1"][PAYLOAD_PRICE][FIELD_SINGLE_PRICE] = "nan"

    with pytest.raises(HomeAssistantError, match="invalid singlePrice"):
        await coordinator.async_set_price_mode_single("dev1")


async def test_dynamic_price_rejects_false_api_response() -> None:
    """Rejected dynamic-price writes must not update local price state."""
    with pytest.raises(HomeAssistantError, match="dynamic tariff"):
        await _coordinator().async_set_price_mode_dynamic("dev1")


def test_valid_price_sources_filters_blank_company_and_region() -> None:
    """Coordinator price-source validation rejects whitespace-only fields."""
    assert JackerySolarVaultCoordinator._valid_price_sources([  # ruff: ignore[private-member-access]
        {FIELD_PLATFORM_COMPANY_ID: "", FIELD_COUNTRY: "DE"},
        {FIELD_PLATFORM_COMPANY_ID: "  ", FIELD_COUNTRY: "DE"},
        {FIELD_PLATFORM_COMPANY_ID: "abc", FIELD_COUNTRY: "DE"},
        {FIELD_PLATFORM_COMPANY_ID: "8.9", FIELD_COUNTRY: "DE"},
        {FIELD_PLATFORM_COMPANY_ID: 7, FIELD_COUNTRY: ""},
        {FIELD_PLATFORM_COMPANY_ID: 7, FIELD_COUNTRY: "  "},
        {FIELD_PLATFORM_COMPANY_ID: 9, FIELD_COUNTRY: "  ", FIELD_SYSTEM_REGION: "AT"},
        {FIELD_PLATFORM_COMPANY_ID: 8, FIELD_COUNTRY: "DE"},
    ]) == [
        {FIELD_PLATFORM_COMPANY_ID: 9, FIELD_COUNTRY: "  ", FIELD_SYSTEM_REGION: "AT"},
        {FIELD_PLATFORM_COMPANY_ID: 8, FIELD_COUNTRY: "DE"},
    ]


def test_find_matching_price_source_normalizes_current_price_fields() -> None:
    """Coordinator provider lookup should ignore harmless whitespace/casing."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    coordinator.data = {}

    source = {
        FIELD_PLATFORM_COMPANY_ID: 8,
        FIELD_COUNTRY: "DE, AT",
    }

    assert (
        coordinator._find_matching_price_source(  # ruff: ignore[private-member-access]
            "dev1",
            [source],
            {FIELD_PLATFORM_COMPANY_ID: " 8 ", FIELD_SYSTEM_REGION: " de "},
        )
        == source
    )


async def test_dynamic_price_mode_normalizes_current_provider_fields() -> None:
    """Dynamic tariff writes should send normalized provider fields."""
    api = _AcceptingPriceApi()
    coordinator = _coordinator()
    cast("Any", coordinator).api = api
    coordinator.data["dev1"][PAYLOAD_PRICE] = {
        FIELD_PLATFORM_COMPANY_ID: " 8.0 ",
        FIELD_SYSTEM_REGION: " DE ",
    }
    cast("Any", coordinator)._push_partial_update = lambda data: setattr(  # ruff: ignore[private-member-access]
        coordinator,
        "data",
        data,
    )

    await coordinator.async_set_price_mode_dynamic("dev1")

    assert api.dynamic_calls == [("sys1", 8, "DE")]
    price = coordinator.data["dev1"][PAYLOAD_PRICE]
    assert price[FIELD_PLATFORM_COMPANY_ID] == 8  # ruff: ignore[magic-value-comparison]
    assert price[FIELD_SYSTEM_REGION] == "DE"


async def test_price_source_write_normalizes_blank_company_name() -> None:
    """Selected provider metadata should use the first nonblank name."""
    api = _AcceptingPriceApi()
    coordinator = _coordinator()
    cast("Any", coordinator).api = api
    cast("Any", coordinator)._push_partial_update = lambda data: setattr(  # ruff: ignore[private-member-access]
        coordinator,
        "data",
        data,
    )

    await coordinator.async_set_price_source(
        "dev1",
        {
            FIELD_COMPANY_NAME: " ",
            FIELD_NAME: "Grid Co",
            FIELD_PLATFORM_COMPANY_ID: "8.0",
            FIELD_COUNTRY: "DE",
        },
    )

    price = coordinator.data["dev1"][PAYLOAD_PRICE]
    assert price[FIELD_COMPANY_NAME] == "Grid Co"
