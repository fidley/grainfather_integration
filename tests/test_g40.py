"""G40 MQTT decoding, using messages captured from a real G40."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from custom_components.grainfather.equipment_mqtt import (
    GrainfatherRawMqttSubscriber,
)
from custom_components.grainfather.g40 import (
    G40_BINARY_SENSORS,
    G40_SENSORS,
    build_command,
    describe_command,
    temperature_unit,
)

CHIP = "230036000f47313130333031"
# Captured at 2026-12-01 18:40:57Z; the app showed 26.0 target, heat off.
EVENT = {
    "data": {
        "t": 15.42, "tT": 26, "hS": 0, "pS": 0, "aB": 0, "cM": 1, "hO": 0,
        "cP": 0, "tS": 0, "tN": 1796150457737, "t1": 14.56, "t0": 16.28,
        "pD": 0, "fM": 0,
    },
    "session": {"sId": 0, "sS": "--", "iId": "--", "dS": 0, "bPM": 0},
    "settings": {
        "u": 1, "bT": 100, "oST": 0, "bS": 1, "mTA": 1, "mBA": 1, "mDA": 1,
        "sA": 1,
    },
    "metaData": {
        "v": 4.1, "r": -32, "o": 0, "oS": 0, "s": "p2.4",
        "ip": "192.168.8.170", "ma": "08:3a:88:95:b6:ff", "cV": 15, "sT": 2825,
    },
}


def _values(event):
    return {
        **{d.key: d.value_fn(event) for d in G40_SENSORS},
        **{d.key: d.value_fn(event) for d in G40_BINARY_SENSORS},
    }


def test_captured_event_matches_the_app_screen() -> None:
    assert _values(EVENT) == {
        "temperature": 15.42,
        "target_temperature": 26.0,
        "temperature_probe_1": 16.28,
        "temperature_probe_2": 14.56,
        "control_mode": "temperature",
        "heating_power": 0.0,
        "power_setting": 0.0,
        "timer_start": None,
        "timer_end": None,
        "timer_duration": None,
        "boil_temperature": 100.0,
        "firmware_version": "4.1",
        "wifi_signal": -32.0,
        "wifi_ssid": "p2.4",
        "heating": False,
        "pump": False,
        "timer_active": False,
    }
    assert temperature_unit(EVENT) == "°C"
    assert _values({})["temperature"] is None
    assert _values({})["control_mode"] is None


def test_captured_timer_event() -> None:
    # Captured 18:51:28Z right after the app sent "VT65" (1 h 5 min timer).
    event = {
        **EVENT,
        "data": {
            **EVENT["data"],
            "t": 38.93, "tT": 60, "tS": 1,
            "tST": 1796151079, "tET": 1796154978,
        },
    }
    values = _values(event)
    assert values["timer_active"] is True
    assert values["timer_duration"] == 65
    assert values["timer_start"] == datetime(2026, 12, 1, 18, 51, 19, tzinfo=UTC)
    assert values["timer_end"] == datetime(2026, 12, 1, 19, 56, 18, tzinfo=UTC)


def test_app_commands_are_decoded() -> None:
    assert describe_command("T26.00") == {
        "action": "set_target_temperature",
        "value": 26.0,
    }
    assert describe_command("L2") == {"action": "set_control_mode", "value": "power"}
    assert describe_command("L1")["value"] == "temperature"
    assert describe_command("P1") == {"action": "set_pump", "value": True}
    assert describe_command("P0") == {"action": "set_pump", "value": False}
    assert describe_command("H1") == {"action": "set_heating", "value": True}
    assert describe_command("O10") == {"action": "set_power_percent", "value": 10}
    assert describe_command("VT65") == {"action": "set_timer_minutes", "value": 65}
    assert describe_command("Wpause") == {"action": "timer", "value": "pause"}
    assert describe_command("Wplay") == {"action": "timer", "value": "resume"}
    assert describe_command("Wstop") == {"action": "timer", "value": "cancel"}
    assert describe_command("X9") == {"action": "unknown", "value": "X9"}
    assert describe_command("K") == {"action": "cancel_session", "value": None}
    assert describe_command("D") == {"action": "confirm", "value": None}
    assert describe_command("XA") == {
        "action": "skip_to",
        "value": "prepare",
        "step": None,
    }
    assert describe_command("XB1") == {"action": "skip_to", "value": "B", "step": 1}


def test_subscriber_keeps_full_event_and_last_command() -> None:
    subscriber = GrainfatherRawMqttSubscriber(
        user_id=1, chip_id=CHIP, on_update=lambda: None
    )
    subscriber.record(f"devices/{CHIP}/events", json.dumps(EVENT).encode())
    subscriber.record(f"devices/{CHIP}/command", b"T27.50")

    assert subscriber.state.last_event == EVENT
    assert subscriber.state.last_command == "T27.50"
    assert subscriber.state.last_topic == "command"


def test_build_command_matches_the_app_commands() -> None:
    assert build_command("set_target_temperature", 26) == "T26.00"
    assert build_command("set_target_temperature", "27.5") == "T27.50"
    assert build_command("pump_on") == "P1"
    assert build_command("pump_off") == "P0"
    assert build_command("heat_on") == "H1"
    assert build_command("heat_off") == "H0"
    assert build_command("set_control_mode", "power") == "L2"
    assert build_command("set_control_mode", "temperature") == "L1"
    assert build_command("set_power", 10) == "O10"
    assert build_command("set_timer", 65) == "VT65"
    assert build_command("timer_pause") == "Wpause"
    assert build_command("timer_resume") == "Wplay"
    assert build_command("timer_cancel") == "Wstop"
    assert build_command("confirm") == "D"


@pytest.mark.parametrize(
    ("action", "value"),
    [
        ("set_target_temperature", 120),
        ("set_target_temperature", None),
        ("set_power", 101),
        ("set_power", 10.5),
        ("set_timer", 0),
        ("set_control_mode", "boil"),
        ("start_recipe", "1448261"),
        ("skip_to", "A"),
    ],
)
def test_build_command_rejects_invalid_or_unsupported(action, value) -> None:
    with pytest.raises(ValueError):
        build_command(action, value)
