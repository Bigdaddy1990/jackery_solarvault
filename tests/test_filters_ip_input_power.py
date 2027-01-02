"""Regression: portable Explorer input power must survive property sanitizing.

``ip`` is also the third-party MQTT broker-address key, which is excluded from
the main-device properties. On portable Explorer models a numeric ``ip`` is the
live input power in watts and must reach the ``input_power_portable`` sensor.
"""

from typing import Final

from custom_components.jackery_solarvault.filters import sanitize_main_properties

INPUT_POWER_W: Final = 100
INPUT_POWER_TEXT: Final = "100"
IDLE_POWER_W: Final = 0
BROKER_ADDRESS: Final = "192.168.1.100"


def test_numeric_ip_input_power_is_kept() -> None:
    """Keep a numeric Explorer input power next to the other live fields."""
    props = {"rb": 39, "ip": INPUT_POWER_W, "op": 0, "acip": 0, "cip": 0}
    clean = sanitize_main_properties(props)
    assert clean["ip"] == INPUT_POWER_W


def test_numeric_string_ip_is_kept() -> None:
    """Keep a numeric string input power as received."""
    assert sanitize_main_properties({"ip": INPUT_POWER_TEXT})["ip"] == INPUT_POWER_TEXT


def test_zero_ip_input_power_is_kept() -> None:
    """Keep 0 W so the sensor reports idle instead of falling back."""
    assert sanitize_main_properties({"ip": IDLE_POWER_W})["ip"] == IDLE_POWER_W


def test_broker_address_ip_is_still_removed() -> None:
    """Drop a third-party MQTT broker address from main-device properties."""
    assert "ip" not in sanitize_main_properties({"ip": BROKER_ADDRESS, "rb": 50})


def test_bool_ip_is_removed() -> None:
    """Drop a boolean ``ip`` value; it is never an input power."""
    assert "ip" not in sanitize_main_properties({"ip": True})
