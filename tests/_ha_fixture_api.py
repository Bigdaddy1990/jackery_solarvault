"""Expose the Home Assistant fixture helpers used by both CI stacks."""

from importlib import import_module
from importlib.util import find_spec

_PACKAGE = (
    "pytest_homeassistant"
    if find_spec("pytest_homeassistant") is not None
    else "pytest_homeassistant_custom_component"
)
_common = import_module(f"{_PACKAGE}.common")
_recorder = import_module(f"{_PACKAGE}.components.recorder.common")

MockConfigEntry = _common.MockConfigEntry
async_fire_time_changed = _common.async_fire_time_changed
async_wait_recording_done = _recorder.async_wait_recording_done
