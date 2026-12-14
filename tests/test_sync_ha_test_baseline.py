"""Guard the fixture metadata contract used by the HA baseline sync."""

import pytest
from scripts import sync_ha_test_baseline as baseline


@pytest.mark.parametrize("requirement", ["homeassistant", "homeassistant==2026.12.2"])
def test_official_package_derives_matching_baseline(
    requirement: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Published and source installations resolve to the same Core release."""
    monkeypatch.setattr(baseline, "version", lambda _name: "2026.12.2")
    monkeypatch.setattr(baseline, "requires", lambda _name: [requirement])
    assert baseline.plugin_baseline() == "2026.12.2"


@pytest.mark.parametrize(
    "requirement",
    [
        "homeassistant==2026.12.1",
        "homeassistant>=2026.12.2",
        "homeassistant==2026.12.*",
    ],
)
def test_official_package_rejects_mismatched_metadata(
    requirement: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Do not generate baseline artifacts from inconsistent package metadata."""
    monkeypatch.setattr(baseline, "version", lambda _name: "2026.12.2")
    monkeypatch.setattr(baseline, "requires", lambda _name: [requirement])
    with pytest.raises(ValueError, match="Home Assistant"):
        baseline.plugin_baseline()
