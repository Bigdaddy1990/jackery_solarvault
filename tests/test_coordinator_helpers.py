"""Behavioral unit tests for coordinator pure helper functions.

These exercise the safe enrichment, payload signature, slow-fetch log level,
control coercion, transport command parsing, and dict merging helpers
without any Home Assistant recorder dependency.
"""

import asyncio
from collections import deque
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jackery_solarvault import coordinator as coordinator_module
from custom_components.jackery_solarvault.client import JackeryError
from custom_components.jackery_solarvault.coordinator import (
    _SYSTEM_BUSY_API_CODE,  # ruff: ignore[import-private-name]
    BackfillStatus,
    JackerySolarVaultCoordinator,
    _is_system_busy_error,  # ruff: ignore[import-private-name]
    _merge_identified_dict_lists,  # ruff: ignore[import-private-name]
    _normalize_backfill_status,  # ruff: ignore[import-private-name]
    _slow_fetch_failure_log_level,  # ruff: ignore[import-private-name]
    _stable_payload_debug_signature,  # ruff: ignore[import-private-name]
    merge_missing_dict_values,
    merge_present_dict_values,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

# ---------------------------------------------------------------------------
# _safe_enrich
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# _stable_payload_debug_signature
# ---------------------------------------------------------------------------


def test_stable_payload_debug_signature_basic() -> None:
    """Basic event produces deterministic signature."""
    event = {
        "kind": "request",
        "topic": "/v1/device/stat/ct",
        "payload": {"messageType": "stat", "body": {"key": "value"}},
        "body_type": "json",
        "data_type": "ct_stat",
        "response_data_type": "json",
        "status": 200,
        "response": {"data": {"result": "ok"}},
    }
    sig = _stable_payload_debug_signature(event)
    assert isinstance(sig, str)
    assert len(sig) > 0


def test_stable_payload_debug_signature_excludes_per_message_ids() -> None:
    """id, timestamp, messageId, entry_id are excluded from signature."""
    event1 = {
        "kind": "request",
        "topic": "/v1/device/stat/ct",
        "id": "msg-1",
        "timestamp": "2024-01-01T00:00:00Z",
        "payload": {
            "messageType": "stat",
            "body": {"key": "value"},
            "messageId": "mid-1",
        },
        "entry_id": "entry-1",
        "status": 200,
    }
    event2 = {
        "kind": "request",
        "topic": "/v1/device/stat/ct",
        "id": "msg-2",
        "timestamp": "2024-01-01T00:00:01Z",
        "payload": {
            "messageType": "stat",
            "body": {"key": "value"},
            "messageId": "mid-2",
        },
        "entry_id": "entry-2",
        "status": 200,
    }
    # Same content, different per-message fields -> same signature
    assert _stable_payload_debug_signature(event1) == _stable_payload_debug_signature(
        event2
    )


def test_stable_payload_debug_signature_different_body_yields_different_sig() -> None:
    """Different body content produces different signature."""
    event1 = {
        "kind": "request",
        "topic": "/v1/device/stat/ct",
        "payload": {"messageType": "stat", "body": {"value": 1}},
        "status": 200,
    }
    event2 = {
        "kind": "request",
        "topic": "/v1/device/stat/ct",
        "payload": {"messageType": "stat", "body": {"value": 2}},
        "status": 200,
    }
    assert _stable_payload_debug_signature(event1) != _stable_payload_debug_signature(
        event2
    )


def test_stable_payload_debug_signature_handles_missing_fields() -> None:
    """Missing optional fields don't crash."""
    event = {"kind": "request", "topic": "/v1/test"}
    sig = _stable_payload_debug_signature(event)
    assert isinstance(sig, str)


def test_stable_payload_debug_signature_response_data_type_handling() -> None:
    """response.data_type is included in signature."""
    event1 = {
        "kind": "response",
        "topic": "/v1/test",
        "response_data_type": "json",
        "status": 200,
    }
    event2 = {
        "kind": "response",
        "topic": "/v1/test",
        "response_data_type": "text",
        "status": 200,
    }
    assert _stable_payload_debug_signature(event1) != _stable_payload_debug_signature(
        event2
    )


# ---------------------------------------------------------------------------
# _slow_fetch_failure_log_level
# ---------------------------------------------------------------------------


def test_slow_fetch_failure_log_level_shelly_realtime_returns_warning() -> None:
    """Shelly realtime fetch errors return WARNING level."""
    err = JackeryError("shelly_realtime fetch failed")
    level = _slow_fetch_failure_log_level(err, suppressed=True)
    assert level == 30  # logging.WARNING  # ruff: ignore[magic-value-comparison]


def test_slow_fetch_failure_log_level_shelly_realtime_case_insensitive() -> None:
    """Shelly realtime detection is case-insensitive."""
    err = JackeryError("REALTIME-POWER error")
    level = _slow_fetch_failure_log_level(err, suppressed=True)
    assert level == 30  # logging.WARNING  # ruff: ignore[magic-value-comparison]


def test_slow_fetch_failure_log_level_suppressed_returns_debug() -> None:
    """Suppressed non-Shelly errors return DEBUG level."""
    err = JackeryError("some other error")
    level = _slow_fetch_failure_log_level(err, suppressed=True)
    assert level == 10  # logging.DEBUG  # ruff: ignore[magic-value-comparison]


def test_slow_fetch_failure_log_level_timeout_cause_returns_debug() -> None:
    """TimeoutError cause returns DEBUG level."""
    err = JackeryError("timeout")
    err.__cause__ = TimeoutError("timeout")
    level = _slow_fetch_failure_log_level(err, suppressed=False)
    assert level == 10  # logging.DEBUG  # ruff: ignore[magic-value-comparison]


def test_slow_fetch_failure_log_level_non_suppressed_returns_warning() -> None:
    """Non-suppressed, non-timeout, non-Shelly errors return WARNING."""
    err = JackeryError("api error")
    level = _slow_fetch_failure_log_level(err, suppressed=False)
    assert level == 30  # logging.WARNING  # ruff: ignore[magic-value-comparison]


# ---------------------------------------------------------------------------
# _merge_identified_dict_lists
# ---------------------------------------------------------------------------


def test_merge_identified_dict_lists_basic() -> None:
    """Basic merge of identified dict lists."""
    current = [
        {"id": "1", "name": "A", "value": 10},
        {"id": "2", "name": "B", "value": 20},
    ]
    updates = [
        {"id": "1", "value": 15},  # update existing
        {"id": "3", "name": "C", "value": 30},  # add new
    ]
    result = _merge_identified_dict_lists(current, updates)
    assert result is not None
    assert len(result) == 3  # ruff: ignore[magic-value-comparison]
    # Find updated item
    item1 = next(item for item in result if item["id"] == "1")
    assert item1["value"] == 15  # ruff: ignore[magic-value-comparison]
    assert item1["name"] == "A"  # preserved
    # Find new item
    item3 = next(item for item in result if item["id"] == "3")
    assert item3["name"] == "C"
    assert item3["value"] == 30  # ruff: ignore[magic-value-comparison]


def test_merge_identified_dict_lists_non_dict_current_returns_none() -> None:
    """Non-dict items in current returns None."""
    current = [{"id": "1"}, "not-a-dict"]
    updates = [{"id": "1"}]
    assert _merge_identified_dict_lists(current, updates) is None


def test_merge_identified_dict_lists_non_dict_updates_returns_none() -> None:
    """Non-dict items in updates returns None."""
    current = [{"id": "1"}]
    updates = [{"id": "1"}, "not-a-dict"]
    assert _merge_identified_dict_lists(current, updates) is None


def test_merge_identified_dict_lists_empty_updates_returns_none() -> None:
    """Empty updates returns None."""
    current = [{"id": "1"}]
    updates = []
    assert _merge_identified_dict_lists(current, updates) is None


def test_merge_identified_dict_lists_missing_identity_returns_none() -> None:
    """Update without identity returns None."""
    current = [{"id": "1", "value": 10}]
    updates = [{"name": "no-id"}]  # no serial or id key
    assert _merge_identified_dict_lists(current, updates) is None


def test_merge_identified_dict_lists_serial_key() -> None:
    """Merge uses serial key for identity."""
    current = [{"devSn": "sn-1", "value": 10}]
    updates = [{"devSn": "sn-1", "value": 20}]
    result = _merge_identified_dict_lists(current, updates)
    assert result is not None
    assert result[0]["value"] == 20  # ruff: ignore[magic-value-comparison]


# ---------------------------------------------------------------------------
# merge_present_dict_values (additional tests)
# ---------------------------------------------------------------------------


def test_merge_present_dict_values_nested_dict() -> None:
    """Nested dicts are merged recursively."""
    base = {"config": {"mode": "auto", "threshold": 100}}
    update = {"config": {"threshold": 200}}
    merged = merge_present_dict_values(base, update)
    assert merged["config"]["mode"] == "auto"  # preserved
    assert merged["config"]["threshold"] == 200  # updated  # ruff: ignore[magic-value-comparison]


def test_merge_present_dict_values_blank_value_preserved() -> None:
    """Blank update value preserves existing value."""
    base = {"name": "device", "value": 42}
    update = {"value": None, "name": ""}  # blank values
    merged = merge_present_dict_values(base, update)
    assert merged["name"] == "device"
    assert merged["value"] == 42  # ruff: ignore[magic-value-comparison]


def test_merge_present_dict_values_list_merge() -> None:
    """List of dicts with identity is merged."""
    base = {"devices": [{"id": "1", "power": 10}]}
    update = {"devices": [{"id": "1", "power": 20}, {"id": "2", "power": 30}]}
    merged = merge_present_dict_values(base, update)
    assert len(merged["devices"]) == 2  # ruff: ignore[magic-value-comparison]
    assert merged["devices"][0]["power"] == 20  # ruff: ignore[magic-value-comparison]
    assert merged["devices"][1]["power"] == 30  # ruff: ignore[magic-value-comparison]


# ---------------------------------------------------------------------------
# merge_missing_dict_values
# ---------------------------------------------------------------------------


def test_merge_missing_dict_values_fills_absent() -> None:
    """Absent keys are filled from updates."""
    base = {"existing": "value"}
    update = {"new_key": "new_value", "also_new": 123}
    merged = merge_missing_dict_values(base, update)
    assert merged["existing"] == "value"
    assert merged["new_key"] == "new_value"
    assert merged["also_new"] == 123  # ruff: ignore[magic-value-comparison]


def test_merge_missing_dict_values_empty_string_filled() -> None:
    """Empty string current value is filled from update."""
    base = {"name": "", "value": 42}
    update = {"name": "filled", "value": 100}
    merged = merge_missing_dict_values(base, update)
    assert merged["name"] == "filled"
    assert merged["value"] == 42  # 42 is not blank, preserved  # ruff: ignore[magic-value-comparison]


def test_merge_missing_dict_values_none_filled() -> None:
    """None current value is filled from update."""
    base = {"name": None, "value": 42}
    update = {"name": "filled", "value": 100}
    merged = merge_missing_dict_values(base, update)
    assert merged["name"] == "filled"
    assert merged["value"] == 42  # ruff: ignore[magic-value-comparison]


def test_merge_missing_dict_values_empty_list_filled() -> None:
    """Empty list current value is filled from update."""
    base = {"items": [], "value": 42}
    update = {"items": [1, 2, 3], "value": 100}
    merged = merge_missing_dict_values(base, update)
    assert merged["items"] == [1, 2, 3]
    assert merged["value"] == 42  # ruff: ignore[magic-value-comparison]


def test_merge_missing_dict_values_populated_preserved() -> None:
    """Populated current value is preserved."""
    base = {"name": "original", "value": 100}
    update = {"name": "update", "value": 200}
    merged = merge_missing_dict_values(base, update)
    assert merged["name"] == "original"
    assert merged["value"] == 100  # ruff: ignore[magic-value-comparison]


def test_merge_missing_dict_values_nested_dict() -> None:
    """Nested dicts are merged recursively."""
    base = {"config": {"mode": "auto"}}
    update = {"config": {"threshold": 50}}
    merged = merge_missing_dict_values(base, update)
    assert merged["config"]["mode"] == "auto"
    assert merged["config"]["threshold"] == 50  # ruff: ignore[magic-value-comparison]


def test_merge_missing_dict_values_deepcopy() -> None:
    """Update values are deep copied."""
    base = {}
    update = {"list": [1, 2, 3]}
    merged = merge_missing_dict_values(base, update)
    update["list"].append(4)
    assert merged["list"] == [1, 2, 3]  # not affected by mutation


# ---------------------------------------------------------------------------
# _backfill_period_is_closed
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# _normalize_backfill_status
# ---------------------------------------------------------------------------


def test_normalize_backfill_status_valid_enum() -> None:
    """Valid BackfillStatus string maps to enum."""
    assert _normalize_backfill_status("pending", closed=False) == BackfillStatus.PENDING
    assert (
        _normalize_backfill_status("retryable", closed=False)
        == BackfillStatus.RETRYABLE
    )
    # "imported" on open bucket becomes RETRYABLE per line 900-901
    assert (
        _normalize_backfill_status("imported", closed=False) == BackfillStatus.RETRYABLE
    )


def test_normalize_backfill_status_legacy_values_map_to_retryable() -> None:
    """Legacy cache values map to RETRYABLE."""
    for legacy in [
        "auth_error",
        "deferred",
        "empty_ambiguous",
        "fetched",
        "recorder_error",
        "transport_error",
        "unavailable",
    ]:
        assert (
            _normalize_backfill_status(legacy, closed=False) == BackfillStatus.RETRYABLE
        )


def test_normalize_backfill_status_unknown_value_maps_to_pending() -> None:
    """Unknown string maps to PENDING."""
    assert (
        _normalize_backfill_status("completely_unknown", closed=False)
        == BackfillStatus.PENDING
    )


def test_normalize_backfill_status_imported_on_closed_returns_imported() -> None:
    """IMPORTED on closed bucket stays IMPORTED (line 900-902)."""
    assert (
        _normalize_backfill_status("imported", closed=True) == BackfillStatus.IMPORTED
    )


def test_normalize_backfill_status_imported_on_open_returns_retryable() -> None:
    """IMPORTED on open bucket becomes RETRYABLE (line 900-901)."""
    assert (
        _normalize_backfill_status("imported", closed=False) == BackfillStatus.RETRYABLE
    )


def test_normalize_backfill_status_other_statuses_unaffected_by_closed() -> None:
    """Non-IMPORTED statuses are unaffected by closed flag."""
    assert _normalize_backfill_status("pending", closed=True) == BackfillStatus.PENDING
    assert (
        _normalize_backfill_status("retryable", closed=True) == BackfillStatus.RETRYABLE
    )


def test_normalize_backfill_status_non_string_input() -> None:
    """Non-string input (TypeError) maps to PENDING."""
    assert _normalize_backfill_status(None, closed=False) == BackfillStatus.PENDING
    assert _normalize_backfill_status(123, closed=False) == BackfillStatus.PENDING


# ---------------------------------------------------------------------------
# _is_system_busy_error
# ---------------------------------------------------------------------------


def test_is_system_busy_error_matches_code() -> None:
    """Error containing system busy code returns True."""
    err = JackeryError(f"code={_SYSTEM_BUSY_API_CODE} some message")
    assert _is_system_busy_error(err) is True


def test_is_system_busy_error_no_match_returns_false() -> None:
    """Error without system busy code returns False."""
    err = JackeryError("code=10422 some message")
    assert _is_system_busy_error(err) is False


def test_is_system_busy_error_non_jackery_error() -> None:
    """Non-JackeryError returns False."""
    err = TimeoutError("timeout")
    assert _is_system_busy_error(err) is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


@pytest.mark.asyncio()
async def test_mqtt_payload_debug_is_enqueued_without_waiting_for_disk() -> None:
    """A live MQTT frame must enqueue diagnostics instead of awaiting disk I/O."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    schedule = MagicMock()
    direct_writer = AsyncMock()
    coordinator._schedule_payload_debug_event = schedule  # ruff: ignore[private-member-access]
    coordinator._async_payload_debug_event = direct_writer  # ruff: ignore[private-member-access]
    coordinator._resolve_device_id_from_mqtt = MagicMock(return_value=None)  # ruff: ignore[private-member-access]

    # pyrefly: ignore [missing-attribute]
    raw_handler = JackerySolarVaultCoordinator.async_handle_mqtt_message.__wrapped__
    await raw_handler(coordinator, "hb/app/test", {})

    schedule.assert_called_once()
    direct_writer.assert_not_awaited()
    event = schedule.call_args.args[0]()
    assert event["kind"] == "cloud_mqtt"
    assert event["topic"] == "hb/app/test"


@pytest.mark.asyncio()
async def test_payload_debug_shutdown_flush_writes_pending_events(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Shutdown must flush queued debug diagnostics before other tasks stop."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    executor_job = AsyncMock()
    cast("Any", coordinator).hass = SimpleNamespace(
        config=SimpleNamespace(path=lambda filename: str(tmp_path / filename)),
        async_add_executor_job=executor_job,
    )
    cast("Any", coordinator).entry = SimpleNamespace(entry_id="test-entry")
    coordinator._background_tasks = {}  # ruff: ignore[private-member-access]
    coordinator._payload_debug_pending_events = deque([{"sequence": 1}])  # ruff: ignore[private-member-access]

    monkeypatch.setattr(
        coordinator_module,
        "_payload_debug_capture_enabled",
        lambda _entry: True,
    )

    await coordinator._async_flush_payload_debug_events()  # ruff: ignore[private-member-access]

    executor_job.assert_awaited_once()
    assert not coordinator._payload_debug_pending_events  # ruff: ignore[private-member-access]


@pytest.mark.asyncio()
async def test_payload_debug_drain_uses_one_executor_batch_for_pending_events(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A burst must retain all debug events without one disk job per frame."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    writer = MagicMock()
    monkeypatch.setattr(coordinator_module, "append_payload_debug_lines", writer)
    executor_job = AsyncMock(side_effect=lambda job: job())
    cast("Any", coordinator).hass = SimpleNamespace(
        config=SimpleNamespace(path=lambda filename: str(tmp_path / filename)),
        async_add_executor_job=executor_job,
    )
    cast("Any", coordinator).entry = SimpleNamespace(entry_id="test-entry")
    coordinator._payload_debug_pending_events = deque([  # ruff: ignore[private-member-access]
        {"sequence": 1},
        {"sequence": 2},
    ])

    monkeypatch.setattr(
        coordinator_module,
        "_payload_debug_capture_enabled",
        lambda _entry: True,
    )

    await coordinator._async_drain_payload_debug_events()  # ruff: ignore[private-member-access]

    executor_job.assert_awaited_once()
    writer.assert_called_once()
    path, events, unredacted = writer.call_args.args
    assert path == str(tmp_path / coordinator_module.PAYLOAD_DEBUG_LOG_FILENAME)
    assert not coordinator._payload_debug_pending_events  # ruff: ignore[private-member-access]
    assert unredacted is False
    assert [event["sequence"] for event in events] == [1, 2]
    assert all(event["entry_id"] == "test-entry" for event in events)


@pytest.mark.parametrize("unredacted", [False, True])
async def test_debug_capture_masks_credentials_and_raw_frames_without_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unredacted: bool
) -> None:
    """The actual capture boundary honors the separate unredacted option."""
    import json  # ruff: ignore[import-outside-top-level]

    from custom_components.jackery_solarvault.const import (  # ruff: ignore[import-outside-top-level]
        CONF_ENABLE_PAYLOAD_DEBUG_LOG,
        CONF_ENABLE_UNREDACTED_DEBUG,
        REDACTED_VALUE,
    )

    monkeypatch.delenv("JACKERY_DEV_MODE", raising=False)
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    cast("Any", coordinator).entry = SimpleNamespace(
        entry_id="test-entry",
        options={
            CONF_ENABLE_PAYLOAD_DEBUG_LOG: True,
            CONF_ENABLE_UNREDACTED_DEBUG: unredacted,
        },
    )
    path = tmp_path / "payload.jsonl"

    async def executor(writer: Callable[..., None], *args: Any) -> None:
        await asyncio.to_thread(writer, *args)

    cast("Any", coordinator).hass = SimpleNamespace(
        config=SimpleNamespace(path=lambda _filename: str(path)),
        async_add_executor_job=executor,
    )
    await coordinator._async_payload_debug_events([  # ruff: ignore[private-member-access]
        {
            "password": "broker-secret",
            "nested": {"token": "token-secret"},
            "raw_hex": b"broker-secret".hex(),
            "soc": 42,
        }
    ])
    event = json.loads(path.read_text())
    assert event["password"] == ("broker-secret" if unredacted else REDACTED_VALUE)
    assert event["nested"]["token"] == (
        "token-secret" if unredacted else REDACTED_VALUE
    )
    assert event["raw_hex"] == (
        b"broker-secret".hex() if unredacted else REDACTED_VALUE
    )
    assert event["soc"] == 42  # ruff: ignore[magic-value-comparison]


async def test_payload_debug_flush_failures_remain_visible(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Failure of a writer and a queued flush must not block shutdown."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    writer = asyncio.create_task(AsyncMock(side_effect=RuntimeError("writer failed"))())
    coordinator._background_tasks = {"payload_debug_write": writer}  # ruff: ignore[private-member-access]
    coordinator._payload_debug_pending_events = deque([{"sequence": 1}])  # ruff: ignore[private-member-access]
    coordinator._async_drain_payload_debug_events = AsyncMock(  # ruff: ignore[private-member-access]
        side_effect=RuntimeError("queued write failed")
    )

    assert await coordinator._async_flush_payload_debug_events() is None  # ruff: ignore[private-member-access]
    assert "writer failed" in caplog.text
    assert "queued write failed" in caplog.text


async def test_named_device_endpoint_failure_preserves_successful_peer() -> None:
    """One endpoint's unexpected exception cannot cancel another endpoint."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    error = RuntimeError("endpoint failed")
    failed = AsyncMock(side_effect=error)
    successful = AsyncMock(return_value={"power": 42})

    result = await coordinator._async_fetch_named_device_requests(  # ruff: ignore[private-member-access]
        "dev", ["failed", "successful"], [failed(), successful()]
    )

    assert result["dev", "failed"] is error
    assert result["dev", "successful"] == {"power": 42}


async def test_auto_standby_failure_preserves_previous_state() -> None:
    """Report transport failure without claiming an unconfirmed state change."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    patch = MagicMock()
    coordinator._apply_local_property_patch = patch  # ruff: ignore[private-member-access]
    publish = AsyncMock(side_effect=RuntimeError("command failed"))
    coordinator._async_publish_command_ble_first = publish  # ruff: ignore[private-member-access]

    with pytest.raises(RuntimeError, match="command failed"):
        await coordinator.async_set_auto_standby_hours("dev", 1)

    publish.assert_awaited_once()
    patch.assert_not_called()
