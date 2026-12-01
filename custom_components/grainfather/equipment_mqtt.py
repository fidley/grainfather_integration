"""Passive, read-only MQTT subscriber for Grainfather brewing equipment (G40).

Unlike the GF30 subscriber this client never publishes: no telemetry keepalive
and no commands. It subscribes to ``devices/<chip_id>/#`` and keeps the latest
raw payload per topic so it can be inspected in Home Assistant.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from homeassistant.util.ssl import client_context

from .esp_mqtt import (
    DEFAULT_MQTT_ENDPOINTS,
    GrainfatherMqttEndpoint,
    _build_connect_packet,
    _build_subscribe_packet,
    _parse_publish_packet,
    _parse_suback_packet,
    _read_packet,
)
from .esp_runtime import device_topic, mqtt_credentials

_LOGGER = logging.getLogger(__name__)

_KEEPALIVE_SECONDS = 60
_IDLE_BEFORE_PING_SECONDS = 45
_PING_TIMEOUT_SECONDS = 15
_RECONNECT_DELAY_SECONDS = 30
# Keep HA state attributes well below the recorder's 16 KiB limit.
MAX_PAYLOAD_CHARS = 1500
MAX_TOPICS = 8


@dataclass(slots=True)
class GrainfatherRawMqttState:
    """What the passive subscriber has observed for one chip."""

    chip_id: str
    connected: bool = False
    subscribed: bool = False
    broker: str | None = None
    last_error: str | None = None
    last_topic: str | None = None
    last_message_at: datetime | None = None
    message_count: int = 0
    messages: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def status(self) -> str:
        if self.subscribed:
            return "subscribed"
        if self.connected:
            return "connected"
        if self.last_error:
            return "error"
        return "connecting"


def decode_payload(payload: bytes) -> Any:
    """Return JSON when possible, otherwise text, truncated for HA state."""
    text = payload.decode("utf-8", errors="replace")
    try:
        value = json.loads(text)
    except ValueError:
        value = text
    if len(json.dumps(value, ensure_ascii=False, default=str)) <= MAX_PAYLOAD_CHARS:
        return value
    return text[:MAX_PAYLOAD_CHARS] + "…"


class GrainfatherRawMqttSubscriber:
    """Subscribe to one chip's topics and record every message, read-only."""

    def __init__(
        self,
        *,
        user_id: str | int,
        chip_id: str,
        on_update: Callable[[], None],
        on_message: Callable[[str, Any], None] | None = None,
        endpoints: tuple[GrainfatherMqttEndpoint, ...] = DEFAULT_MQTT_ENDPOINTS,
    ) -> None:
        self._username, self._password = mqtt_credentials(user_id)
        # MQTT topics are case-sensitive: keep the exact ID from the API.
        self._chip_id = chip_id.strip()
        self._topic = f"{device_topic(self._chip_id)}#"
        self._on_update = on_update
        self._on_message = on_message
        self._endpoints = endpoints
        self._client_id = f"ha-gf-ro-{secrets.token_hex(4)}"
        self._task: asyncio.Task[None] | None = None
        self.state = GrainfatherRawMqttState(chip_id=self._chip_id)

    @property
    def chip_id(self) -> str:
        return self._chip_id

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(
                self._run(), name=f"grainfather-raw-mqtt-{self._chip_id}"
            )

    async def async_stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        self.state.connected = False
        self.state.subscribed = False

    async def _run(self) -> None:
        while True:
            for endpoint in self._endpoints:
                try:
                    await self._connect_and_listen(endpoint)
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # noqa: BLE001 - reconnect boundary
                    self.state.last_error = f"{endpoint.label}: {err}"
                    _LOGGER.debug("Grainfather raw MQTT failed: %s", err)
                finally:
                    self.state.connected = False
                    self.state.subscribed = False
                    self._on_update()
            await asyncio.sleep(_RECONNECT_DELAY_SECONDS)

    async def _connect_and_listen(self, endpoint: GrainfatherMqttEndpoint) -> None:
        ssl_context = client_context() if endpoint.use_tls else None
        async with asyncio.timeout(12):
            reader, writer = await asyncio.open_connection(
                endpoint.hostname,
                endpoint.port,
                ssl=ssl_context,
                server_hostname=endpoint.hostname if endpoint.use_tls else None,
            )
        try:
            writer.write(
                _build_connect_packet(
                    client_id=self._client_id,
                    username=self._username,
                    password=self._password,
                    keepalive=_KEEPALIVE_SECONDS,
                )
            )
            await writer.drain()
            packet_type, _flags, body = await asyncio.wait_for(
                _read_packet(reader), timeout=12
            )
            if packet_type != 2 or len(body) < 2 or body[1] != 0:
                raise ConnectionError("MQTT CONNACK rejected")
            self.state.connected = True
            self.state.broker = endpoint.label
            self._on_update()

            writer.write(_build_subscribe_packet(1, (self._topic,)))
            await writer.drain()
            packet_type, _flags, body = await asyncio.wait_for(
                _read_packet(reader), timeout=12
            )
            if packet_type != 9:
                raise ConnectionError("Broker did not return MQTT SUBACK")
            _packet_id, codes = _parse_suback_packet(body)
            if 0x80 in codes:
                raise ConnectionError(f"MQTT subscription rejected: {codes}")
            self.state.subscribed = True
            self.state.last_error = None
            self._on_update()
            _LOGGER.info("Grainfather raw MQTT subscribed to %s", self._topic)

            while True:
                try:
                    packet = await asyncio.wait_for(
                        _read_packet(reader), timeout=_IDLE_BEFORE_PING_SECONDS
                    )
                except TimeoutError:
                    writer.write(b"\xc0\x00")  # PINGREQ (protocol only).
                    await writer.drain()
                    packet = await asyncio.wait_for(
                        _read_packet(reader), timeout=_PING_TIMEOUT_SECONDS
                    )
                await self._handle_packet(writer, *packet)
        finally:
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()

    async def _handle_packet(
        self, writer: asyncio.StreamWriter, packet_type: int, flags: int, body: bytes
    ) -> None:
        if packet_type != 3:
            return
        topic, payload, qos, packet_id = _parse_publish_packet(flags, body)
        if qos == 1 and packet_id is not None:
            writer.write(b"\x40\x02" + packet_id.to_bytes(2, "big"))  # PUBACK.
            await writer.drain()
        self.record(topic, payload)

    def record(
        self, topic: str, payload: bytes, *, received_at: datetime | None = None
    ) -> None:
        prefix = device_topic(self._chip_id)
        suffix = topic[len(prefix) :] if topic.startswith(prefix) else topic
        value = decode_payload(payload)
        now = received_at or datetime.now(UTC)
        state = self.state
        if suffix not in state.messages and len(state.messages) >= MAX_TOPICS:
            oldest = min(
                state.messages, key=lambda key: state.messages[key]["received_at"]
            )
            state.messages.pop(oldest)
        state.messages[suffix] = {"received_at": now.isoformat(), "payload": value}
        state.last_topic = suffix
        state.last_message_at = now
        state.message_count += 1
        if self._on_message is not None:
            self._on_message(suffix, value)
        self._on_update()
