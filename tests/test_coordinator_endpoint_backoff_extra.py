"""Behavioral tests for endpoint-backoff policy and local-MQTT liveness.

These extend :mod:`tests.test_coordinator_local_first_mqtt`. The governing
invariant is that the HTTP/Layer-3 path stays primary: energy/stat endpoints
that feed the recorder stay eligible except during busy or unsupported
windows. Static diagnostic endpoints keep the long escalating ladder.
Local MQTT liveness requires fresh telemetry from the relevant device.
"""

import inspect
import time
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault.client.api import JackeryApiError
from custom_components.jackery_solarvault.const import (
    ALARM_HTTP_INTERVAL_SEC,
    MQTT_LIVE_THRESHOLD_SEC,
    PAYLOAD_DYNAMIC_PRICE,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
)
from tests._update_cycle_fixture import SYSTEM_ID  # ruff: ignore[banned-api]

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_NOW = 5_000.0
_ENERGY_KEY = "dev:device-1:pv_stat:day"
_DIAG_KEY = "diagnostic:static_model_metadata"
_BACKOFF_ERROR = JackeryApiError("cloud says code=10422")
_OTHER_CODE_ERROR = JackeryApiError("cloud says code=200 ok-ish")


def _bare_coordinator() -> JackerySolarVaultCoordinator:
    """Create a coordinator shell for backoff/liveness policy helpers."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    coordinator._endpoint_backoff = {}  # ruff: ignore[private-member-access]
    coordinator._local_mqtt_last_device_telemetry_monotonic = {}  # ruff: ignore[private-member-access]
    coordinator._local_mqtt_last_message_monotonic = float("-inf")  # ruff: ignore[private-member-access]
    return coordinator  # pyrefly: ignore [no-any-return-implicit]


def _due_coordinator() -> JackerySolarVaultCoordinator:
    """Create a coordinator shell for slow-cache due-policy helpers."""
    coordinator = _bare_coordinator()
    coordinator._alarm_http_interval_sec = ALARM_HTTP_INTERVAL_SEC  # ruff: ignore[private-member-access]
    coordinator._historical_metrics_interval_sec = 1800  # ruff: ignore[private-member-access]
    coordinator._slow_metrics_interval_sec = 120  # ruff: ignore[private-member-access]
    coordinator._price_config_interval_sec = 600  # ruff: ignore[private-member-access]
    coordinator._slow_cache = {}  # ruff: ignore[private-member-access]
    return coordinator


def _freeze(monkeypatch: pytest.MonkeyPatch, value: float) -> None:
    monkeypatch.setattr(
        "custom_components.jackery_solarvault.coordinator.time.monotonic",
        lambda: value,
    )


# --- endpoint backoff active suppression -----------------------------------


def test_energy_key_is_never_suppressed_even_while_windowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An energy key with a live window must still report not-active."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_failure(_ENERGY_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]

    assert coordinator._endpoint_backoff_active(_ENERGY_KEY, _NOW) is False  # ruff: ignore[private-member-access]


def test_unsupported_energy_endpoint_is_suppressed_while_windowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cloud 10600 verdict prevents repeated unsupported PV trend calls."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_failure(  # ruff: ignore[private-member-access]
        _ENERGY_KEY,
        JackeryApiError("cloud says code=10600"),
    )

    assert coordinator._endpoint_backoff_active(_ENERGY_KEY, _NOW) is True  # ruff: ignore[private-member-access]


def test_unsupported_energy_endpoint_uses_terminal_retry_window() -> None:
    """A 10600 verdict does not use the normal short energy retry ladder."""
    assert JackerySolarVaultCoordinator._endpoint_backoff_delays_for_key(  # ruff: ignore[private-member-access]
        _ENERGY_KEY,
        10600,
    ) == (21600,)


def test_diagnostic_key_suppressed_only_inside_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A diagnostic key is active while windowed and clears once elapsed."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_failure(_DIAG_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]

    assert coordinator._endpoint_backoff_active(_DIAG_KEY, _NOW) is True  # ruff: ignore[private-member-access]
    assert coordinator._endpoint_backoff_active(_DIAG_KEY, _NOW + 10_000.0) is False  # ruff: ignore[private-member-access]


def test_active_returns_false_for_unknown_key() -> None:
    """A key with no recorded window is not active."""
    coordinator = _bare_coordinator()

    assert coordinator._endpoint_backoff_active("never-seen", _NOW) is False  # ruff: ignore[private-member-access]


def test_active_count_excludes_energy_and_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only in-window diagnostic keys are counted as active."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_failure(_DIAG_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]
    coordinator._endpoint_backoff_note_failure(_ENERGY_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]

    assert coordinator._endpoint_backoff_active_count(_NOW) == 1  # ruff: ignore[private-member-access]
    assert coordinator._endpoint_backoff_active_count(_NOW + 10_000.0) == 0  # ruff: ignore[private-member-access]


def test_slow_cache_slot_due_respects_its_own_ttl() -> None:
    """Slow and price slots become due only at their individual deadline."""
    coordinator = _due_coordinator()
    cache = {
        "slow": (_NOW - 119, {}),
        "price": (_NOW - 599, {}),
    }

    assert not coordinator._slow_cache_slot_refresh_due(  # ruff: ignore[private-member-access]
        cache,
        "slow",
        120,
        now=_NOW,
    )
    assert coordinator._slow_cache_slot_refresh_due(  # ruff: ignore[private-member-access]
        cache,
        "slow",
        120,
        now=_NOW + 1,
    )
    assert not coordinator._slow_cache_slot_refresh_due(  # ruff: ignore[private-member-access]
        cache,
        "price",
        600,
        now=_NOW,
    )
    assert coordinator._slow_cache_slot_refresh_due(  # ruff: ignore[private-member-access]
        cache,
        "price",
        600,
        now=_NOW + 1,
    )


def test_system_due_ignores_cold_dynamic_price_during_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unsupported cold price slot cannot launch a no-op system worker."""
    _freeze(monkeypatch, _NOW)
    coordinator = _due_coordinator()
    specs = coordinator._system_slow_cache_refresh_specs(SYSTEM_ID)  # ruff: ignore[private-member-access]
    cache = {key: (_NOW, {}) for key, _ttl, _backoff in specs}
    dynamic_spec = next(spec for spec in specs if spec[0] == PAYLOAD_DYNAMIC_PRICE)
    cache[dynamic_spec[0]] = (0.0, {})
    coordinator._slow_cache[SYSTEM_ID] = cache  # ruff: ignore[private-member-access]
    assert dynamic_spec[2] is not None
    coordinator._endpoint_backoff_note_failure(  # ruff: ignore[private-member-access]
        dynamic_spec[2],
        JackeryApiError("cloud says code=10600"),
    )

    assert not coordinator._system_slow_cache_refresh_due(  # ruff: ignore[private-member-access]
        SYSTEM_ID,
        now=_NOW,
    )


