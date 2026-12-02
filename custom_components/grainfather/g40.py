"""Decoding of Grainfather G40 MQTT messages (observed, unofficial).

Field meanings come from live captures compared with the Grainfather app.
Only fields confirmed that way are exposed as entities; everything else stays
available in the raw MQTT attributes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
from homeassistant.util import dt as dt_util

# Control mode: "cM" in events; set by the app with the "L<n>" command.
G40_CONTROL_MODES = {1: "temperature", 2: "power"}
# Timer type: "tS" in events. With a delayed heat timer ("VD<epoch>"), "tST"
# is the scheduled heat start and "tET" the time it was set. While paused
# ("Wpause"), "tST" keeps the start and "tET" is 0, so the remaining time is
# not in the event.
G40_TIMER_TYPES = {0: "off", 1: "timer", 2: "delayed_heat", 3: "paused"}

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
        re.compile(r"^VD(\d+)$"),
        lambda m: {
            "action": "set_delayed_heat",
            "value": datetime.fromtimestamp(int(m[1]), UTC).isoformat(),
        },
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


def timer_type(event: dict[str, Any] | None) -> str | None:
    kind = _number(_section(event, "data").get("tS"))
    if kind is None:
        return None
    return G40_TIMER_TYPES.get(int(kind), f"unknown_{int(kind)}")


# Fields of the "R…" session start after the mash steps, in order. Matched
# against brew session 1448364 (/api/2/brew-sessions); "unknown_*" are unclear.
_SESSION_TRAILER = (
    "unknown_1",
    "strike_water_temp",
    "unknown_2",
    "unknown_3",
    "unknown_4",
    "sparge_water_temp",
    "boil_temp",
    "unknown_5",
    "unknown_6",
    "boil_power",
)
_SESSION_HEAD = (
    "brew_session_id",
    "boil_time",
    "mash_step_count",
    "strike_water_volume",
    "sparge_water_volume",
    "unknown_a",
    "unknown_b",
    "unknown_c",
)


def _value(text: str) -> Any:
    number = _number(text)
    if number is None:
        return text
    return int(number) if number == int(number) and "." not in text else number


def describe_session_start(command: str) -> dict[str, Any] | None:
    """Split the app's "R…" session-start command into named fields.

    Layout: 8 head fields, the recipe name (may contain commas), hop stand
    minutes, boil addition count and times, mash temperatures, mash times,
    then the trailer fields.
    """
    if not command.startswith("R"):
        return None
    tokens = command[1:].rstrip(",").split(",")
    head = len(_SESSION_HEAD)
    if len(tokens) < head + 3 + len(_SESSION_TRAILER):
        return None
    steps = _number(tokens[2])
    if steps is None:
        return None
    steps = int(steps)
    # Find where the name ends: the rest must hold exactly the fields its
    # counts announce.
    for end in range(head, len(tokens) - 2):
        additions = _number(tokens[end + 2])
        if additions is None or _number(tokens[end + 1]) is None:
            continue
        mash_at = end + 3 + int(additions)
        if len(tokens) != mash_at + 2 * steps + len(_SESSION_TRAILER):
            continue
        fields: dict[str, Any] = {
            key: _value(tokens[index]) for index, key in enumerate(_SESSION_HEAD)
        }
        fields["recipe_name"] = ",".join(tokens[head : end + 1]).strip()
        fields["hop_stand_minutes"] = _value(tokens[end + 1])
        fields["boil_addition_minutes"] = [
            _value(token) for token in tokens[end + 3 : mash_at]
        ]
        temps = tokens[mash_at : mash_at + steps]
        times = tokens[mash_at + steps : mash_at + 2 * steps]
        fields["mash_steps"] = [
            {"temperature": _value(temp), "minutes": _value(time)}
            for temp, time in zip(temps, times, strict=True)
        ]
        trailer = tokens[mash_at + 2 * steps :]
        fields.update(
            {
                key: _value(token)
                for key, token in zip(_SESSION_TRAILER, trailer, strict=True)
            }
        )
        return fields
    return None


def describe_command(command: str | None) -> dict[str, Any] | None:
    """Explain a command another client (the app) sent to the controller."""
    if not command:
        return None
    if (session := describe_session_start(command)) is not None:
        return {
            "action": "start_session",
            "value": session["brew_session_id"],
            "session": session,
        }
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
G40_DELAYED_HEAT_MAX_HOURS = 24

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
    "set_delayed_heat",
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
_CLOCK_TIME = re.compile(r"^(\d{1,2}):(\d{2})$")


def delayed_heat_start(value: Any, now: datetime | None = None) -> datetime:
    """Heat start from epoch seconds, an ISO datetime or "HH:MM" (local time).

    "HH:MM" means the next occurrence of that time. Naive datetimes use the
    Home Assistant time zone. The start must be within the next 24 hours.
    """
    now = now or dt_util.utcnow()
    start: datetime | None = None
    if (seconds := _number(value)) is not None:
        start = datetime.fromtimestamp(seconds, UTC)
    elif isinstance(value, datetime):
        start = dt_util.as_utc(value)
    elif isinstance(value, str) and (match := _CLOCK_TIME.match(value.strip())):
        hour, minute = int(match[1]), int(match[2])
        if hour > 23 or minute > 59:
            raise ValueError("Delayed heat time must be a valid HH:MM time")
        local = dt_util.as_local(now).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if local <= dt_util.as_local(now):
            local += timedelta(days=1)
        start = dt_util.as_utc(local)
    elif isinstance(value, str) and (parsed := dt_util.parse_datetime(value)):
        start = dt_util.as_utc(parsed)
    if start is None:
        raise ValueError(
            "Delayed heat start must be epoch seconds, an ISO datetime or HH:MM"
        )
    if not now < start <= now + timedelta(hours=G40_DELAYED_HEAT_MAX_HOURS):
        raise ValueError(
            f"Delayed heat start must be in the next {G40_DELAYED_HEAT_MAX_HOURS} hours"
        )
    return start


def build_command(
    action: str, value: Any = None, *, now: datetime | None = None
) -> str:
    """Translate one allowed action into the G40 command text."""
    if action in _FIXED_COMMANDS:
        return _FIXED_COMMANDS[action]
    if action == "set_delayed_heat":
        return f"VD{int(delayed_heat_start(value, now).timestamp())}"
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


def _timestamp(key: str, *kinds: str) -> Callable[[dict[str, Any]], datetime | None]:
    """Epoch seconds in the data section, only for the given timer types."""
    kinds = kinds or ("timer",)

    def _value(event: dict[str, Any]) -> datetime | None:
        if timer_type(event) not in kinds:
            return None
        seconds = _number(_section(event, "data").get(key))
        if not seconds:
            return None
        return datetime.fromtimestamp(seconds, UTC)

    return _value


def timer_end(event: dict[str, Any] | None) -> float | None:
    """End of a running timer ("tS" 1) in epoch seconds."""
    if timer_type(event) != "timer":
        return None
    return _number(_section(event, "data").get("tET")) or None


def timer_start(event: dict[str, Any] | None) -> float | None:
    """Start of a running or paused timer ("tST") in epoch seconds."""
    if timer_type(event) not in ("timer", "paused"):
        return None
    return _number(_section(event, "data").get("tST")) or None


def event_time(event: dict[str, Any] | None) -> float | None:
    """Controller clock ("tN", epoch ms) in epoch seconds."""
    millis = _number(_section(event, "data").get("tN"))
    return millis / 1000 if millis else None


def _timer_minutes(event: dict[str, Any]) -> float | None:
    if timer_type(event) != "timer":
        return None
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


_STAGE_CODE = re.compile(r"^([A-Z])(\d+)$")


def _session_code(key: str) -> Callable[[dict[str, Any]], str | None]:
    """Raw "session" code such as "A0"; None while idle ("--")."""

    def _value(event: dict[str, Any]) -> str | None:
        text = _text(_section(event, "session").get(key))
        return None if text in (None, "--", "0") else text

    return _value


def session_id(event: dict[str, Any] | None) -> str | None:
    """Brew session ID the G40 runs ("sId", 0 while idle)."""
    return _session_code("sId")(event or {})


def stage(event: dict[str, Any] | None) -> tuple[str, int] | None:
    """Stage and step index from "sS", e.g. "A0" -> ("prepare", 0).

    Uses the same letters as the "X<letter><step>" skip command; only "A"
    (prepare) is confirmed, other letters stay as the raw letter.
    """
    code = _session_code("sS")(event or {})
    if code is None or not (match := _STAGE_CODE.match(code)):
        return None
    return _SKIP_STAGES.get(match[1], match[1]), int(match[2])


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
        value_fn=_timestamp("tST", "timer", "paused"),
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
        key="timer_type",
        name="Timer Type",
        value_fn=timer_type,
        device_class=SensorDeviceClass.ENUM,
        options=[*G40_TIMER_TYPES.values()],
    ),
    G40SensorDescription(
        key="delayed_heat_start",
        name="Delayed Heat Start",
        value_fn=_timestamp("tST", "delayed_heat"),
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    G40SensorDescription(
        key="session_id",
        name="Brew Session ID",
        value_fn=session_id,
    ),
    G40SensorDescription(
        key="stage",
        name="Stage",
        value_fn=lambda event: (current := stage(event)) and current[0],
    ),
    G40SensorDescription(
        key="stage_step",
        name="Stage Step",
        value_fn=lambda event: (current := stage(event)) and current[1],
    ),
    # "iId" ("A2" while preparing, "--" idle): probably the screen/prompt the
    # controller shows. Kept raw until the codes are mapped.
    G40SensorDescription(
        key="interaction",
        name="Interaction Code",
        value_fn=_session_code("iId"),
        entity_category=EntityCategory.DIAGNOSTIC,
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
        value_fn=lambda event: (
            None if (kind := timer_type(event)) is None else kind == "timer"
        ),
        device_class=BinarySensorDeviceClass.RUNNING,
    ),
)
