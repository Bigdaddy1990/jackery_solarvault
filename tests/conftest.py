"""Pytest fallback helpers for source-only test runs.

Some CI checks deliberately run with ``PYTEST_DISABLE_PLUGIN_AUTOLOAD=1``.
Those runs still read ``pyproject.toml``, so the repository must register the
``asyncio_mode`` option and handle simple async unit tests without relying on
pytest-asyncio autoloading. When pytest-asyncio is explicitly loaded, it remains
responsible for async tests.

Shared fixtures for the Jackery SolarVault HA-fixture test suite.

The fixtures here are intentionally small. Heavy lifting is handled
by ``pytest-homeassistant-custom-component``; this file only
configures pytest-asyncio and provides a couple of helpers shared
across config-flow and entry-setup tests.
"""

import asyncio
from importlib.util import find_spec
import inspect
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def recorder_migration_runtime_annotation(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Expose Recorder for Python 3.14 autospec in the upstream test fixture.

    HA imports this type only under TYPE_CHECKING, while the pytest plugin
    autospecs migration._find_schema_errors and evaluates its lazy annotations.
    Bind the real class in tests; no recorder implementation is replaced.
    """
    if "async_test_recorder" not in request.fixturenames:
        return
    from sqlalchemy.orm import Session  # ruff: ignore[import-outside-top-level] - upstream fixture boundary

    from homeassistant.components.recorder import Recorder, migration  # ruff: ignore[import-outside-top-level] - only recorder tests require HA
    from homeassistant.helpers import recorder as recorder_helper  # ruff: ignore[import-outside-top-level] - upstream fixture boundary

    monkeypatch.setattr(migration, "Recorder", Recorder, raising=False)
    monkeypatch.setattr(recorder_helper, "Session", Session, raising=False)


if TYPE_CHECKING:
    from collections.abc import Generator, Mapping


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register the `asyncio_mode` ini option used for running async tests when pytest plugins are not autoloaded.

    Registers the ini option named `asyncio_mode` with a default value of `"strict"`, so source-only test runs (when `pytest-asyncio` is not auto-loaded) still expose the configuration key.
    """  # ruff: ignore[line-too-long]
    parser.addini(
        "asyncio_mode",
        "asyncio mode for plugin-free source-only tests",
        default="strict",
    )


def _pytest_asyncio_loaded(config: pytest.Config) -> bool:
    """Detect whether pytest-asyncio is active in the current pytest run.

    Parameters:
        config (pytest.Config): Pytest `Config` instance whose plugin manager will be inspected.

    Returns:
        bool: `True` if the pytest-asyncio plugin is present, `False` otherwise.
    """  # ruff: ignore[line-too-long]
    pluginmanager = config.pluginmanager
    return any(
        pluginmanager.hasplugin(name)
        for name in ("asyncio", "pytest_asyncio", "pytest_asyncio.plugin")
    )


def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run plain async unit tests when pytest-asyncio is not loaded."""
    if _pytest_asyncio_loaded(pyfuncitem.config):
        return None
    test_func = pyfuncitem.obj
    if not inspect.iscoroutinefunction(test_func):
        return None
    fixture_names = pyfuncitem._fixtureinfo.argnames  # ruff: ignore[private-member-access]
    test_args: Mapping[str, Any] = {
        name: pyfuncitem.funcargs[name] for name in fixture_names
    }
    asyncio.run(test_func(**test_args))
    return True


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request: pytest.FixtureRequest) -> None:
    """Opt in with the legacy plugin; the current plugin enables these itself."""
    if find_spec("pytest_homeassistant_custom_component") is not None:
        request.getfixturevalue("enable_custom_integrations")


@pytest.fixture()
def mock_jackery_login() -> Generator[None]:
    """Stub Jackery auth and discovery calls across the test.

    ``async_login`` normally stores a token that later discovery calls need.
    The fake keeps that side effect so tests can exercise setup without real
    cloud I/O.
    """

    async def _fake_login(api: Any) -> str:  # ruff: ignore[unused-async]
        """Set test authentication and MQTT attributes on a Jackery API instance and return the assigned token.

        Parameters:
            api: The Jackery API client instance whose internal authentication and MQTT-related attributes will be populated for testing.

        Returns:
            str: The authentication token assigned to the API instance.
        """  # ruff: ignore[line-too-long]
        api._token = "test-token"  # ruff: ignore[private-member-access]
        api._mqtt_user_id = "test-user"  # ruff: ignore[private-member-access]
        api._mqtt_seed_b64 = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # ruff: ignore[private-member-access]
        api._mqtt_mac_id = api._resolve_login_mac_id()  # ruff: ignore[private-member-access]
        return "test-token"

    with (
        patch(
            "custom_components.jackery_solarvault.client.api.JackeryApi.async_login",
            new=_fake_login,
        ),
        patch(
            "custom_components.jackery_solarvault.client.api.JackeryApi.async_get_system_list",
            return_value=[],
        ),
        patch(
            "custom_components.jackery_solarvault.client.api.JackeryApi.async_list_devices_legacy",
            return_value=[],
        ),
    ):
        yield
