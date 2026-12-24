from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_call_later
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    GrainfatherApiClient,
    GrainfatherApiError,
    GrainfatherAuthenticationError,
    GrainfatherSnapshot,
)
from .const import (
    BREW_SESSION_STATUS_COMPLETED,
    CONF_ACTIVE_SCAN_INTERVAL,
    CONF_INCLUDE_COMPLETED_SESSIONS,
    CONF_SCAN_INTERVAL,
    DEFAULT_ACTIVE_SCAN_INTERVAL,
    DEFAULT_INCLUDE_COMPLETED_SESSIONS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    POLL_BOOST_SECONDS,
    SYSTEM_EQUIPMENT_PROFILE_G40,
)
from .equipment_mqtt import GrainfatherRawMqttSubscriber
from .esp_mqtt import GrainfatherEspMqttSubscriber
from .esp_runtime import GrainfatherEspRuntimeStore
from .polling import (
    _clamp_interval,
    compute_update_interval,
    is_boost_active,
    snapshot_is_active,
)

__all__ = [
    "GrainfatherDataUpdateCoordinator",
    "compute_update_interval",
    "snapshot_is_active",
]

LOGGER = logging.getLogger(__name__)


class GrainfatherDataUpdateCoordinator(DataUpdateCoordinator[GrainfatherSnapshot]):
    def __init__(
        self,
        hass: HomeAssistant,
        api: GrainfatherApiClient,
        entry: ConfigEntry,
    ) -> None:
        self._idle_interval = _clamp_interval(
            entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        self._active_interval = _clamp_interval(
            entry.options.get(CONF_ACTIVE_SCAN_INTERVAL, DEFAULT_ACTIVE_SCAN_INTERVAL)
        )
        self._boost_until: datetime | None = None
        super().__init__(
            hass,
            logger=LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=self._idle_interval),
        )
        self.api = api
        self.entry = entry
        self.esp_runtime = GrainfatherEspRuntimeStore()
        self.esp_mqtt_subscriber: GrainfatherEspMqttSubscriber | None = None
        # On-demand MQTT for brewing equipment, keyed by chip ID.
        self.equipment_mqtt: dict[str, GrainfatherRawMqttSubscriber] = {}
        # Equipment IDs whose "Remote Control" switch is on.
        self.g40_control_enabled: set[int] = set()

    async def async_send_g40_command(
        self, equipment_id: int, action: str, value: Any = None
    ) -> str:
        """Send one allowed action to a G40, if remote control is enabled."""
        profile = next(
            (
                item
                for item in self.data.brewing_equipment
                if item.equipment_id == equipment_id
            ),
            None,
        )
        if profile is None:
            raise HomeAssistantError(f"Brewing equipment {equipment_id} not found")
        if profile.system_equipment_profile_id != SYSTEM_EQUIPMENT_PROFILE_G40:
            raise HomeAssistantError("Commands are only supported for a G40")
        if equipment_id not in self.g40_control_enabled:
            raise HomeAssistantError(
                "Remote control is off; turn on the G40 Remote Control switch"
            )
        subscriber = self.equipment_mqtt.get(profile.esp_chip_id or "")
        if subscriber is None or not subscriber.running:
            raise HomeAssistantError("Turn on Live MQTT for this G40 first")
        try:
            return await subscriber.async_send_command(action, value)
        except (ConnectionError, ValueError) as err:
            raise HomeAssistantError(str(err)) from err

    def async_start_equipment_mqtt(self, chip_id: str) -> GrainfatherRawMqttSubscriber:
        """Start (or return) the passive MQTT subscriber for a chip."""
        subscriber = self.equipment_mqtt.get(chip_id)
        if subscriber is not None and subscriber.running:
            return subscriber
        user_id = self.data.account.user_id if self.data else None
        if not user_id:
            raise HomeAssistantError("Grainfather account user ID is not known yet")

        def _on_message(topic: str, payload: Any) -> None:
            message = subscriber.state.messages.get(topic, {})
            self.hass.bus.async_fire(
                f"{DOMAIN}_mqtt_message",
                {
                    "chip_id": chip_id,
                    "topic": topic,
                    "payload": payload,
                    "broker": subscriber.state.broker,
                    "qos": message.get("qos"),
                    "retain": message.get("retain"),
                    "raw": message.get("raw"),
                    "from_home_assistant": message.get("from_home_assistant"),
                },
            )

        subscriber = GrainfatherRawMqttSubscriber(
            user_id=user_id,
            chip_id=chip_id,
            on_update=self.async_update_listeners,
            on_message=_on_message,
        )
        self.equipment_mqtt[chip_id] = subscriber
        subscriber.start()
        return subscriber

    async def async_stop_equipment_mqtt(self, chip_id: str | None = None) -> None:
        """Stop one passive subscriber, or all of them when chip_id is None."""
        chip_ids = list(self.equipment_mqtt) if chip_id is None else [chip_id]
        for key in chip_ids:
            subscriber = self.equipment_mqtt.pop(key, None)
            if subscriber is not None:
                await subscriber.async_stop()
        self.async_update_listeners()

    def note_user_action(self) -> None:
        """Record a user action: boost the poll cadence and refresh immediately."""
        self._boost_until = datetime.now(UTC) + timedelta(seconds=POLL_BOOST_SECONDS)
        self.hass.async_create_task(self.async_request_refresh())

    def note_status_change(self, batch_id: int | str | None, status: int) -> None:
        """Show a just-saved brew session status straight away.

        Grainfather's list endpoint can still return the old status for a moment
        after the PUT, so patch the cached snapshot now and re-poll a little later
        instead of overwriting it with a stale immediate refresh.
        """
        snapshot = self.data
        if snapshot is not None and batch_id is not None:
            sessions = tuple(
                replace(session, status=status)
                if session.batch_id is not None
                and str(session.batch_id) == str(batch_id)
                else session
                for session in snapshot.brew_sessions
            )
            patched = replace(snapshot, brew_sessions=sessions)
            include_completed = self.entry.options.get(
                CONF_INCLUDE_COMPLETED_SESSIONS,
                DEFAULT_INCLUDE_COMPLETED_SESSIONS,
            )
            if not include_completed:
                patched = _without_completed_sessions(patched)
            self.async_set_updated_data(patched)

        self._boost_until = datetime.now(UTC) + timedelta(seconds=POLL_BOOST_SECONDS)

        async def _refresh(_now: datetime) -> None:
            await self.async_request_refresh()

        async_call_later(self.hass, 4, _refresh)

    async def _async_update_data(self) -> GrainfatherSnapshot:
        try:
            snapshot = await self.api.async_get_snapshot()
            include_completed = self.entry.options.get(
                CONF_INCLUDE_COMPLETED_SESSIONS,
                DEFAULT_INCLUDE_COMPLETED_SESSIONS,
            )
            if not include_completed:
                snapshot = _without_completed_sessions(snapshot)
            LOGGER.debug(
                "Refreshed Grainfather snapshot: %s sessions, %s fermentation devices",
                len(snapshot.brew_sessions),
                len(snapshot.fermentation_devices),
            )
            self._reschedule(snapshot)
            return snapshot
        except GrainfatherAuthenticationError as err:
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except GrainfatherApiError as err:
            raise UpdateFailed(f"Unable to fetch Grainfather data: {err}") from err

    def _reschedule(self, snapshot: GrainfatherSnapshot) -> None:
        """Pick the next poll interval based on activity and any active boost."""
        now = datetime.now(UTC)
        boosted = is_boost_active(self._boost_until, now)
        self.update_interval = compute_update_interval(
            snapshot,
            self._active_interval,
            self._idle_interval,
            boosted=boosted,
            now=now,
        )


def _without_completed_sessions(snapshot: GrainfatherSnapshot) -> GrainfatherSnapshot:
    filtered_sessions = tuple(
        session
        for session in snapshot.brew_sessions
        if session.status != BREW_SESSION_STATUS_COMPLETED
    )

    remaining_batch_ids = {
        int(session.batch_id)
        for session in filtered_sessions
        if session.batch_id is not None and str(session.batch_id).isdigit()
    }
    filtered_history_by_batch_id = {
        batch_id: points
        for batch_id, points in snapshot.brew_session_history_by_batch_id.items()
        if batch_id in remaining_batch_ids
    }

    return GrainfatherSnapshot(
        account=snapshot.account,
        brew_sessions=filtered_sessions,
        fermentation_devices=snapshot.fermentation_devices,
        accessory_devices=snapshot.accessory_devices,
        brewing_equipment=snapshot.brewing_equipment,
        system_equipment_profiles=snapshot.system_equipment_profiles,
        fermentation_history_by_device_id=snapshot.fermentation_history_by_device_id,
        brew_session_history_by_batch_id=filtered_history_by_batch_id,
    )
