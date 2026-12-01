"""Passive brewing-equipment MQTT subscriber."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.grainfather.equipment_mqtt import (
    MAX_PAYLOAD_CHARS,
    MAX_TOPICS,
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
