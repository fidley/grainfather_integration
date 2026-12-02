"""Passive brewing-equipment MQTT subscriber."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.grainfather.equipment_mqtt import (
    MAX_PAYLOAD_CHARS,
    MAX_TOPICS,
    OFFLINE_AFTER_SECONDS,
    GrainfatherRawMqttSubscriber,
    decode_payload,
)
from custom_components.grainfather.esp_mqtt import _encode_utf8

CHIP = "230036000f47313130333031"


class _Writer:
    def __init__(self) -> None:
        self.written: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.written.append(data)

    async def drain(self) -> None:
        return None


def _subscriber(messages=None) -> GrainfatherRawMqttSubscriber:
    return GrainfatherRawMqttSubscriber(
        user_id=118197,
        chip_id=CHIP,
        on_update=lambda: None,
        on_message=(lambda topic, payload: messages.append((topic, payload)))
        if messages is not None
        else None,
    )


async def test_publish_is_recorded_and_only_acknowledged() -> None:
    messages: list = []
    subscriber = _subscriber(messages)
    writer = _Writer()
    body = (
        _encode_utf8(f"devices/{CHIP}/events")
        + (7).to_bytes(2, "big")
        + json.dumps({"data": {"temp": 66.5}}).encode()
    )

    await subscriber._handle_packet(writer, 3, 0b0010, body)  # QoS 1 PUBLISH

    # The only outbound bytes are the protocol PUBACK: nothing is published.
    assert writer.written == [b"\x40\x02\x00\x07"]
    state = subscriber.state
    assert state.last_topic == "events"
    assert state.message_count == 1
    assert state.messages["events"]["payload"] == {"data": {"temp": 66.5}}
    assert messages == [("events", {"data": {"temp": 66.5}})]
    assert state.messages["events"]["qos"] == 1
    assert state.messages["events"]["retain"] is False


async def test_command_on_fallback_broker_returns_to_primary() -> None:
    subscriber = _subscriber()
    writer = _Writer()
    writer.close = lambda: None
    subscriber._writer = writer
    subscriber.state.subscribed = True
    subscriber.state.broker = "mqtt2.grainfather.com:8883/tls"
    subscriber._endpoint_index = 1

    with pytest.raises(ConnectionError, match="fallback broker"):
        await subscriber.async_send_command("timer_cancel")
    assert writer.written == []
    assert subscriber._want_primary is True

    subscriber._endpoint_index = 0
    assert await subscriber.async_send_command("timer_cancel") == "Wstop"


async def test_command_echo_shows_sender_and_raw_bytes() -> None:
    subscriber = _subscriber()
    writer = _Writer()
    subscriber._writer = writer
    subscriber.state.subscribed = True
    topic = f"devices/{CHIP}/command"

    # The app's command, e.g. "VT60" (QoS 0, not retained).
    subscriber.record(topic, b"VT60", qos=0, retain=False)
    app = subscriber.state.messages["command"]
    assert app["from_home_assistant"] is False
    assert app["raw"] == b"VT60".hex()

    await subscriber.async_send_command("set_timer", 60)
    subscriber.record(topic, b"VT60", qos=0, retain=False)
    assert subscriber.state.messages["command"]["from_home_assistant"] is True


def test_payloads_and_topics_are_bounded() -> None:
    assert decode_payload(b"online") == "online"
    long_text = decode_payload(b"x" * (MAX_PAYLOAD_CHARS * 2))
    assert len(long_text) == MAX_PAYLOAD_CHARS + 1

    subscriber = _subscriber()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    for index in range(MAX_TOPICS + 2):
        subscriber.record(
            f"devices/{CHIP}/topic{index}",
            b"1",
            received_at=start + timedelta(seconds=index),
        )
    assert len(subscriber.state.messages) == MAX_TOPICS
    assert "topic0" not in subscriber.state.messages
    assert subscriber.state.last_topic == f"topic{MAX_TOPICS + 1}"


async def test_send_command_publishes_only_built_commands() -> None:
    subscriber = _subscriber()
    with pytest.raises(ConnectionError):
        await subscriber.async_send_command("pump_on")

    writer = _Writer()
    subscriber._writer = writer
    subscriber.state.subscribed = True
    with pytest.raises(ValueError):
        await subscriber.async_send_command("start_recipe", "1448261")
    assert writer.written == []

    sent = await subscriber.async_send_command("set_target_temperature", 66.5)

    topic = f"devices/{CHIP}/command".encode()
    body = len(topic).to_bytes(2, "big") + topic + b"T66.50"
    assert sent == "T66.50"
    assert writer.written == [b"\x30" + bytes([len(body)]) + body]
    assert subscriber.state.sent_command == "T66.50"
    assert subscriber.state.sent_command_count == 1


def _event(at: datetime) -> bytes:
    return json.dumps({"data": {"t": 20.0, "tN": int(at.timestamp() * 1000)}}).encode()


def test_controller_offline_by_status_or_silence() -> None:
    now = datetime.now(UTC)
    subscriber = _subscriber()
    state = subscriber.state
    state.subscribed = True
    state.subscribed_at = now
    assert state.online(now) is None  # Waiting for the first event.

    # A retained event from before the controller was switched off is stale.
    old = now - timedelta(seconds=OFFLINE_AFTER_SECONDS + 60)
    subscriber.record(f"devices/{CHIP}/events", _event(old), received_at=now)
    assert state.last_event is not None
    assert state.online(now) is False

    subscriber.record(f"devices/{CHIP}/events", _event(now), received_at=now)
    assert state.online(now) is True
    later = now + timedelta(seconds=OFFLINE_AFTER_SECONDS + 1)
    assert state.online(later) is False

    subscriber.record(f"devices/{CHIP}/status", b"false", received_at=now)
    assert state.online(now) is False
    newer = now + timedelta(seconds=5)
    subscriber.record(f"devices/{CHIP}/events", _event(newer), received_at=newer)
    assert state.online(newer) is True


async def test_send_command_refused_while_offline() -> None:
    subscriber = _subscriber()
    writer = _Writer()
    subscriber._writer = writer
    subscriber.state.subscribed = True
    subscriber.record(f"devices/{CHIP}/status", b"false")

    with pytest.raises(ConnectionError, match="offline"):
        await subscriber.async_send_command("pump_on")
    assert writer.written == []
