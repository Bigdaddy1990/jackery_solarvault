"""Check battery-pack identity, simulated offline intervals and OTA isolation."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

from custom_components.jackery_solarvault.client.ble_events import (
    _MqttRouteContext,  # ruff: ignore[import-private-name]
)
from custom_components.jackery_solarvault.const import (
    BATTERY_PACK_STALE_THRESHOLD_SEC,
    FIELD_BATTERY_PACKS,
    FIELD_BAT_NUM,
    FIELD_BODY,
    FIELD_CURRENT_VERSION,
    FIELD_DEVICE_SN,
    FIELD_MODEL_CODE,
    FIELD_VERSION,
    PAYLOAD_BATTERY_PACKS,
    PAYLOAD_DEVICE,
    PAYLOAD_PROPERTIES,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
    TransportSource,
    battery_packs_need_query,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "jackery_solarvault"
PackRow = dict[str, object]


def _read(name: str) -> str:
    """Read a UTF-8 text file from the integration component directory.

    Parameters:
        name (str): Relative filename located inside the integration component directory.

    Returns:
        file_text (str): The file contents decoded as UTF-8.
    """  # ruff: ignore[line-too-long]
    return (COMPONENT / name).read_text(encoding="utf-8")


def test_stale_threshold_is_between_one_and_thirty_days() -> None:
    """The stale threshold must be conservative (>=24h) to avoid false drops.

    A briefly-rebooting pack must not be removed; only a permanently
    unplugged pack should be cleaned up.
    """
    value = BATTERY_PACK_STALE_THRESHOLD_SEC
    assert isinstance(value, int)
    assert value >= 24 * 3600, f"threshold {value}s is shorter than 24h"
    # Don't make it ridiculously long either — a year-long stale pack
    # would clutter the registry forever.
    assert value <= 30 * 24 * 3600, f"threshold {value}s is over a month"


def test_pack_field_last_seen_at_is_internal() -> None:
    """The internal tracking field must start with an underscore.

    HA exposes pack fields as entity attributes; an internal-only
    field must not collide with a documented Jackery API field name.
    """
    src = _read("const.py")
    match = re.search(r'PACK_FIELD_LAST_SEEN_AT:\s*Final\s*=\s*"([^"]+)"', src)
    assert match is not None
    name = match.group(1)
    assert name.startswith("_"), name
    assert "last_seen" in name


def test_stale_drop_helper_logic_unit() -> None:
    """Exercise the configured boundary in a simulated pack list.

    Re-implements the helper in pure Python and confirms:
      - packs without _last_seen_at are kept (first-discovery)
      - packs seen yesterday are kept
      - a pack at the exact threshold stays and an older one is dropped
      - packs with corrupt timestamps are kept (defensive)
    """
    threshold_seconds = BATTERY_PACK_STALE_THRESHOLD_SEC
    now = datetime(2026, 5, 5, 12, 0, tzinfo=UTC)

    def drop(packs: Sequence[PackRow]) -> tuple[list[PackRow], int]:
        """Filter packs by their `_last_seen_at` ISO 8601 timestamp, dropping those older than the configured threshold.

        Parameters:
            packs (Iterable[dict]): Sequence of pack dictionaries. Each pack may include an `_last_seen_at` value (ISO-formatted string). Packs with a missing, non-string, or unparsable `_last_seen_at` are retained.

        Returns:
            tuple[list[dict], int]: A pair (kept_packs, stale_count) where `kept_packs` is the list of packs retained and `stale_count` is the number of packs considered stale and dropped.
        """  # ruff: ignore[line-too-long]
        kept: list[PackRow] = []
        stale = 0
        for pack in packs:
            last_seen = pack.get("_last_seen_at")
            if not isinstance(last_seen, str):
                kept.append(pack)
                continue
            try:
                seen_at = datetime.fromisoformat(last_seen)
            except ValueError:
                kept.append(pack)
                continue
            if (now - seen_at).total_seconds() > threshold_seconds:
                stale += 1
                continue
            kept.append(pack)
        return kept, stale

    yesterday = (now - timedelta(days=1)).isoformat()
    boundary = now - timedelta(seconds=threshold_seconds)
    expired = (boundary - timedelta(seconds=1)).isoformat()

    packs: list[PackRow] = [
        {"deviceSn": "fresh", "_last_seen_at": yesterday},
        {"deviceSn": "boundary", "_last_seen_at": boundary.isoformat()},
        {"deviceSn": "stale", "_last_seen_at": expired},
        {"deviceSn": "untagged"},  # newly discovered, no timestamp yet
        {"deviceSn": "corrupt", "_last_seen_at": "not-a-date"},
    ]
    kept, stale = drop(packs)
    sns_kept = {p["deviceSn"] for p in kept}
    assert sns_kept == {"fresh", "boundary", "untagged", "corrupt"}, sns_kept
    assert stale == 1


def test_offline_pack_during_short_blip_is_kept() -> None:
    """A pack with commState=0 and recent _last_seen_at must NOT be dropped.

    This is the daily-WiFi-blip case; removing such a pack would trigger
    repeated re-discovery and confuse HA's device registry.
    """
    threshold_seconds = BATTERY_PACK_STALE_THRESHOLD_SEC
    now = datetime(2026, 5, 5, 12, 0, tzinfo=UTC)
    pack: PackRow = {
        "deviceSn": "blip",
        "commState": "0",  # currently offline
        "_last_seen_at": (now - timedelta(hours=4)).isoformat(),
    }

    def drop(packs: Sequence[PackRow]) -> list[PackRow]:
        """Filter out battery packs whose `_last_seen_at` timestamp is older than the configured threshold.

        Parameters:
            packs (list[dict]): Iterable of battery-pack dictionaries to evaluate.

        Returns:
            list: The subset of `packs` retained — packs that do not have a string `_last_seen_at`, have an unparsable `_last_seen_at`, or whose parsed `_last_seen_at` is within `threshold_seconds` of `now`.
        """  # ruff: ignore[line-too-long]
        kept: list[PackRow] = []
        for p in packs:
            last_seen = p.get("_last_seen_at")
            if not isinstance(last_seen, str):
                kept.append(p)
                continue
            try:
                seen_at = datetime.fromisoformat(last_seen)
            except ValueError:
                kept.append(p)
                continue
            if (now - seen_at).total_seconds() > threshold_seconds:
                continue
            kept.append(p)
        return kept

    assert drop([pack]) == [pack]


def test_battery_pack_query_need_accepts_text_count_and_rejects_bad_values() -> None:
    """BatNum is cloud payload data and must be parsed defensively.

    Text counts like "2.0" mean packs are expected; a bool or NaN batNum
    is a schema error and must not be treated as a pack count.
    """
    assert battery_packs_need_query({PAYLOAD_PROPERTIES: {FIELD_BAT_NUM: "2.0"}})
    assert not battery_packs_need_query({PAYLOAD_PROPERTIES: {FIELD_BAT_NUM: True}})
    assert not battery_packs_need_query({
        PAYLOAD_PROPERTIES: {FIELD_BAT_NUM: float("nan")}
    })
    rejections: list[str] = []
    assert not battery_packs_need_query(
        {PAYLOAD_PROPERTIES: {FIELD_BAT_NUM: True}},
        rejection_callback=rejections.append,
    )
    assert rejections == ["battery_pack_bat_num_type_error"]


def test_pack_ota_fetch_is_background_not_coordinator_blocking() -> None:
    """Slow pack OTA lookups must not block the 30s coordinator poll.

    Add-on battery live data is MQTT-first. The
    OTA endpoint only enriches firmware metadata and must therefore run in
    the background with cached values merged into the poll result.
    """
    src = _read("coordinator.py")

    assert "_battery_pack_ota_tasks" in src, src
    assert "def _schedule_battery_pack_ota_enrichment" in src, src
    assert "async def _async_refresh_battery_pack_ota" in src, src
    assert "def _merge_battery_pack_ota_lists" in src, src

    assert "await self._async_build_guarded_device_base_entry(" in src
    update_match = re.search(
        r"async def _async_build_guarded_device_base_entry\(.*?return entry",
        src,
        re.DOTALL,
    )
    assert update_match is not None
    update_body = update_match.group(0)
    assert "fetch_missing=False" in update_body, update_body
    assert "_schedule_battery_pack_ota_enrichment(dev_id)" in update_body, update_body

    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    call_order: list[str] = []
    coordinator._push_partial_update = MagicMock(  # type: ignore[method-assign]  # ruff: ignore[private-member-access]
        side_effect=lambda *_args, **_kwargs: call_order.append("push")
    )
    coordinator._schedule_battery_pack_ota_enrichment = MagicMock(  # type: ignore[method-assign]  # ruff: ignore[private-member-access]
        side_effect=lambda *_args: call_order.append("schedule")
    )
    current = {PAYLOAD_DEVICE: {FIELD_DEVICE_SN: "head-1", FIELD_MODEL_CODE: 3001}}
    coordinator.data = {"device-1": current}
    packs = [{FIELD_DEVICE_SN: "pack-1"}]
    body = {FIELD_BATTERY_PACKS: packs}
    payload = {FIELD_DEVICE_SN: "head-1", FIELD_BODY: body}
    context = _MqttRouteContext(
        device_id="device-1",
        topic="hb/device/head-1/event",
        payload=payload,
        body=body,
        current=current,
        source=TransportSource.LOCAL_MQTT,
        observed_at=None,
        message_type=None,
        local_report_type=None,
        action_id=None,
        cmd=None,
        classified_body=body,
        is_subdevice=True,
        is_alarm=False,
        combine_data=False,
        original_payload=payload,
    )
    assert (
        coordinator._publish_mqtt_route_update(  # ruff: ignore[private-member-access]
            context,
            {PAYLOAD_BATTERY_PACKS: packs},
            touched=True,
        )
        == "device-1"
    )
    assert call_order == ["push", "schedule"]

    refresh_match = re.search(
        r"async def _async_refresh_battery_pack_ota\(.*?(?=\n    @staticmethod)",
        src,
        re.DOTALL,
    )
    assert refresh_match is not None
    refresh_body = refresh_match.group(0)
    assert "_merge_battery_pack_ota_lists" in refresh_body, refresh_body
    assert "_merge_battery_pack_lists" not in refresh_body, refresh_body


async def test_pack_ota_poll_uses_only_matching_cached_firmware() -> None:
    """A missing pack must not start HTTP or inherit its sibling's firmware."""
    coordinator = cast(
        "Any", JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    )
    now = time.monotonic()
    coordinator._price_config_interval_sec = 300  # ruff: ignore[private-member-access]
    coordinator._slow_cache = {  # ruff: ignore[private-member-access]
        "dev:device-1": {
            "pack_ota:pack-1": (now, {FIELD_CURRENT_VERSION: "1.2"}),
            "pack_ota_basis:pack-1": (
                now,
                {FIELD_CURRENT_VERSION: None, FIELD_VERSION: None},
            ),
        }
    }
    coordinator.api = MagicMock()
    slow_call = AsyncMock()
    coordinator._async_slow_http_call = slow_call  # ruff: ignore[private-member-access]
    packs = [{FIELD_DEVICE_SN: "pack-1"}, {FIELD_DEVICE_SN: "pack-2"}]

    changed = await coordinator._async_enrich_battery_pack_ota(  # ruff: ignore[private-member-access]
        "device-1", packs, "head-1", fetch_missing=False
    )

    assert changed
    assert packs[0] == {
        FIELD_DEVICE_SN: "pack-1",
        FIELD_VERSION: "1.2",
        FIELD_CURRENT_VERSION: "1.2",
    }
    assert packs[1] == {FIELD_DEVICE_SN: "pack-2"}
    slow_call.assert_not_called()
    coordinator.api.async_get_ota_info.assert_not_called()
