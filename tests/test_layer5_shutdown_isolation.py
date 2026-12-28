"""Regression tests for HTTP-independent Layer-5 shutdown cleanup."""

import asyncio
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

from custom_components.jackery_solarvault import coordinator as coordinator_module
from custom_components.jackery_solarvault.const import CONF_ENABLE_BLE_TRANSPORT
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    import pytest

    from homeassistant.core import HomeAssistant


class _CancellationResistantTransport:
    """Transport double that proves timeout does not await cancellation."""

    def __init__(self, entered: asyncio.Event, release: asyncio.Event) -> None:
        self._entered = entered
        self._release = release
        self.stop_calls = 0

    async def async_stop(self) -> None:
        """Ignore task cancellation until the test explicitly releases cleanup."""
        self.stop_calls += 1
        self._entered.set()
        try:
            await self._release.wait()
        except asyncio.CancelledError:
            await self._release.wait()


def _bare_coordinator(hass: HomeAssistant) -> JackerySolarVaultCoordinator:
    """Create only the state required by the bounded Layer-5 shutdown helpers."""
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    coordinator.hass = hass
    cast("Any", coordinator).entry = SimpleNamespace(entry_id="layer5-shutdown-test")
    coordinator._mqtt = None  # ruff: ignore[private-member-access]
    coordinator._ble_listener = None  # ruff: ignore[private-member-access]
    coordinator._ble_start_lock = asyncio.Lock()  # ruff: ignore[private-member-access]
    coordinator._layer5_stop_lock = asyncio.Lock()  # ruff: ignore[private-member-access]
    coordinator._layer5_stop_tasks = {}  # ruff: ignore[private-member-access]
    return coordinator  # pyrefly: ignore [no-any-return-implicit]


async def test_concurrent_layer5_stop_callers_share_one_successful_result(
    hass: HomeAssistant,
) -> None:
    """Concurrent shutdown and reaper calls cannot consume one task twice."""
    entered = asyncio.Event()
    release = asyncio.Event()

    class _Transport:
        def __init__(self) -> None:
            self.stop_calls = 0

        async def async_stop(self) -> None:
            self.stop_calls += 1
            entered.set()
            await release.wait()

    transport = _Transport()
    coordinator = _bare_coordinator(hass)
    coordinator._ble_listener = transport  # ruff: ignore[private-member-access]

    first = asyncio.create_task(coordinator._async_stop_layer5_transports())  # ruff: ignore[private-member-access]
    await asyncio.wait_for(entered.wait(), timeout=1.0)
    second = asyncio.create_task(coordinator._async_stop_layer5_transports())  # ruff: ignore[private-member-access]
    await asyncio.sleep(0)
    release.set()
    first_errors, second_errors = await asyncio.gather(first, second)

    assert first_errors == []
    assert second_errors == []
    assert transport.stop_calls == 1
    assert coordinator._ble_listener is None  # ruff: ignore[private-member-access]


