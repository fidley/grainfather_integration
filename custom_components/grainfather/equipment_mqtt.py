"""MQTT subscriber for Grainfather brewing equipment (G40).

It subscribes to ``devices/<chip_id>/#`` and keeps the latest raw payload per
topic. It publishes nothing on its own; ``async_send_command`` only sends
command text built by ``g40.build_command`` from a closed list of actions,
when the user explicitly requests it.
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
    _encode_remaining_length,
    _encode_utf8,
    _parse_publish_packet,
    _parse_suback_packet,
    _read_packet,
)
from .esp_runtime import device_topic, mqtt_credentials
from .g40 import (
    G40_ACTIONS,
    build_command,
    event_time,
    timer_end,
    timer_start,
    timer_type,
)

_LOGGER = logging.getLogger(__name__)

_KEEPALIVE_SECONDS = 60
_IDLE_BEFORE_PING_SECONDS = 45
_PING_TIMEOUT_SECONDS = 15
_RECONNECT_DELAY_SECONDS = 30
# The G40 does not receive commands published on the fallback broker
# (mqtt2), so a connection there retries the primary broker this often.
_PRIMARY_RETRY_SECONDS = 300


class _BackToPrimary(Exception):
    """Leave the fallback broker to retry the primary one."""


# Keep HA state attributes well below the recorder's 16 KiB limit.
MAX_PAYLOAD_CHARS = 1500
MAX_TOPICS = 8
# A G40 publishes an event about every 4–5 minutes; after this long without
# one (or a "status" false message) the controller counts as offline.
OFFLINE_AFTER_SECONDS = 600


def parse_online(value: Any) -> bool | None:
    """Read the broker "status" payload (true/false, 1/0, online/offline)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().strip('"').lower()
    if text in ("true", "1", "online", "connected"):
        return True
    if text in ("false", "0", "offline", "disconnected"):
        return False
    return None


def _event_time(event: dict[str, Any], received_at: datetime) -> datetime:
    """When the controller produced the event ("tN" clock), never later than receipt.

    Retained messages are delivered on subscribe with an old "tN", so they do
    not make a switched-off controller look online.
    """
    data = event.get("data")
    try:
        produced = datetime.fromtimestamp(float(data["tN"]) / 1000, UTC)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return received_at
    return min(produced, received_at)


def _track_timer(
    state: GrainfatherRawMqttState, event: dict[str, Any], received_at: datetime
) -> None:
    kind = timer_type(event)
    if kind == "timer":
        state.timer_start = timer_start(event)
        state.timer_end = timer_end(event)
        state.timer_paused_remaining = None
    elif kind == "paused":
        # A remembered end only counts for the same timer (same start).
        if state.timer_start is not None and state.timer_start != timer_start(event):
            state.timer_start = state.timer_end = None
            state.timer_paused_remaining = None
        # Freeze once, at the first paused event (sent right after "Wpause").
        if state.timer_paused_remaining is None and state.timer_end is not None:
            paused_at = event_time(event) or received_at.timestamp()
            state.timer_paused_remaining = max(0.0, state.timer_end - paused_at)
    elif kind is not None:
        state.timer_start = state.timer_end = None
        state.timer_paused_remaining = None


