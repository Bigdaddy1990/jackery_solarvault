"""Regression: cloud-MQTT dispatches every inbound frame with no drop cap.

The previous ``_MAX_PENDING_MESSAGE_TASKS`` backlog cap silently dropped valid
inbound frames once 32 handler tasks were in flight, losing the less-frequent
``QueryCombineData`` (CT) and ``QuerySubDeviceGroupProperty`` (sub-battery)
replies so those fields stayed empty. A burst of inbound frames must now
dispatch every one; ``messages_dropped`` stays at 0.
"""

import json
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from custom_components.jackery_solarvault.client.mqtt_push import JackeryMqttPushClient

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

# Comfortably past the retired 32-task cap so the old code would have dropped
# every frame beyond the 32nd.
_BURST = 50


async def test_message_burst_past_old_cap_dispatches_every_frame(
    hass: HomeAssistant,
) -> None:
    """A synchronous burst of >40 valid frames dispatches all of them, drops none."""
    callback = AsyncMock()
    client = JackeryMqttPushClient(hass, message_callback=callback)

    # Queue the entire burst before yielding to the background consumer.
    try:
        for index in range(_BURST):
            client._handle_message(  # ruff: ignore[private-member-access]
                "device/property", json.dumps({"body": {"seq": index}})
            )

        snapshot = client.diagnostics_snapshot()
        assert snapshot["messages_seen"] == _BURST
        assert snapshot["messages_dropped"] == 0
    finally:
        await client.async_wait_message_queue_idle()

    assert callback.await_count == _BURST
    sequences = [call.args[1]["body"]["seq"] for call in callback.await_args_list]
    assert sequences == list(range(_BURST))
