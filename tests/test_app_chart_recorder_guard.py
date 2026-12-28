"""Recorder import guards for inconsistent Jackery app day charts."""

from datetime import UTC, date, datetime
from typing import Any, cast

import pytest

from custom_components.jackery_solarvault.client.daily_energy import refresh_snapshot
from custom_components.jackery_solarvault.const import (
    APP_CHART_LABELS,
    APP_CHART_SERIES_Y,
    APP_DEVICE_STAT_PV_ENERGY,
    APP_REQUEST_BEGIN_DATE,
    APP_REQUEST_END_DATE,
    APP_REQUEST_META,
    APP_SECTION_PV_STAT,
    APP_STAT_TOTAL_SOLAR_ENERGY,
    DATE_TYPE_DAY,
    FIELD_DEVICE_SN,
    PAYLOAD_DEVICE_META,
    PAYLOAD_LOCAL_DAILY_ENERGY,
    PAYLOAD_PROPERTIES,
)
from custom_components.jackery_solarvault.coordinator import (
    JackerySolarVaultCoordinator,
)

_DEVICE_ID = "dev-1"
_DAY_SECTION = f"{APP_SECTION_PV_STAT}_{DATE_TYPE_DAY}"


def test_day_chart_recorder_import_reconciles_lagging_cloud_total() -> None:
    """A local day total rescales instead of discarding the cloud curve."""
    coordinator = JackerySolarVaultCoordinator.__new__(JackerySolarVaultCoordinator)
    mutable = cast("Any", coordinator)
    today = date(2026, 8, 13)
    parent_serial = "PV-001"
    mutable._local_today = lambda: today  # ruff: ignore[private-member-access]
    mutable._device_index = {  # ruff: ignore[private-member-access]
        _DEVICE_ID: {PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: parent_serial}},
    }
    mutable._local_daily_snapshots = {  # ruff: ignore[private-member-access]
        _DEVICE_ID: refresh_snapshot(
            None,
            today=today,
            current_values={APP_DEVICE_STAT_PV_ENERGY: 1200},
            baseline_covers_full_day=True,
            owners={APP_DEVICE_STAT_PV_ENERGY: {"parent_serial": parent_serial}},
        ),
    }
    mutable.data = {
        _DEVICE_ID: {
            PAYLOAD_PROPERTIES: {APP_DEVICE_STAT_PV_ENERGY: 3262},
            PAYLOAD_LOCAL_DAILY_ENERGY: {
                APP_DEVICE_STAT_PV_ENERGY: 2062,
            },
        },
    }
    payload = {
        _DAY_SECTION: {
            APP_CHART_LABELS: ["12:00"],
            APP_CHART_SERIES_Y: [7800.0],
            APP_STAT_TOTAL_SOLAR_ENERGY: 0.65,
            "unit": "w",
            APP_REQUEST_META: {
                APP_REQUEST_BEGIN_DATE: today.isoformat(),
                APP_REQUEST_END_DATE: today.isoformat(),
            },
        },
    }

    points = coordinator._day_chart_points_for_metric(  # ruff: ignore[private-member-access]
        device_id=_DEVICE_ID,
        payload=payload,
        section_prefix=APP_SECTION_PV_STAT,
        stat_key=APP_STAT_TOTAL_SOLAR_ENERGY,
        metric_key="pv_energy",
        bucket_minutes=60,
        now=datetime(2026, 8, 13, 13, 0, tzinfo=UTC),
    )

    assert len(points) == 1
    assert points[0].value == pytest.approx(20.62)

    # A replacement parent cannot inherit the previous counter's baseline.
    mutable._device_index = {  # ruff: ignore[private-member-access]
        _DEVICE_ID: {PAYLOAD_DEVICE_META: {FIELD_DEVICE_SN: "PV-002"}},
    }
    assert (
        coordinator.local_daily_energy_kwh(_DEVICE_ID, APP_DEVICE_STAT_PV_ENERGY)
        is None
    )