async def test_layer5_stop_is_hard_bounded_and_single_flight(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cancellation-resistant stop returns on time and is never duplicated."""
    entered = asyncio.Event()
    release = asyncio.Event()
    transport = _CancellationResistantTransport(entered, release)
    coordinator = _bare_coordinator(hass)
    # pyrefly: ignore [bad-assignment]
    cast("Any", coordinator)._mqtt = transport  # ruff: ignore[private-member-access]
    monkeypatch.setattr(
        coordinator_module,
        "_BACKGROUND_TASK_STOP_TIMEOUT_SEC",
        0.01,
    )

    async def _release_later() -> None:
        await asyncio.sleep(0.2)
        release.set()

    release_task = asyncio.create_task(_release_later())
    started = time.monotonic()
    first_errors = await coordinator._async_stop_layer5_transports()  # ruff: ignore[private-member-access]
    elapsed = time.monotonic() - started
    second_errors = await coordinator._async_stop_layer5_transports()  # ruff: ignore[private-member-access]

    assert elapsed < 0.1  # ruff: ignore[magic-value-comparison]
    assert transport.stop_calls == 1
    assert first_errors
    assert second_errors
    assert coordinator._mqtt is transport  # ruff: ignore[private-member-access]

    await release_task
    await asyncio.sleep(0)
    assert await coordinator._async_stop_layer5_transports() == []  # ruff: ignore[private-member-access]
    assert coordinator._mqtt is None  # ruff: ignore[private-member-access]


async def test_primary_shutdown_does_not_fail_on_supplemental_stop_error(
    hass: HomeAssistant,
) -> None:
    """Primary shutdown defers Layer 5 without waiting or discarding ownership."""
    coordinator = _bare_coordinator(hass)
    # pyrefly: ignore [bad-assignment]
    coordinator._mqtt = object()  # ruff: ignore[private-member-access]
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator._poll_watchdog_unsub = None  # ruff: ignore[private-member-access]
    coordinator._active_http_update_tasks = set()  # ruff: ignore[private-member-access]
    coordinator._async_flush_payload_debug_events = AsyncMock(return_value=None)  # ruff: ignore[private-member-access]
    coordinator._supplemental_transport_tasks = MagicMock(return_value=set())  # ruff: ignore[private-member-access]
    coordinator._retain_pending_supplemental_tasks = MagicMock()  # ruff: ignore[private-member-access]
    coordinator._async_stop_layer5_transports = AsyncMock(  # ruff: ignore[private-member-access]
        return_value=["MQTT stop is still pending"]
    )
    base_shutdown = hass.async_create_background_task(
        asyncio.sleep(0),
        name="completed-primary-http-shutdown",
        eager_start=False,
    )
    await base_shutdown
    coordinator._base_shutdown_task = base_shutdown  # ruff: ignore[private-member-access]

    await coordinator.async_shutdown()

    assert coordinator.has_pending_supplemental_transport_cleanup is True
    coordinator._async_stop_layer5_transports.assert_not_awaited()  # ruff: ignore[private-member-access]


async def test_primary_shutdown_does_not_wait_for_pending_ble_drain(
    hass: HomeAssistant,
) -> None:
    """The supplemental BLE owner must not fence the stopped HTTP runtime."""
    coordinator = _bare_coordinator(hass)
    coordinator._ble_listener = object()  # ruff: ignore[private-member-access]
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator._poll_watchdog_unsub = None  # ruff: ignore[private-member-access]
    coordinator._active_http_update_tasks = set()  # ruff: ignore[private-member-access]
    coordinator._async_flush_payload_debug_events = AsyncMock(return_value=None)  # ruff: ignore[private-member-access]
    coordinator._supplemental_transport_tasks = MagicMock(return_value=set())  # ruff: ignore[private-member-access]
    coordinator._retain_pending_supplemental_tasks = MagicMock()  # ruff: ignore[private-member-access]
    coordinator._async_stop_layer5_transports = AsyncMock(  # ruff: ignore[private-member-access]
        return_value=["BLE stop still pending after 2.0s"]
    )
    base_shutdown = hass.async_create_background_task(
        asyncio.sleep(0),
        name="completed-primary-http-shutdown-with-ble-drain",
        eager_start=False,
    )
    await base_shutdown
    coordinator._base_shutdown_task = base_shutdown  # ruff: ignore[private-member-access]

    await coordinator.async_shutdown()

    assert coordinator._ble_shutdown_drain_active is True  # ruff: ignore[private-member-access]
    assert coordinator._ble_listener is not None  # ruff: ignore[private-member-access]


async def test_shutdown_waits_for_inflight_ble_start_before_transport_snapshot(
    hass: HomeAssistant,
) -> None:
    """Primary shutdown never waits for an in-flight supplemental BLE start."""
    start_holds_lock = asyncio.Event()
    release_start = asyncio.Event()

    class _Transport:
        def __init__(self) -> None:
            self.stop_calls = 0

        async def async_stop(self) -> None:
            self.stop_calls += 1

    transport = _Transport()
    coordinator = _bare_coordinator(hass)
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator._poll_watchdog_unsub = None  # ruff: ignore[private-member-access]
    coordinator._active_http_update_tasks = set()  # ruff: ignore[private-member-access]
    coordinator._async_flush_payload_debug_events = AsyncMock(return_value=None)  # ruff: ignore[private-member-access]
    coordinator._supplemental_transport_tasks = MagicMock(return_value=set())  # ruff: ignore[private-member-access]
    coordinator._retain_pending_supplemental_tasks = MagicMock()  # ruff: ignore[private-member-access]
    base_shutdown = hass.async_create_background_task(
        asyncio.sleep(0),
        name="completed-primary-http-shutdown-with-inflight-ble-start",
        eager_start=False,
    )
    await base_shutdown
    coordinator._base_shutdown_task = base_shutdown  # ruff: ignore[private-member-access]

    async def _finish_start() -> None:
        async with coordinator._ble_start_lock:  # ruff: ignore[private-member-access]
            start_holds_lock.set()
            await release_start.wait()
            coordinator._ble_listener = transport  # ruff: ignore[private-member-access]

    start_task = asyncio.create_task(_finish_start())
    await asyncio.wait_for(start_holds_lock.wait(), timeout=1.0)
    shutdown_task = asyncio.create_task(coordinator.async_shutdown())
    try:
        await asyncio.sleep(0)
        assert coordinator._shutdown_started is True  # ruff: ignore[private-member-access]
        assert shutdown_task.done()
    finally:
        release_start.set()

    await asyncio.wait_for(start_task, timeout=1.0)
    await asyncio.wait_for(shutdown_task, timeout=1.0)
    assert coordinator._ble_listener is transport  # ruff: ignore[private-member-access]
    await coordinator.async_stop_supplemental_transports()
    assert transport.stop_calls == 1
    assert coordinator._ble_listener is None  # ruff: ignore[private-member-access]
    assert coordinator._ble_shutdown_drain_active is False  # ruff: ignore[private-member-access]


async def test_ble_start_rechecks_shutdown_after_executor_import() -> None:
    """A shutdown fence raised during import prevents a new BLE listener start."""
    import_started = asyncio.Event()
    release_import = asyncio.Event()
    constructed = 0

    class _Listener:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            nonlocal constructed
            constructed += 1

        async def async_start(  # ruff: ignore[unused-self]
            self,
            _device_ids: list[str],
        ) -> None:
            raise AssertionError("post-fence BLE listener must not start")  # ruff: ignore[raise-exception-with-message]

    async def _async_add_executor_job(
        _call: object,
        *_args: object,
    ) -> object:
        import_started.set()
        await release_import.wait()
        return SimpleNamespace(JackeryBleListener=_Listener)

    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    coordinator.hass = cast(
        "HomeAssistant",
        SimpleNamespace(
            async_add_executor_job=_async_add_executor_job,
        ),
    )
    cast("Any", coordinator).entry = SimpleNamespace(
        entry_id="ble-start-shutdown-race",
        data={},
        options={CONF_ENABLE_BLE_TRANSPORT: True},
    )
    coordinator._ble_start_lock = asyncio.Lock()  # ruff: ignore[private-member-access]
    coordinator._ble_ota_pending = {}  # ruff: ignore[private-member-access]
    coordinator._ble_listener = None  # ruff: ignore[private-member-access]
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator._device_index = {"dev": {}}  # ruff: ignore[private-member-access]
    coordinator._ble_connect_backoff = {}  # ruff: ignore[private-member-access]

    start_task = asyncio.create_task(coordinator.async_start_ble_transport())
    await asyncio.wait_for(import_started.wait(), timeout=1.0)
    coordinator._shutdown_started = True  # ruff: ignore[private-member-access]
    release_import.set()
    await asyncio.wait_for(start_task, timeout=1.0)

    assert constructed == 0
    assert coordinator._ble_listener is None  # ruff: ignore[private-member-access]


async def test_partial_ble_start_cleanup_failure_retains_exact_owner() -> None:
    """A partly started listener is retained when its cleanup cannot finish."""
    scheduled_retries = 0

    class _Listener:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            return

        async def async_start(  # ruff: ignore[unused-self]
            self,
            _device_ids: list[str],
        ) -> None:
            raise RuntimeError("partial start failed")  # ruff: ignore[raise-exception-with-message]

        async def async_stop(self) -> None:  # ruff: ignore[unused-self]
            raise RuntimeError("partial cleanup failed")  # ruff: ignore[raise-exception-with-message]

    async def _async_add_executor_job(  # ruff: ignore[unused-async]
        _call: object,
        *_args: object,
    ) -> object:
        return SimpleNamespace(JackeryBleListener=_Listener)

    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    coordinator.hass = cast(
        "HomeAssistant",
        SimpleNamespace(
            async_add_executor_job=_async_add_executor_job,
        ),
    )
    cast("Any", coordinator).entry = SimpleNamespace(
        entry_id="ble-partial-start-failure",
        data={},
        options={CONF_ENABLE_BLE_TRANSPORT: True},
    )
    coordinator._ble_start_lock = asyncio.Lock()  # ruff: ignore[private-member-access]
    coordinator._ble_ota_pending = {}  # ruff: ignore[private-member-access]
    coordinator._ble_listener = None  # ruff: ignore[private-member-access]
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    coordinator._device_index = {"dev": {}}  # ruff: ignore[private-member-access]
    coordinator._ble_connect_backoff = {}  # ruff: ignore[private-member-access]

    def _schedule_retry() -> None:
        nonlocal scheduled_retries
        scheduled_retries += 1

    coordinator._schedule_ble_start_retry = _schedule_retry  # type: ignore[method-assign]  # ruff: ignore[private-member-access]

    await coordinator.async_start_ble_transport()

    assert isinstance(coordinator._ble_listener, _Listener)  # ruff: ignore[private-member-access]
    assert scheduled_retries == 0


async def test_layer5_stop_task_factory_failure_keeps_transport_retryable() -> None:
    """Rejected HA task creation closes coroutines and preserves stop ownership."""
    created_wrapper: Coroutine[Any, Any, None] | None = None

    class _RejectingHass:
        def async_create_background_task(  # ruff: ignore[unused-self]
            self,
            target: Coroutine[Any, Any, None],
            **_kwargs: object,
        ) -> asyncio.Task[None]:
            nonlocal created_wrapper
            created_wrapper = target
            raise RuntimeError("task factory rejected")  # ruff: ignore[raise-exception-with-message]

    class _Transport:
        def __init__(self) -> None:
            self.operation: Coroutine[Any, Any, None] | None = None

        async def _async_stop(self) -> None:  # ruff: ignore[unused-self]
            return

        def async_stop(self) -> Coroutine[Any, Any, None]:
            self.operation = self._async_stop()
            return self.operation

    transport = _Transport()
    coordinator = JackerySolarVaultCoordinator.__new__(
        JackerySolarVaultCoordinator,
    )
    coordinator.hass = cast("HomeAssistant", _RejectingHass())
    cast("Any", coordinator).entry = SimpleNamespace(entry_id="rejected-stop-owner")
    vars(coordinator)["_mqtt"] = transport
    coordinator._ble_listener = None  # ruff: ignore[private-member-access]
    coordinator._layer5_stop_tasks = {}  # ruff: ignore[private-member-access]

    errors = await coordinator._async_stop_layer5_transports()  # ruff: ignore[private-member-access]

    assert errors == ["MQTT stop task creation failed: task factory rejected"]
    assert coordinator._mqtt is transport  # ruff: ignore[private-member-access]
    assert created_wrapper is not None
    # pyrefly: ignore [missing-attribute]
    assert created_wrapper.cr_frame is None
    assert transport.operation is not None
    # pyrefly: ignore [missing-attribute]
    assert transport.operation.cr_frame is None


async def test_completed_http_failure_is_observed_during_shutdown(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """An already failed HTTP task must be logged and removed from tracking."""
    coordinator = _bare_coordinator(hass)
    task = asyncio.create_task(
        AsyncMock(side_effect=RuntimeError("HTTP task failed"))(),
        name="failed-http-update",
    )
    await asyncio.gather(task, return_exceptions=True)
    coordinator._active_http_update_tasks = {task}  # ruff: ignore[private-member-access]

    await coordinator._async_cancel_active_http_updates_for_shutdown()  # ruff: ignore[private-member-access]

    assert not coordinator._active_http_update_tasks  # ruff: ignore[private-member-access]
    assert "HTTP task failed" in caplog.text


async def test_supplemental_cleanup_observes_failed_task(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Failed supplemental work cannot prevent other transport cleanup."""
    coordinator = _bare_coordinator(hass)
    task = asyncio.create_task(
        AsyncMock(side_effect=RuntimeError("supplemental task failed"))(),
        name="failed-supplemental-task",
    )
    await asyncio.gather(task, return_exceptions=True)
    coordinator._async_flush_payload_debug_events = AsyncMock()  # ruff: ignore[private-member-access]
    coordinator._supplemental_transport_tasks = MagicMock(return_value={task})  # ruff: ignore[private-member-access]
    retain = MagicMock()
    coordinator._retain_pending_supplemental_tasks = retain  # ruff: ignore[private-member-access]
    stop = AsyncMock(return_value=[])
    coordinator._async_stop_layer5_transports = stop  # ruff: ignore[private-member-access]

    await coordinator.async_stop_supplemental_transports()

    retain.assert_called_once_with(set())
    stop.assert_awaited_once_with()
    assert "supplemental task failed" in caplog.text


async def test_layer5_sync_and_async_stop_failures_retain_exact_owner(
    hass: HomeAssistant,
) -> None:
    """Both immediate and deferred stop errors preserve retryable ownership."""
    coordinator = _bare_coordinator(hass)
    mqtt = SimpleNamespace(
        async_stop=MagicMock(side_effect=RuntimeError("MQTT stop failed"))
    )
    ble = SimpleNamespace(
        async_stop=AsyncMock(side_effect=RuntimeError("BLE stop failed"))
    )
    vars(coordinator)["_mqtt"] = mqtt
    vars(coordinator)["_ble_listener"] = ble

    errors = await coordinator._async_stop_layer5_transports()  # ruff: ignore[private-member-access]

    assert set(errors) == {
        "MQTT stop failed: MQTT stop failed",
        "BLE stop failed: BLE stop failed",
    }
    assert coordinator._mqtt is mqtt  # ruff: ignore[private-member-access]
    assert coordinator._ble_listener is ble  # ruff: ignore[private-member-access]


async def test_ble_reconcile_failure_keeps_owner_and_http_independent(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed optional BLE restart must not replace its current owner."""
    coordinator = _bare_coordinator(hass)
    coordinator._shutdown_started = False  # ruff: ignore[private-member-access]
    listener = SimpleNamespace(
        async_stop=AsyncMock(side_effect=RuntimeError("BLE stop failed"))
    )
    vars(coordinator)["_ble_listener"] = listener
    start = AsyncMock()
    coordinator.async_start_ble_transport = start

    await coordinator.async_reconcile_ble_transport()

    listener.async_stop.assert_awaited_once_with()
    assert coordinator._ble_listener is listener  # ruff: ignore[private-member-access]
    start.assert_not_awaited()
    assert "HTTP remains active" in caplog.text
