"""Decoding of Grainfather G40 MQTT messages (observed, unofficial).

Field meanings come from live captures compared with the Grainfather app.
Only fields confirmed that way are exposed as entities; everything else stays
available in the raw MQTT attributes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.helpers.entity import EntityCategory

# Control mode: "cM" in events; set by the app with the "L<n>" command.
G40_CONTROL_MODES = {1: "temperature", 2: "power"}

_ON_OFF = {"0": False, "1": True}
_TIMER_ACTIONS = {"pause": "pause", "play": "resume", "stop": "cancel"}
# "X<letter><step>" skips to a stage. Only "A" (prepare) is confirmed so far;
# "B1" was sent for "skip to step", "C0" is unknown.
_SKIP_STAGES = {"A": "prepare"}
# App commands are plain text: a letter code followed by a value.
_CommandDecoder = Callable[[re.Match[str]], dict[str, Any]]
_COMMANDS: tuple[tuple[re.Pattern[str], _CommandDecoder], ...] = (
    (
        re.compile(r"^T(-?\d+(?:\.\d+)?)$"),
        lambda m: {"action": "set_target_temperature", "value": float(m[1])},
    ),
    (
        re.compile(r"^L(\d+)$"),
        lambda m: {
            "action": "set_control_mode",
            "value": G40_CONTROL_MODES.get(int(m[1]), f"unknown_{int(m[1])}"),
        },
    ),
    (
        re.compile(r"^P([01])$"),
        lambda m: {"action": "set_pump", "value": _ON_OFF[m[1]]},
    ),
    (
        re.compile(r"^H([01])$"),
        lambda m: {"action": "set_heating", "value": _ON_OFF[m[1]]},
    ),
    (
        re.compile(r"^O(\d+)$"),
        lambda m: {"action": "set_power_percent", "value": int(m[1])},
    ),
    (
        re.compile(r"^VT(\d+)$"),
        lambda m: {"action": "set_timer_minutes", "value": int(m[1])},
    ),
    (
        re.compile(r"^W(pause|play|stop)$"),
        lambda m: {"action": "timer", "value": _TIMER_ACTIONS[m[1]]},
    ),
    (re.compile(r"^K$"), lambda m: {"action": "cancel_session", "value": None}),
    (re.compile(r"^D$"), lambda m: {"action": "confirm", "value": None}),
    (
        re.compile(r"^X([A-Z])(\d*)$"),
        lambda m: {
            "action": "skip_to",
            "value": _SKIP_STAGES.get(m[1], m[1]),
            "step": int(m[2]) if m[2] else None,
        },
    ),
)


def _section(event: dict[str, Any] | None, name: str) -> dict[str, Any]:
    value = (event or {}).get(name)
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _flag(value: Any) -> bool | None:
    number = _number(value)
    return None if number is None else number != 0


def temperature_unit(event: dict[str, Any] | None) -> str:
    """Temperatures follow the controller's unit setting ("u": 1 = Celsius)."""
    unit = _number(_section(event, "settings").get("u"))
    if unit == 0:
        return UnitOfTemperature.FAHRENHEIT
    return UnitOfTemperature.CELSIUS


def control_mode(event: dict[str, Any] | None) -> str | None:
    mode = _number(_section(event, "data").get("cM"))
    if mode is None:
        return None
    return G40_CONTROL_MODES.get(int(mode), f"unknown_{int(mode)}")


def describe_command(command: str | None) -> dict[str, Any] | None:
    """Explain a command another client (the app) sent to the controller."""
    if not command:
        return None
    for pattern, decode in _COMMANDS:
        if match := pattern.match(command):
            return decode(match)
    return {"action": "unknown", "value": command}


# Commands Home Assistant may send, mirroring the app's controller buttons.
# This is a closed list: the recipe command ("R…") and stage skips ("X…")
# are deliberately not supported.
G40_TARGET_MIN_C = 0.0
G40_TARGET_MAX_C = 105.0
G40_TIMER_MAX_MINUTES = 999

G40_ACTIONS = (
    "set_target_temperature",
    "pump_on",
    "pump_off",
    "heat_on",
    "heat_off",
    "set_control_mode",
    "set_power",
    "set_timer",
    "timer_pause",
    "timer_resume",
    "timer_cancel",
    "confirm",
)

_FIXED_COMMANDS = {
    "pump_on": "P1",
    "pump_off": "P0",
    "heat_on": "H1",
    "heat_off": "H0",
    "timer_pause": "Wpause",
    "timer_resume": "Wplay",
    "timer_cancel": "Wstop",
    "confirm": "D",
}
_MODE_CODES = {mode: code for code, mode in G40_CONTROL_MODES.items()}


def build_command(action: str, value: Any = None) -> str:
    """Translate one allowed action into the G40 command text."""
    if action in _FIXED_COMMANDS:
        return _FIXED_COMMANDS[action]
    if action == "set_target_temperature":
        target = _number(value)
        if target is None or not G40_TARGET_MIN_C <= target <= G40_TARGET_MAX_C:
            raise ValueError(
                f"Target temperature must be between {G40_TARGET_MIN_C:g} "
                f"and {G40_TARGET_MAX_C:g} °C"
            )
        return f"T{target:.2f}"
    if action == "set_control_mode":
        if value not in _MODE_CODES:
            raise ValueError("Control mode must be 'temperature' or 'power'")
        return f"L{_MODE_CODES[value]}"
    if action == "set_power":
        power = _number(value)
        if power is None or power != int(power) or not 0 <= power <= 100:
            raise ValueError("Power must be a whole number from 0 to 100")
        return f"O{int(power)}"
    if action == "set_timer":
        minutes = _number(value)
        if (
            minutes is None
            or minutes != int(minutes)
            or not 1 <= minutes <= G40_TIMER_MAX_MINUTES
        ):
            raise ValueError(
                f"Timer must be a whole number of minutes from 1 to "
                f"{G40_TIMER_MAX_MINUTES}"
            )
        return f"VT{int(minutes)}"
    raise ValueError(f"Unsupported G40 action: {action}")