@dataclass(slots=True)
class GrainfatherRawMqttState:
    """What the passive subscriber has observed for one chip."""

    chip_id: str
    connected: bool = False
    subscribed: bool = False
    broker: str | None = None
    last_error: str | None = None
    # Why the primary broker was last skipped (explains a fallback broker).
    primary_error: str | None = None
    last_topic: str | None = None
    last_message_at: datetime | None = None
    message_count: int = 0
    messages: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Full, untruncated copies used for parsing.
    last_event: dict[str, Any] | None = None
    last_event_at: datetime | None = None
    last_command: str | None = None
    last_command_at: datetime | None = None
    sent_command: str | None = None
    sent_command_at: datetime | None = None
    sent_command_count: int = 0
    subscribed_at: datetime | None = None
    # Last controller "status" payload and when it arrived.
    device_online: bool | None = None
    device_online_at: datetime | None = None
    # Latest sign of life: an event's production time or a "status" true.
    last_seen_at: datetime | None = None
    # Start and end of the running timer (epoch s) and, while paused, the
    # seconds that were left: paused events carry neither end nor remaining.
    timer_start: float | None = None
    timer_end: float | None = None
    timer_paused_remaining: float | None = None

    def timer_snapshot(self) -> dict[str, float | None] | None:
        """Timer values worth keeping over a Home Assistant restart."""
        if self.timer_end is None:
            return None
        return {
            "timer_start": self.timer_start,
            "timer_end": self.timer_end,
            "timer_paused_remaining": self.timer_paused_remaining,
        }

    def restore_timer(self, snapshot: dict[str, Any]) -> None:
        """Seed the timer from a snapshot unless an event already set it."""
        if self.timer_end is not None:
            return
        self.timer_start = snapshot.get("timer_start")
        self.timer_end = snapshot.get("timer_end")
        self.timer_paused_remaining = snapshot.get("timer_paused_remaining")

    def online(self, now: datetime | None = None) -> bool | None:
        """Whether the controller itself is reachable; None while unknown."""
        if not self.subscribed:
            return None
        if self.device_online is False:
            return False
        reference = self.last_seen_at or self.subscribed_at
        if reference is None:
            return None
        age = ((now or datetime.now(UTC)) - reference).total_seconds()
        if age <= OFFLINE_AFTER_SECONDS:
            return True if self.last_seen_at else None
        return False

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
        self._writer: asyncio.StreamWriter | None = None
        self._write_lock = asyncio.Lock()
        self._offline_check: asyncio.TimerHandle | None = None
        self._endpoint_index = 0
        self._want_primary = False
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
        self._cancel_offline_check()
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        self.state.connected = False
        self.state.subscribed = False

    def _cancel_offline_check(self) -> None:
        if self._offline_check is not None:
            self._offline_check.cancel()
            self._offline_check = None

    def _schedule_offline_check(self) -> None:
        """Refresh entities when the controller would turn offline by silence."""
        self._cancel_offline_check()
        state = self.state
        reference = state.last_seen_at or state.subscribed_at
        if (
            not self.running
            or not state.subscribed
            or reference is None
            or state.device_online is False
        ):
            return
        age = (datetime.now(UTC) - reference).total_seconds()
        delay = OFFLINE_AFTER_SECONDS - age + 1
        if delay > 0:
            self._offline_check = asyncio.get_running_loop().call_later(
                delay, self._on_update
            )

    @property
    def on_fallback_broker(self) -> bool:
        return self.state.subscribed and self._endpoint_index > 0

    async def _run(self) -> None:
        while True:
            for index, endpoint in enumerate(self._endpoints):
                self._endpoint_index = index
                try:
                    await self._connect_and_listen(endpoint)
                except asyncio.CancelledError:
                    raise
                except _BackToPrimary:
                    pass
                except Exception as err:  # noqa: BLE001 - reconnect boundary
                    self.state.last_error = f"{endpoint.label}: {err}"
                    if index == 0:
                        self.state.primary_error = self.state.last_error
                    _LOGGER.debug("Grainfather raw MQTT failed: %s", err)
                finally:
                    self.state.connected = False
                    self.state.subscribed = False
                    self._cancel_offline_check()
                    self._on_update()
                if self._want_primary:
                    # Restart at the primary broker right away.
                    self._want_primary = False
                    break
            else:
                await asyncio.sleep(_RECONNECT_DELAY_SECONDS)

    def _request_primary(self) -> None:
        """Leave the fallback broker: commands sent there do not reach a G40."""
        self._want_primary = True
        if self._writer is not None:
            self._writer.close()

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
            self.state.subscribed_at = datetime.now(UTC)
            self.state.last_error = None
            self._writer = writer
            self._schedule_offline_check()
            self._on_update()
            _LOGGER.info(
                "Grainfather raw MQTT subscribed to %s on %s",
                self._topic,
                endpoint.label,
            )
            # On the fallback broker, retry the primary one periodically.
            retry_primary_at = (
                asyncio.get_running_loop().time() + _PRIMARY_RETRY_SECONDS
                if self._endpoint_index > 0
                else None
            )

            while True:
                if (
                    retry_primary_at is not None
                    and asyncio.get_running_loop().time() >= retry_primary_at
                ):
                    self._want_primary = True
                    raise _BackToPrimary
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
            if self._writer is writer:
                self._writer = None
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()

    async def async_send_command(self, action: str, value: Any = None) -> str:
        """Publish one allowed G40 action; returns the command text sent."""
        if action not in G40_ACTIONS:
            raise ValueError(f"Unsupported G40 action: {action}")
        command = build_command(action, value)
        writer = self._writer
        if writer is None or not self.state.subscribed:
            raise ConnectionError("G40 MQTT is not connected")
        if self.state.online() is False:
            raise ConnectionError("G40 is offline")
        if self.on_fallback_broker:
            self._request_primary()
            raise ConnectionError(
                f"Connected to the fallback broker ({self.state.broker}), where "
                "commands do not reach the G40; reconnecting to the primary "
                "broker, try again in a few seconds"
            )
        topic = f"{device_topic(self._chip_id)}command"
        body = _encode_utf8(topic) + command.encode("utf-8")
        async with self._write_lock:
            writer.write(b"\x30" + _encode_remaining_length(len(body)) + body)
            await writer.drain()
        self.state.sent_command = command
        self.state.sent_command_at = datetime.now(UTC)
        self.state.sent_command_count += 1
        _LOGGER.debug("Sent G40 command %s to %s", command, topic)
        self._on_update()
        return command

    async def _handle_packet(
        self, writer: asyncio.StreamWriter, packet_type: int, flags: int, body: bytes
    ) -> None:
        if packet_type != 3:
            return
        topic, payload, qos, packet_id = _parse_publish_packet(flags, body)
        if qos == 1 and packet_id is not None:
            writer.write(b"\x40\x02" + packet_id.to_bytes(2, "big"))  # PUBACK.
            await writer.drain()
        self.record(topic, payload, qos=qos, retain=bool(flags & 0x01))

    def record(
        self,
        topic: str,
        payload: bytes,
        *,
        received_at: datetime | None = None,
        qos: int | None = None,
        retain: bool | None = None,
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
        state.messages[suffix] = {
            "received_at": now.isoformat(),
            "payload": value,
            # Delivery details, to compare app and Home Assistant commands.
            "qos": qos,
            "retain": retain,
            "raw": payload[:64].hex() if suffix == "command" else None,
            "from_home_assistant": (
                suffix == "command"
                and state.sent_command is not None
                and state.sent_command_at is not None
                and payload.decode("utf-8", errors="replace") == state.sent_command
                and (now - state.sent_command_at).total_seconds() < 5
            ),
        }
        if suffix == "events":
            with suppress(ValueError):
                event = json.loads(payload.decode("utf-8", errors="replace"))
                if isinstance(event, dict):
                    state.last_event = event
                    state.last_event_at = now
                    _track_timer(state, event, now)
                    produced = _event_time(event, now)
                    if state.last_seen_at is None or produced > state.last_seen_at:
                        state.last_seen_at = produced
                    # A fresh event after "status" false means it is back.
                    if (
                        state.device_online is False
                        and state.device_online_at is not None
                        and produced > state.device_online_at
                    ):
                        state.device_online = True
        elif suffix == "status":
            online = parse_online(value)
            if online is not None:
                state.device_online = online
                state.device_online_at = now
                if online:
                    state.last_seen_at = now
        elif suffix == "command":
            state.last_command = payload.decode("utf-8", errors="replace").strip()
            state.last_command_at = now
        state.last_topic = suffix
        state.last_message_at = now
        state.message_count += 1
        if self._on_message is not None:
            self._on_message(suffix, value)
        self._schedule_offline_check()
        self._on_update()
