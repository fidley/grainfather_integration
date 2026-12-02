"""G40 MQTT decoding, using messages captured from a real G40."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from homeassistant.util import dt as dt_util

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
        "timer_type": "off",
        "delayed_heat_start": None,
        "session_id": None,
        "stage": None,
        "stage_step": None,
        "interaction": None,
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
    assert values["timer_type"] == "timer"
    assert values["delayed_heat_start"] is None


def test_captured_delayed_heat_event() -> None:
    # Captured 2026-12-02 08:36:45Z right after the app sent "VD1796204442"
    # (heat start 10:40 local); "tST" is the start, "tET" when it was set.
    event = {
        **EVENT,
        "data": {
            **EVENT["data"],
            "tT": 35, "tS": 2, "tST": 1796204442, "tET": 1796200603,
        },
    }
    values = _values(event)
    assert values["timer_type"] == "delayed_heat"
    assert values["delayed_heat_start"] == datetime(
        2026, 12, 2, 9, 40, 42, tzinfo=UTC
    )
    assert values["timer_active"] is False
    assert values["timer_start"] is None
    assert values["timer_end"] is None
    assert values["timer_duration"] is None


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
    assert describe_command("VD1796204442") == {
        "action": "set_delayed_heat",
        "value": "2026-12-02T09:40:42+00:00",
    }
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


# Sent by the app at 2026-12-02 08:47:26Z when brew session 1448364 (recipe
# "LIPA - 40L") started; compared with /api/2/brew-sessions.
SESSION_START = (
    "R1448364,60,2,20.7,30.3,0,0,0,LIPA - 40L,0,3,60,10,5,67,78,60,5,"
    "1,71.91,0,0,0,75,100.0,0,1,100,"
)


def test_session_start_matches_the_brew_session() -> None:
    described = describe_command(SESSION_START)
    assert described["action"] == "start_session"
    assert described["value"] == 1448364
    assert described["session"] == {
        "brew_session_id": 1448364,
        "boil_time": 60,
        "mash_step_count": 2,
        "strike_water_volume": 20.7,
        "sparge_water_volume": 30.3,
        "unknown_a": 0,
        "unknown_b": 0,
        "unknown_c": 0,
        "recipe_name": "LIPA - 40L",
        "hop_stand_minutes": 0,
        "boil_addition_minutes": [60, 10, 5],
        "mash_steps": [
            {"temperature": 67, "minutes": 60},
            {"temperature": 78, "minutes": 5},
        ],
        "unknown_1": 1,
        "strike_water_temp": 71.91,
        "unknown_2": 0,
        "unknown_3": 0,
        "unknown_4": 0,
        "sparge_water_temp": 75,
        "boil_temp": 100.0,
        "unknown_5": 0,
        "unknown_6": 1,
        "boil_power": 100,
    }
    # A comma in the recipe name does not shift the other fields.
    renamed = describe_command(SESSION_START.replace("LIPA - 40L", "Pale, Ale"))
    assert renamed["session"]["recipe_name"] == "Pale, Ale"
    assert renamed["session"]["boil_power"] == 100
    assert describe_command("R1,2")["action"] == "unknown"


def test_captured_event_with_active_session() -> None:
    # Captured 08:59:24Z, after "R1448364,…": the G40 heats strike water.
    event = {
        **EVENT,
        "data": {**EVENT["data"], "t": 12.88, "tT": 71.91},
        "session": {"sId": 1448364, "sS": "A0", "iId": "A2", "dS": 0, "bPM": 1},
    }
    values = _values(event)
    assert values["session_id"] == "1448364"
    assert values["stage"] == "prepare"
    assert values["stage_step"] == 0
    assert values["interaction"] == "A2"
    # The target is the strike water temperature from the "R…" command.
    assert values["target_temperature"] == 71.91
    other = {**event, "session": {**event["session"], "sS": "B1"}}
    assert (_values(other)["stage"], _values(other)["stage_step"]) == ("B", 1)


def test_subscriber_keeps_full_event_and_last_command() -> None:
    subscriber = GrainfatherRawMqttSubscriber(
        user_id=1, chip_id=CHIP, on_update=lambda: None
    )
    subscriber.record(f"devices/{CHIP}/events", json.dumps(EVENT).encode())
    subscriber.record(f"devices/{CHIP}/command", b"T27.50")

    assert subscriber.state.last_event == EVENT
    assert subscriber.state.last_command == "T27.50"
    assert subscriber.state.last_topic == "command"


def test_paused_timer_keeps_remaining_time() -> None:
    subscriber = GrainfatherRawMqttSubscriber(
        user_id=1, chip_id=CHIP, on_update=lambda: None
    )
    topic = f"devices/{CHIP}/events"

    def send(tS, tET, tN):
        data = {**EVENT["data"], "tS": tS, "tST": 1796204724, "tET": tET, "tN": tN}
        subscriber.record(topic, json.dumps({**EVENT, "data": data}).encode())

    send(1, 1796208324, 1796204724000)  # 60-minute timer running
    # Captured 09:51:10Z after "Wpause": tS 3, tET 0, start unchanged.
    send(3, 0, 1796205070911)
    paused = subscriber.state.timer_paused_remaining
    assert paused == pytest.approx(3600 - 346.911)
    values = _values(subscriber.state.last_event)
    assert values["timer_type"] == "paused"
    assert values["timer_active"] is False
    assert values["timer_start"] == datetime(2026, 12, 2, 9, 45, 24, tzinfo=UTC)
    assert values["timer_end"] is None
    send(3, 0, 1796205370911)  # Later paused events keep the frozen value.
    assert subscriber.state.timer_paused_remaining == paused
    send(1, 1796211000, 1796205400000)  # Resumed.
    assert subscriber.state.timer_paused_remaining is None
    send(0, 0, 1796205500000)
    assert subscriber.state.timer_end is None


def test_paused_timer_survives_restart() -> None:
    def subscriber():
        return GrainfatherRawMqttSubscriber(
            user_id=1, chip_id=CHIP, on_update=lambda: None
        )

    def event(tS, tST, tET, tN):
        data = {**EVENT["data"], "tS": tS, "tST": tST, "tET": tET, "tN": tN}
        return json.dumps({**EVENT, "data": data}).encode()

    topic = f"devices/{CHIP}/events"
    before = subscriber()
    before.record(topic, event(1, 1796204724, 1796208324, 1796204724000))
    before.record(topic, event(3, 1796204724, 0, 1796205070911))
    snapshot = before.state.timer_snapshot()

    # After a restart only paused events arrive: the snapshot fills the gap.
    after = subscriber()
    after.state.restore_timer(snapshot)
    after.record(topic, event(3, 1796204724, 0, 1796205900000))
    assert after.state.timer_paused_remaining == (
        before.state.timer_paused_remaining
    )

    # A snapshot of another timer (other start) is not used.
    other = subscriber()
    other.state.restore_timer(snapshot)
    other.record(topic, event(3, 1796209999, 0, 1796210100000))
    assert other.state.timer_paused_remaining is None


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


def test_build_delayed_heat_command() -> None:
    now = datetime(2026, 12, 2, 8, 36, 40, tzinfo=UTC)
    # Same command the app sent for a 10:40 (UTC+1) heat start.
    assert build_command("set_delayed_heat", 1796204442, now=now) == "VD1796204442"
    assert (
        build_command("set_delayed_heat", "2026-12-02T10:40:42+01:00", now=now)
        == "VD1796204442"
    )
    # "HH:MM" is the next occurrence in the Home Assistant time zone, whatever
    # the test harness sets it to.
    zone = dt_util.get_default_time_zone()
    local_now = datetime(2026, 12, 2, 9, 36, 40, tzinfo=zone)
    later_today = datetime(2026, 12, 2, 10, 40, tzinfo=zone)
    tomorrow = datetime(2026, 12, 3, 9, 0, tzinfo=zone)
    assert build_command("set_delayed_heat", "10:40", now=local_now) == (
        f"VD{int(later_today.timestamp())}"
    )
    assert build_command("set_delayed_heat", "09:00", now=local_now) == (
        f"VD{int(tomorrow.timestamp())}"
    )
    for value in (1796200000, 1796204442 + 86400, "25:00", "soon", None):
        with pytest.raises(ValueError):
            build_command("set_delayed_heat", value, now=now)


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
