"""Failure isolation and recovery for the shared statistic refresh batch."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.jackery_solarvault import sensor as sensor_module
from custom_components.jackery_solarvault.sensor import (
    _StatCacheSnapshot,  # ruff: ignore[import-private-name]
    _StatRefreshBatch,  # ruff: ignore[import-private-name]
    _StatRefreshContext,  # ruff: ignore[import-private-name]
)


def _stat_entity(hass: MagicMock, device_id: str) -> MagicMock:
    """Supply entity boundaries while running the real batch implementation."""
    entity = MagicMock(
        hass=hass,
        unique_id=device_id,
        _device_id=device_id,
        _cache_refresh_active=True,
        _cache_generation=0,
        _payload={},
    )
    now = datetime(2026, 8, 21, 15, 12, tzinfo=UTC)
    entity.configure_mock(**{
        "coordinator.entry.async_create_background_task.side_effect": (
            lambda _hass, operation, _name: asyncio.create_task(operation)
        ),
        "_capture_refresh_context.return_value": _StatRefreshContext(
            payload={},
            local_now=now,
            local_today=now.date(),
            local_daily_raw=None,
            local_period_raw=None,
            local_timezone=UTC,
        ),
        "_refresh_cache.return_value": _StatCacheSnapshot(
            native_value=1.0,
            attrs={},
            source_section="statistic",
            last_reset=None,
        ),
    })
    return entity


async def _finish_batch(batch: _StatRefreshBatch) -> None:
    """Await the exact owned task, not a timing-dependent sleep."""
    task = batch._task  # ruff: ignore[private-member-access]
    assert task is not None
    await task


@pytest.mark.parametrize(
    ["stage", "failure_log"],
    [
        ["copy", "capture statistic device payload"],
        ["capture", "capture statistic refresh context"],
        ["compute", "compute statistic cache"],
        ["apply", "apply statistic cache"],
        ["write", "write statistic state"],
        ["recover", "apply statistic refresh result"],
    ],
)
async def test_stat_refresh_failure_does_not_strand_peer(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stage: str,
    failure_log: str,
) -> None:
    """Every failing entity is isolated and can succeed on its next generation."""
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock(side_effect=asyncio.to_thread)
    bad = _stat_entity(hass, "bad-device")
    peer = _stat_entity(hass, "peer-device")
    batch = _StatRefreshBatch()
    error = RuntimeError("statistic boundary failed")
    failing_methods = {
        "capture": "_capture_refresh_context",
        "compute": "_refresh_cache",
        "apply": "_apply_cache_snapshot",
        "write": "_write_cached_state",
        "recover": "_refresh_availability_cache",
    }
    with monkeypatch.context() as scoped:
        if stage == "copy":
            scoped.setattr(
                sensor_module, "deepcopy", MagicMock(side_effect=[error, {}])
            )
        else:
            scoped.setattr(getattr(bad, failing_methods[stage]), "side_effect", error)
            if stage == "recover":
                scoped.setattr(bad._refresh_cache, "side_effect", error)  # ruff: ignore[private-member-access]
        batch.request(bad, write_state=True)
        batch.request(peer, write_state=True)
        await _finish_batch(batch)

    peer._write_cached_state.assert_called_once_with()  # ruff: ignore[private-member-access]
    assert failure_log in caplog.text
    assert "bad-device" in caplog.text
    bad._write_cached_state.reset_mock()  # ruff: ignore[private-member-access]

    batch.request(bad, write_state=True)
    await _finish_batch(batch)

    bad._write_cached_state.assert_called_once_with()  # ruff: ignore[private-member-access]
    assert not batch._failure_signatures  # ruff: ignore[private-member-access]


@pytest.mark.parametrize("stage", ["start", "capture", "executor"])
async def test_failed_batch_can_be_restarted(
    caplog: pytest.LogCaptureFixture,
    stage: str,
) -> None:
    """Failure of a shared batch boundary releases ownership and permits retry."""
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock(side_effect=asyncio.to_thread)
    entity = _stat_entity(hass, "retry-device")
    batch = _StatRefreshBatch()
    error = RuntimeError("batch boundary failed")
    if stage == "start":
        scheduler = entity.coordinator.entry.async_create_background_task
        original_scheduler = scheduler.side_effect
        scheduler.side_effect = error
        batch.request(entity, write_state=True)
        scheduler.side_effect = original_scheduler
        assert "start statistic refresh batch" in caplog.text
    elif stage == "capture":
        with patch.object(batch, "_capture_requests", side_effect=error):
            batch.request(entity, write_state=True)
            await _finish_batch(batch)
        assert "capture statistic refresh batch" in caplog.text
    else:
        hass.async_add_executor_job.side_effect = error
        batch.request(entity, write_state=True)
        await _finish_batch(batch)
        hass.async_add_executor_job.side_effect = asyncio.to_thread
        assert "execute statistic refresh batch" in caplog.text

    entity._write_cached_state.assert_not_called()  # ruff: ignore[private-member-access]
    batch.request(entity, write_state=True)
    await _finish_batch(batch)
    entity._write_cached_state.assert_called_once_with()  # ruff: ignore[private-member-access]