def _timestamp(key: str) -> Callable[[dict[str, Any]], datetime | None]:
    """Epoch seconds in the data section (timer start/end) as a datetime."""

    def _value(event: dict[str, Any]) -> datetime | None:
        seconds = _number(_section(event, "data").get(key))
        if not seconds:
            return None
        return datetime.fromtimestamp(seconds, UTC)

    return _value


def _timer_minutes(event: dict[str, Any]) -> float | None:
    data = _section(event, "data")
    start, end = _number(data.get("tST")), _number(data.get("tET"))
    if not start or not end or end < start:
        return None
    return round((end - start) / 60)


@dataclass(frozen=True, kw_only=True)
class G40SensorDescription:
    key: str
    name: str
    value_fn: Callable[[dict[str, Any]], Any]
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = None
    unit: str | None = None
    temperature: bool = False
    options: list[str] | None = None
    entity_category: EntityCategory | None = None
    suggested_display_precision: int | None = None


@dataclass(frozen=True, kw_only=True)
class G40BinarySensorDescription:
    key: str
    name: str
    value_fn: Callable[[dict[str, Any]], bool | None]
    device_class: BinarySensorDeviceClass | None = None


def _data(key: str) -> Callable[[dict[str, Any]], Any]:
    return lambda event: _number(_section(event, "data").get(key))


def _settings(key: str) -> Callable[[dict[str, Any]], Any]:
    return lambda event: _number(_section(event, "settings").get(key))


def _meta(key: str, convert: Callable[[Any], Any] = _number):
    return lambda event: convert(_section(event, "metaData").get(key))


def _text(value: Any) -> str | None:
    return None if value in (None, "") else str(value)


G40_SENSORS: tuple[G40SensorDescription, ...] = (
    G40SensorDescription(
        key="temperature",
        name="Current Temperature",
        value_fn=_data("t"),
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        temperature=True,
        suggested_display_precision=1,
    ),
    G40SensorDescription(
        key="target_temperature",
        name="Target Temperature",
        value_fn=_data("tT"),
        device_class=SensorDeviceClass.TEMPERATURE,
        temperature=True,
        suggested_display_precision=1,
    ),
    # "t" is the mean of these two probes in every captured event.
    G40SensorDescription(
        key="temperature_probe_1",
        name="Temperature Probe 1",
        value_fn=_data("t0"),
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        temperature=True,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    G40SensorDescription(
        key="temperature_probe_2",
        name="Temperature Probe 2",
        value_fn=_data("t1"),
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        temperature=True,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    G40SensorDescription(
        key="control_mode",
        name="Control Mode",
        value_fn=control_mode,
        device_class=SensorDeviceClass.ENUM,
        options=[*G40_CONTROL_MODES.values()],
    ),
    # "hO": heating power in temperature mode; "cP": power setting in power
    # mode (set by the app with "O<percent>").
    G40SensorDescription(
        key="heating_power",
        name="Heating Power",
        value_fn=_data("hO"),
        unit=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    G40SensorDescription(
        key="power_setting",
        name="Power Setting",
        value_fn=_data("cP"),
        unit=PERCENTAGE,
    ),
    G40SensorDescription(
        key="timer_start",
        name="Timer Start",
        value_fn=_timestamp("tST"),
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    G40SensorDescription(
        key="timer_end",
        name="Timer End",
        value_fn=_timestamp("tET"),
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    G40SensorDescription(
        key="timer_duration",
        name="Timer Duration",
        value_fn=_timer_minutes,
        device_class=SensorDeviceClass.DURATION,
        unit=UnitOfTime.MINUTES,
    ),
    G40SensorDescription(
        key="boil_temperature",
        name="Boil Temperature",
        value_fn=_settings("bT"),
        device_class=SensorDeviceClass.TEMPERATURE,
        temperature=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    G40SensorDescription(
        key="firmware_version",
        name="Firmware Version",
        value_fn=_meta("v", _text),
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    G40SensorDescription(
        key="wifi_signal",
        name="Wi-Fi Signal",
        value_fn=_meta("r"),
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        unit=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    G40SensorDescription(
        key="wifi_ssid",
        name="Wi-Fi Network",
        value_fn=_meta("s", _text),
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

G40_BINARY_SENSORS: tuple[G40BinarySensorDescription, ...] = (
    G40BinarySensorDescription(
        key="heating",
        name="Heating",
        value_fn=lambda event: _flag(_section(event, "data").get("hS")),
        device_class=BinarySensorDeviceClass.HEAT,
    ),
    G40BinarySensorDescription(
        key="pump",
        name="Pump",
        value_fn=lambda event: _flag(_section(event, "data").get("pS")),
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
    G40BinarySensorDescription(
        key="timer_active",
        name="Timer Active",
        value_fn=lambda event: _flag(_section(event, "data").get("tS")),
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
)