def test_device_due_ignores_backed_off_symmetry_and_foreign_cache_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unsupported symmetry and separately-owned cache rows launch no worker."""
    _freeze(monkeypatch, _NOW)
    coordinator = _due_coordinator()
    device_id = "device-1"
    specs = coordinator._device_slow_cache_refresh_specs(  # ruff: ignore[private-member-access]
        device_id,
        device_sn="serial-1",
        system_id=SYSTEM_ID,
    )
    cache = {key: (_NOW, {}) for key, _ttl, _backoff in specs}
    symmetry_specs = [
        spec for spec in specs if spec[2] is not None and ":symmetry_stat:" in spec[2]
    ]
    assert len(symmetry_specs) == 4  # ruff: ignore[magic-value-comparison]
    for cache_key, _ttl, backoff_key in symmetry_specs:
        cache[cache_key] = (0.0, {})
        assert backoff_key is not None
        coordinator._endpoint_backoff_note_failure(  # ruff: ignore[private-member-access]
            backoff_key,
            JackeryApiError("cloud says code=10600"),
        )
    cache["home_trends_month_2026_04"] = (0.0, {})
    cache["pack_ota:pack-1"] = (0.0, {})
    coordinator._slow_cache[f"dev:{device_id}"] = cache  # ruff: ignore[private-member-access]

    assert not coordinator._device_slow_cache_refresh_due(  # ruff: ignore[private-member-access]
        device_id,
        device_sn="serial-1",
        system_id=SYSTEM_ID,
        now=_NOW,
    )


# --- endpoint backoff note failure / success -------------------------------


def test_non_backoff_code_is_not_recorded() -> None:
    """A cloud error whose code is not a backoff code records no window."""
    coordinator = _bare_coordinator()

    assert (
        coordinator._endpoint_backoff_note_failure(_DIAG_KEY, _OTHER_CODE_ERROR)  # ruff: ignore[private-member-access]
        is False
    )
    assert _DIAG_KEY not in coordinator._endpoint_backoff  # ruff: ignore[private-member-access]


def test_new_failure_signature_resets_ladder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A different failure code restarts the diagnostic ladder at level zero."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_failure(_DIAG_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]
    coordinator._endpoint_backoff_note_failure(_DIAG_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]

    coordinator._endpoint_backoff_note_failure(  # ruff: ignore[private-member-access]
        _DIAG_KEY,
        JackeryApiError("cloud says code=10432"),
    )

    assert coordinator._endpoint_backoff[_DIAG_KEY]["level"] == 0  # ruff: ignore[private-member-access]


def test_note_success_clears_recorded_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A successful fetch drops the recorded backoff window."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_failure(_DIAG_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]

    coordinator._endpoint_backoff_note_success(_DIAG_KEY)  # ruff: ignore[private-member-access]

    assert _DIAG_KEY not in coordinator._endpoint_backoff  # ruff: ignore[private-member-access]


def test_diagnostics_reports_only_live_diagnostic_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The diagnostics payload omits energy keys and expired windows."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_failure(_DIAG_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]
    coordinator._endpoint_backoff_note_failure(_ENERGY_KEY, _BACKOFF_ERROR)  # ruff: ignore[private-member-access]

    payload = coordinator.endpoint_backoff_diagnostics()

    assert payload["active_count"] == 1
    assert _DIAG_KEY in payload["active"]
    assert _ENERGY_KEY not in payload["active"]
    assert payload["active"][_DIAG_KEY]["code"] == 10422  # ruff: ignore[magic-value-comparison]


# --- local MQTT liveness ---------------------------------------------------


def test_local_mqtt_active_on_fresh_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only recent telemetry marks its source device and the aggregate active."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    timestamp = _NOW - (MQTT_LIVE_THRESHOLD_SEC - 1)
    coordinator._local_mqtt_last_message_monotonic = timestamp  # ruff: ignore[private-member-access]
    is_active = coordinator._local_mqtt_is_active  # ruff: ignore[private-member-access]
    assert is_active() is False
    coordinator._local_mqtt_last_device_telemetry_monotonic["device-a"] = timestamp  # ruff: ignore[private-member-access]
    assert is_active() is True
    assert is_active(device_id="device-a") is True
    assert is_active(device_id="device-b") is False
    assert is_active(timestamp + MQTT_LIVE_THRESHOLD_SEC) is True
    assert is_active(timestamp + MQTT_LIVE_THRESHOLD_SEC + 1) is False


def test_local_mqtt_inactive_on_stale_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A message older than the live threshold is not active."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    timestamp = _NOW - (MQTT_LIVE_THRESHOLD_SEC + 5)
    coordinator._local_mqtt_last_message_monotonic = timestamp  # ruff: ignore[private-member-access]
    coordinator._local_mqtt_last_device_telemetry_monotonic["device-a"] = timestamp  # ruff: ignore[private-member-access]

    assert coordinator._local_mqtt_is_active() is False  # ruff: ignore[private-member-access]


def test_local_mqtt_inactive_without_any_message() -> None:
    """The default (-inf) freshness reads as inactive."""
    coordinator = _bare_coordinator()

    assert coordinator._local_mqtt_is_active(time.monotonic()) is False  # ruff: ignore[private-member-access]


# --- unsupported endpoints (code=10600) back off instead of spamming ---------

_UNSUPPORTED_ERROR = JackeryApiError("cloud says code=10600 unsupported")
_SYMMETRY_KEY = "device_symmetry_stat:day"
_DYNAMIC_PRICE_KEY = "dynamic_price:system-1"


def test_symmetry_key_is_not_treated_as_energy() -> None:
    """The ATS/symmetry section must be suppressible, not a recorder feed.

    It returns code=10600 (unsupported) every cycle for the shipped hardware,
    so it must be eligible for real backoff rather than re-fetched forever.
    """
    assert (
        JackerySolarVaultCoordinator._endpoint_backoff_is_energy_key(_SYMMETRY_KEY)  # ruff: ignore[private-member-access]
        is False
    )


def test_symmetry_backs_off_on_unsupported_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A code=10600 symmetry failure enters a suppressing backoff window."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()

    recorded = coordinator._endpoint_backoff_note_failure(  # ruff: ignore[private-member-access]
        _SYMMETRY_KEY,
        _UNSUPPORTED_ERROR,
    )

    assert recorded is True
    assert coordinator._endpoint_backoff_active(_SYMMETRY_KEY, _NOW) is True  # ruff: ignore[private-member-access]


def test_dynamic_price_backs_off_on_unsupported_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A code=10600 dynamic-price failure enters a suppressing backoff window."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()

    recorded = coordinator._endpoint_backoff_note_failure(  # ruff: ignore[private-member-access]
        _DYNAMIC_PRICE_KEY,
        _UNSUPPORTED_ERROR,
    )

    assert recorded is True
    assert coordinator._endpoint_backoff_active(_DYNAMIC_PRICE_KEY, _NOW) is True  # ruff: ignore[private-member-access]


# --- dynamic_price backoff must also gate the background slow-metric refresh ---
#
# dynamic_price is fetched from two places: the foreground per-cycle fetch
# (``_fetch_system``) and the background slow-metric refresh
# (``_launch_background_slow_refresh``) that re-fetches stale per-system
# caches off the critical path once their TTL is stale. Only the foreground
# call passed ``backoff_key``; the background call was missing it, so a
# device with no dynamic-price contract (permanent code=10600) never entered
# backoff on that path and re-logged the "fetch failed" warning on every
# background refresh cycle forever, since a permanently-failing endpoint
# never advances its cache timestamp and so is always "stale" again next
# cycle.


@pytest.mark.asyncio()
async def test_dynamic_price_backoff_suppresses_background_refresh_retry(
    hass: HomeAssistant,
) -> None:
    """A cold post-boot dynamic-price failure backs off in the background."""
    coordinator = _due_coordinator()
    coordinator.hass = hass
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator._slow_metrics_bg_task = None  # ruff: ignore[private-member-access]
    coordinator._last_stat_import_monotonic = 0.0  # ruff: ignore[private-member-access]
    coordinator._trend_query_kwargs = MagicMock(return_value={})  # ruff: ignore[private-member-access]
    coordinator._app_period_section = MagicMock(  # ruff: ignore[private-member-access]
        side_effect=lambda section, period: f"{section}:{period}"
    )
    coordinator.api = MagicMock()
    dynamic_price = AsyncMock(
        side_effect=JackeryApiError(
            "GET /v1/device/dynamic/v2/dynamicPrice code=10600 msg=unsupported",
        ),
    )
    coordinator.api.async_get_dynamic_price = dynamic_price

    async def get_with_ttl(  # ruff: ignore[missing-return-annotation-for-private-function]
        system_id: str,
        cache_key: str,
        _ttl: int,
        fetcher,  # ruff: ignore[unannotated-parameter]
        default,  # ruff: ignore[unannotated-parameter]
        *,
        backoff_key: str | None = None,
    ):
        """Model the guarded fetch seam used by the background launcher."""
        if cache_key != PAYLOAD_DYNAMIC_PRICE:
            return default
        if backoff_key and coordinator._endpoint_backoff_active(  # ruff: ignore[private-member-access]
            backoff_key,
            time.monotonic(),
        ):
            return default
        try:
            return await fetcher(system_id)
        except JackeryApiError as err:
            assert backoff_key is not None
            coordinator._endpoint_backoff_note_failure(backoff_key, err)  # ruff: ignore[private-member-access]
            return default

    coordinator._launch_background_slow_refresh({SYSTEM_ID}, get_with_ttl)  # ruff: ignore[private-member-access]
    first_task = coordinator._slow_metrics_bg_task  # ruff: ignore[private-member-access]
    assert first_task is not None
    await first_task

    # The cold slow-metric cache is served stale_ok on the foreground path
    # (no fetch attempted there), so the failure above only came from the
    # background refresh — proving its call now carries the backoff key too.
    assert f"dynamic_price:{SYSTEM_ID}" in coordinator._endpoint_backoff  # ruff: ignore[private-member-access]
    calls_after_first_cycle = dynamic_price.call_count
    dynamic_price.assert_awaited_once_with(SYSTEM_ID)
    assert calls_after_first_cycle == 1

    coordinator._launch_background_slow_refresh({SYSTEM_ID}, get_with_ttl)  # ruff: ignore[private-member-access]
    second_task = coordinator._slow_metrics_bg_task  # ruff: ignore[private-member-access]
    assert second_task is not None
    assert second_task is not first_task
    await second_task

    # The system's slow-metric cache never advances its timestamp on a
    # permanent failure, so it re-enters "needs refresh" every cycle. Without
    # the backoff key on the background call this re-invokes (and re-logs)
    # the endpoint every cycle; with it, the open backoff window suppresses
    # the retry.
    assert dynamic_price.call_count == calls_after_first_cycle


# --- Shelly realtime timeout backoff (codeless failure must still back off) ---
#
# A Shelly Cloud realtime-power fetch that times out raises a JackeryApiError
# with NO ``code=`` token, so ``_endpoint_backoff_note_failure`` records nothing
# and the background refresh re-issued the 8s request at an unreachable device
# every cycle forever. A dedicated timeout ladder, scoped strictly to the
# ``shelly_realtime:`` key, now opens a suppressing window so the storm stops.

_SHELLY_REALTIME_KEY = "shelly_realtime:5c013b048e3c"


def _shelly_timeout_error() -> JackeryApiError:
    """Build the codeless timeout error the Shelly realtime fetcher raises."""
    err = JackeryApiError(
        "Shelly realtime-power fetch timed out after 8s for 5c013b048e3c",
    )
    err.__cause__ = TimeoutError()
    return err


def test_shelly_realtime_timeout_is_backoffable() -> None:
    """A Shelly realtime key that timed out is eligible for timeout backoff."""
    assert (
        JackerySolarVaultCoordinator._is_backoffable_timeout(  # ruff: ignore[private-member-access]
            _SHELLY_REALTIME_KEY,
            _shelly_timeout_error(),
        )
        is True
    )


def test_update_cycle_never_polls_shelly_realtime_power() -> None:
    """Shelly live power is push-driven and has no coordinator cadence."""
    source = inspect.getsource(JackerySolarVaultCoordinator._async_update_data_guarded)  # ruff: ignore[private-member-access]

    assert "async_get_shelly_realtime_power" not in source
    assert "_enrich_shelly_cloud_realtime" not in source


def test_non_shelly_timeout_is_not_backoffable() -> None:
    """A non-Shelly key that timed out keeps its normal retry cadence."""
    assert (
        JackerySolarVaultCoordinator._is_backoffable_timeout(  # ruff: ignore[private-member-access]
            _DIAG_KEY,
            _shelly_timeout_error(),
        )
        is False
    )


def test_shelly_non_timeout_error_is_not_backoffable() -> None:
    """A Shelly failure without a TimeoutError cause is not timeout-backed-off."""
    assert (
        JackerySolarVaultCoordinator._is_backoffable_timeout(  # ruff: ignore[private-member-access]
            _SHELLY_REALTIME_KEY,
            _BACKOFF_ERROR,
        )
        is False
    )


def test_missing_backoff_key_is_not_backoffable() -> None:
    """A ``None`` backoff key is never timeout-backed-off."""
    assert (
        JackerySolarVaultCoordinator._is_backoffable_timeout(  # ruff: ignore[private-member-access]
            None,
            _shelly_timeout_error(),
        )
        is False
    )


def test_shelly_timeout_opens_suppressing_window_and_escalates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recorded Shelly timeout suppresses the next fetch and escalates on repeat."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()

    coordinator._endpoint_backoff_note_timeout(_SHELLY_REALTIME_KEY)  # ruff: ignore[private-member-access]

    assert coordinator._endpoint_backoff_active(_SHELLY_REALTIME_KEY, _NOW) is True  # ruff: ignore[private-member-access]
    first_until = coordinator._endpoint_backoff[_SHELLY_REALTIME_KEY]["until"]  # ruff: ignore[private-member-access]

    coordinator._endpoint_backoff_note_timeout(_SHELLY_REALTIME_KEY)  # ruff: ignore[private-member-access]

    assert coordinator._endpoint_backoff[_SHELLY_REALTIME_KEY]["until"] > first_until  # ruff: ignore[private-member-access]


def test_shelly_timeout_window_clears_on_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recovered fetch drops the timeout backoff window."""
    _freeze(monkeypatch, _NOW)
    coordinator = _bare_coordinator()
    coordinator._endpoint_backoff_note_timeout(_SHELLY_REALTIME_KEY)  # ruff: ignore[private-member-access]

    coordinator._endpoint_backoff_note_success(_SHELLY_REALTIME_KEY)  # ruff: ignore[private-member-access]

    assert _SHELLY_REALTIME_KEY not in coordinator._endpoint_backoff  # ruff: ignore[private-member-access]
