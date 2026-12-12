"""Tests for uncovered paths in mqtt_push.py to increase coverage."""

import asyncio
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.jackery_solarvault.client.mqtt_push import JackeryMqttPushClient
from custom_components.jackery_solarvault.const import MQTT_TOPIC_PREFIX

if TYPE_CHECKING:
    from collections.abc import Coroutine


class TestJackeryMqttPushClient:  # ruff: ignore[too-many-public-methods]
    """Test JackeryMqttPushClient class."""

    @staticmethod
    def _background_task_mock() -> MagicMock:
        """Return an HA task factory mock that consumes scheduled coroutines."""
        task = MagicMock()
        task.done.return_value = False
        task.cancelled.return_value = False
        task.cancel.return_value = None

        def _create(
            coro: Coroutine[object, object, object], **_kwargs: object
        ) -> MagicMock:
            coro.close()
            return task

        return MagicMock(side_effect=_create)

    def _create_client(self, generation: int = 0) -> JackeryMqttPushClient:
        """Create a basic client for testing."""
        hass = MagicMock()
        hass.data = {}
        hass.async_create_background_task = self._background_task_mock()
        hass.async_create_task = self._background_task_mock()
        hass.async_add_executor_job = AsyncMock(return_value=MagicMock())
        hass.config = MagicMock()
        hass.config.path = MagicMock(return_value="/config")

        async def mock_message_callback(topic: str, data: dict) -> None:
            pass

        client = JackeryMqttPushClient(
            hass=hass,
            message_callback=mock_message_callback,
        )
        client._session_generation = generation  # ruff: ignore[private-member-access]
        return client

    def _create_client_with_tls_ca_missing(
        self, generation: int = 0
    ) -> JackeryMqttPushClient:
        """Create a client with missing TLS CA file."""
        hass = MagicMock()
        hass.data = {}
        hass.async_create_background_task = self._background_task_mock()
        hass.async_create_task = self._background_task_mock()
        hass.async_add_executor_job = AsyncMock(return_value=MagicMock())
        hass.config = MagicMock()
        hass.config.path = MagicMock(return_value="/config")

        async def mock_message_callback(topic: str, data: dict) -> None:
            pass

        client = JackeryMqttPushClient(
            hass=hass,
            message_callback=mock_message_callback,
        )
        client._session_generation = generation  # ruff: ignore[private-member-access]
        return client

    def test_creation(self) -> None:
        """Test client creation."""
        client = self._create_client()
        assert client is not None
        assert client._connected is False  # ruff: ignore[private-member-access]
        assert client._session_generation == 0  # ruff: ignore[private-member-access]

    def test_connected_property(self) -> None:
        """Test connected property."""
        client = self._create_client()
        assert client.is_connected is False

    def test_is_started_property(self) -> None:
        """Test is_started property."""
        client = self._create_client()
        assert client.is_started is False

    def test_generation_property(self) -> None:
        """Test session_generation property."""
        client = self._create_client(generation=5)
        assert client.session_generation == 5  # ruff: ignore[magic-value-comparison]

    def test_responses_correlated_property(self) -> None:
        """Test responses_correlated property."""
        client = self._create_client()
        assert client.responses_correlated == 0

    def test_responses_expired_property(self) -> None:
        """Test responses_expired property."""
        client = self._create_client()
        assert client.responses_expired == 0

    def test_diagnostics_snapshot(self) -> None:
        """Test diagnostics_snapshot method."""
        client = self._create_client()
        snapshot = client.diagnostics_snapshot()
        assert isinstance(snapshot, dict)

    def test_diagnostics(self) -> None:
        """Test diagnostics property."""
        client = self._create_client()
        snapshot = client.diagnostics
        assert isinstance(snapshot, dict)

    def test_seconds_since_last_message(self) -> None:
        """Test seconds_since_last_message property."""
        client = self._create_client()
        result = client.seconds_since_last_message
        assert result is None or isinstance(result, float)

    def test_consecutive_auth_failures(self) -> None:
        """Test consecutive_auth_failures property."""
        client = self._create_client()
        assert client.consecutive_auth_failures == 0

    @pytest.mark.asyncio()
    async def test_start_success(self) -> None:
        """Test start method success."""
        client = self._create_client()

        # Create a proper mock task that returns done=False
        mock_runner_task = MagicMock()
        mock_runner_task.done.return_value = False

        with patch(
            "custom_components.jackery_solarvault.client.mqtt_push.aiomqtt"
        ) as mock_aiomqtt:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_aiomqtt.Client.return_value = mock_client

            mock_client.subscribe = AsyncMock()
            # messages needs to be an async iterator

            async def mock_messages():  # ruff: ignore[unused-async]  # ruff: ignore[missing-return-annotation-for-private-function]
                return
                yield  # pragma: no cover

            mock_client.messages = mock_messages()

            def _create_task(
                coro: Coroutine[object, object, object], **_kwargs: object
            ) -> MagicMock:
                coro.close()
                return mock_runner_task

            # Mock the background task creation to return our mock task
            with patch.object(  # ruff: ignore[multiple-with-statements]
                client._hass,  # ruff: ignore[private-member-access]
                "async_create_background_task",
                side_effect=_create_task,  # noqa: E501, RUF100, RUF105, SLF001
            ):
                # Mock the SSL context creation
                with patch.object(
                    client, "_build_ssl_context_blocking", return_value=MagicMock()
                ):
                    await client.async_start(
                        client_id="test_client",
                        username="test_user",
                        password="test_pass",
                        user_id="test_user_id",
                    )

            # The runner task should be started
            assert client.is_started is True
            # Verify the fingerprint was set
            assert client._fingerprint is not None  # ruff: ignore[private-member-access]
            assert client._connect_attempts == 1  # ruff: ignore[private-member-access]

    @pytest.mark.asyncio()
    async def test_stop(self) -> None:
        """Test stop method."""
        client = self._create_client()
        client._connected = True  # ruff: ignore[private-member-access]
        client._client = AsyncMock()  # ruff: ignore[private-member-access]

        await client.async_stop()
        assert client.is_connected is False

    def test_handle_message_valid(self) -> None:
        """Test _handle_message with valid message."""
        client = self._create_client(generation=0)
        client._message_callback = AsyncMock()  # ruff: ignore[private-member-access]

        # _handle_message signature: (topic, payload, generation=None, runner_task=None)
        # It schedules the callback but doesn't return a coroutine
        client._handle_message(  # ruff: ignore[private-member-access]
            "jackery/device/123/status",
            b'{"generation": 0, "data": {"soc": 80}}',
            generation=0,
            runner_task=None,
        )
        # The callback is scheduled as a background task, not awaited directly
        # Just verify the message was processed (messages_seen incremented)
        assert client._messages_seen == 1  # ruff: ignore[private-member-access]

    def test_handle_message_wrong_generation(self) -> None:
        """Test _handle_message with wrong generation."""
        client = self._create_client(generation=1)
        client._message_callback = AsyncMock()  # ruff: ignore[private-member-access]

        client._handle_message(  # ruff: ignore[private-member-access]
            "jackery/device/123/status",
            b'{"generation": 0, "data": {"soc": 80}}',
            generation=0,
            runner_task=None,
        )
        # Message should be ignored due to wrong generation
        assert client._messages_seen == 0  # ruff: ignore[private-member-access]

    @pytest.mark.asyncio()
    async def test_handle_message_no_body_field_fallback(  # ruff: ignore[unused-self]
        self,
        hass,  # ruff: ignore[unannotated-parameter]
    ) -> None:
        """Test _handle_message without body field (falls back to data)."""
        callback = AsyncMock()
        client = JackeryMqttPushClient(hass, callback)
        client._session_generation = 0  # ruff: ignore[private-member-access]

        client._handle_message(  # ruff: ignore[private-member-access]
            "jackery/device/123/status",
            b'{"generation": 0, "data": {"soc": 80}}',
            generation=0,
            runner_task=None,
        )
        await client.async_wait_message_queue_idle()
        assert client._messages_seen == 1  # ruff: ignore[private-member-access]
        callback.assert_awaited_once()
        callback_call = callback.await_args
        assert callback_call is not None
        assert callback_call.args[1]["body"] == {"soc": 80}

    @pytest.mark.asyncio()
    async def test_handle_message_invalid_json(self, hass) -> None:  # ruff: ignore[unused-self, unannotated-parameter]
        """Invalid JSON is preserved for the shared sink and debug capture."""
        callback = AsyncMock()
        client = JackeryMqttPushClient(hass, callback)

        client._handle_message(  # ruff: ignore[private-member-access]
            "jackery/device/123/status",
            b"invalid json",
        )
        await client.async_wait_message_queue_idle()
        assert client._messages_seen == 1  # ruff: ignore[private-member-access]
        assert client._messages_dropped == 0  # ruff: ignore[private-member-access]
        assert callback.await_args is not None
        assert callback.await_args.args[1]["raw_hex"] == b"invalid json".hex()

    @pytest.mark.asyncio()
    async def test_schedule_coroutine(self) -> None:
        """Test _schedule_coroutine method."""
        client = self._create_client()
        scheduled: list[asyncio.Task[Any]] = []

        def _create_task(
            coro: Coroutine[Any, Any, Any], **_kwargs: object
        ) -> asyncio.Task[Any]:
            task = asyncio.create_task(coro)
            scheduled.append(task)
            return task

        async def dummy_coro() -> str:  # ruff: ignore[unused-async]
            return "done"

        vars(vars(client)["_hass"])["async_create_background_task"] = _create_task
        # _schedule_coroutine takes a coroutine factory, label, generation, runner_task, tracked_tasks  # ruff: ignore[line-too-long]
        # It schedules the coroutine but returns None (task is tracked internally)
        client._schedule_coroutine(dummy_coro, "test")  # ruff: ignore[private-member-access]
        await asyncio.gather(*scheduled)
        # Verify it doesn't raise an error
        assert True

    @pytest.mark.asyncio()
    async def test_publish(self) -> None:
        """Publish compact Unicode JSON using the real runtime serializer."""
        client = self._create_client()
        client._connected = True  # ruff: ignore[private-member-access]
        client._client = AsyncMock()  # ruff: ignore[private-member-access]

        await client.async_publish_json("test/topic", {"key": "Lädt"})
        client._client.publish.assert_awaited_once_with(  # ruff: ignore[private-member-access]
            "test/topic", '{"key":"Lädt"}', qos=0, retain=False
        )

    @pytest.mark.asyncio()
    async def test_publish_not_connected(self) -> None:
        """Test publish when not connected."""
        client = self._create_client()
        client._connected = False  # ruff: ignore[private-member-access]

        with pytest.raises(Exception):  # ruff: ignore[assert-raises-exception-or-base-exception]  # ruff: ignore[pytest-raises-too-broad]
            await client.async_publish_json("test/topic", {"key": "value"})

    def test_credential_fingerprint(self) -> None:  # ruff: ignore[unused-self]
        """Test _credential_fingerprint static method."""
        fp1 = JackeryMqttPushClient._credential_fingerprint("client1", "user1", "pass1")  # ruff: ignore[private-member-access]
        fp2 = JackeryMqttPushClient._credential_fingerprint("client1", "user1", "pass1")  # ruff: ignore[private-member-access]
        fp3 = JackeryMqttPushClient._credential_fingerprint("client2", "user1", "pass1")  # ruff: ignore[private-member-access]
        assert fp1 == fp2
        assert fp1 != fp3
        assert len(fp1) == 64  # SHA-256 hex  # ruff: ignore[magic-value-comparison]

    def test_extract_mqtt_code(self) -> None:  # ruff: ignore[unused-self]
        """Test _extract_mqtt_code static method."""

        # Create mock error with rc attribute
        class MockError:
            rc = 5

        err = MockError()
        code = JackeryMqttPushClient._extract_mqtt_code(err)  # ruff: ignore[private-member-access]
        assert code == 5  # ruff: ignore[magic-value-comparison]

        # Test with rc.value
        class MockError2:
            class RC:
                value = 135

            rc = RC()

        err2 = MockError2()
        code2 = JackeryMqttPushClient._extract_mqtt_code(err2)  # ruff: ignore[private-member-access]
        assert code2 == 135  # ruff: ignore[magic-value-comparison]

    def test_is_connect_auth_failure_rc(self) -> None:  # ruff: ignore[unused-self]
        """Test _is_connect_auth_failure_rc static method."""
        # Auth failure codes: 4, 5, 134, 135
        assert JackeryMqttPushClient._is_connect_auth_failure_rc(4) is True  # ruff: ignore[private-member-access]
        assert JackeryMqttPushClient._is_connect_auth_failure_rc(5) is True  # ruff: ignore[private-member-access]
        assert JackeryMqttPushClient._is_connect_auth_failure_rc(134) is True  # ruff: ignore[private-member-access]
        assert JackeryMqttPushClient._is_connect_auth_failure_rc(135) is True  # ruff: ignore[private-member-access]
        assert JackeryMqttPushClient._is_connect_auth_failure_rc(0) is False  # ruff: ignore[private-member-access]
        assert JackeryMqttPushClient._is_connect_auth_failure_rc(1) is False  # ruff: ignore[private-member-access]

    def test_is_connect_failure_error(self) -> None:  # ruff: ignore[unused-self]
        """Test _is_connect_failure_error static method."""
        assert (
            JackeryMqttPushClient._is_connect_failure_error("connect rc=5 (auth)")  # ruff: ignore[private-member-access]
            is True
        )
        assert (
            JackeryMqttPushClient._is_connect_failure_error("connect failed: timeout")  # ruff: ignore[private-member-access]
            is True
        )
        assert (
            JackeryMqttPushClient._is_connect_failure_error("disconnect: error")  # ruff: ignore[private-member-access]
            is False
        )  # noqa: E501, RUF100, RUF105, SLF001
        assert JackeryMqttPushClient._is_connect_failure_error(None) is False  # ruff: ignore[private-member-access]
        assert JackeryMqttPushClient._is_connect_failure_error("") is False  # ruff: ignore[private-member-access]

    def test_redact_topic(self) -> None:  # ruff: ignore[unused-self]
        """Test _redact_topic static method."""
        topic = f"{MQTT_TOPIC_PREFIX}/user123/status"
        redacted = JackeryMqttPushClient._redact_topic(topic)  # ruff: ignore[private-member-access]
        assert redacted is not None
        assert redacted == topic

        # Non-matching topic
        topic2 = "other/prefix/user123/status"
        redacted2 = JackeryMqttPushClient._redact_topic(topic2)  # ruff: ignore[private-member-access]
        assert redacted2 is not None
        assert redacted2 == topic2

        # None
        assert JackeryMqttPushClient._redact_topic(None) is None  # ruff: ignore[private-member-access]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
