"""On-demand switches for read-only brewing equipment MQTT."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity

from .const import DOMAIN
from .coordinator import GrainfatherDataUpdateCoordinator
from .equipment import GrainfatherEquipmentEntity, supports_live_mqtt


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: GrainfatherDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_unique_ids: set[str] = set()

    def _build() -> list[SwitchEntity]:
        entities: list[SwitchEntity] = []
        for profile in coordinator.data.brewing_equipment:
            if profile.equipment_id is None or not supports_live_mqtt(profile):
                continue
            for cls in (
                GrainfatherEquipmentMqttSwitch,
                GrainfatherG40RemoteControlSwitch,
            ):
                entity = cls(coordinator, entry, profile.equipment_id)
                if entity.unique_id not in known_unique_ids:
                    known_unique_ids.add(entity.unique_id)
                    entities.append(entity)
        return entities

    async_add_entities(_build())

    @callback
    def _async_handle_coordinator_update() -> None:
        if new_entities := _build():
            async_add_entities(new_entities)

    entry.async_on_unload(
        coordinator.async_add_listener(_async_handle_coordinator_update)
    )


class GrainfatherEquipmentMqttSwitch(
    GrainfatherEquipmentEntity, SwitchEntity, RestoreEntity
):
    """Subscribe to the equipment's MQTT topics while on. Off by default.

    The subscription is passive: nothing is ever published to the controller.
    """

    _attr_icon = "mdi:access-point-network"

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(coordinator, entry, equipment_id, "mqtt", "Live MQTT")
        self._enabled = False
        self._chip_id: str | None = None

    @property
    def is_on(self) -> bool:
        return self._enabled

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) and last.state == STATE_ON:
            self._enabled = True
            await self._async_sync_subscription()
            # Paused events lack the remaining time; bring back what was
            # known before the restart.
            extra = await self.async_get_last_extra_data()
            snapshot = extra.as_dict() if extra else {}
            state = self._mqtt_state()
            if state is not None and snapshot.get("chip_id") == state.chip_id:
                state.restore_timer(snapshot)
                self.coordinator.async_update_listeners()

    @property
    def extra_restore_state_data(self) -> RestoredExtraData | None:
        state = self._mqtt_state()
        snapshot = state.timer_snapshot() if state else None
        if snapshot is None:
            return None
        return RestoredExtraData({"chip_id": state.chip_id, **snapshot})

    async def async_will_remove_from_hass(self) -> None:
        await self._async_stop()
        await super().async_will_remove_from_hass()

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._enabled = True
        await self._async_sync_subscription()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._enabled = False
        await self._async_stop()
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        profile = self.profile
        wanted = (
            profile.esp_chip_id if profile and supports_live_mqtt(profile) else None
        )
        if self._enabled and wanted != self._chip_id:
            self.hass.async_create_task(self._async_sync_subscription())
        super()._handle_coordinator_update()

    async def _async_sync_subscription(self) -> None:
        """Run the subscriber for the profile's current chip ID."""
        profile = self.profile
        chip_id = (
            profile.esp_chip_id if profile and supports_live_mqtt(profile) else None
        )
        if self._chip_id and self._chip_id != chip_id:
            await self._async_stop()
        if chip_id:
            self.coordinator.async_start_equipment_mqtt(chip_id)
            self._chip_id = chip_id

    async def _async_stop(self) -> None:
        if self._chip_id:
            await self.coordinator.async_stop_equipment_mqtt(self._chip_id)
            self._chip_id = None


class GrainfatherG40RemoteControlSwitch(
    GrainfatherEquipmentEntity, SwitchEntity, RestoreEntity
):
    """Allow Home Assistant to send commands to the G40. Off by default."""

    _attr_icon = "mdi:remote"

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(coordinator, entry, equipment_id, "control", "Remote Control")

    @property
    def is_on(self) -> bool:
        return self._equipment_id in self.coordinator.g40_control_enabled

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) and last.state == STATE_ON:
            self.coordinator.g40_control_enabled.add(self._equipment_id)

    async def async_will_remove_from_hass(self) -> None:
        self.coordinator.g40_control_enabled.discard(self._equipment_id)
        await super().async_will_remove_from_hass()

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.coordinator.g40_control_enabled.add(self._equipment_id)
        self.coordinator.async_update_listeners()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.g40_control_enabled.discard(self._equipment_id)
        self.coordinator.async_update_listeners()
