"""Entities for Grainfather brewing equipment profiles (e.g. G40)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import GrainfatherBrewingEquipment, GrainfatherSystemEquipmentProfile
from .const import (
    DEVICE_MANUFACTURER,
    DOMAIN,
    MODEL_BREWING_EQUIPMENT,
    SYSTEM_EQUIPMENT_PROFILE_G40,
)
from .coordinator import GrainfatherDataUpdateCoordinator
from .equipment_mqtt import GrainfatherRawMqttState


def supports_live_mqtt(profile: GrainfatherBrewingEquipment) -> bool:
    """Live MQTT is only offered for a G40 that has a paired controller chip."""
    return bool(profile.esp_chip_id) and (
        profile.system_equipment_profile_id == SYSTEM_EQUIPMENT_PROFILE_G40
    )


def equipment_device_info(
    profile: GrainfatherBrewingEquipment,
    system_profile: GrainfatherSystemEquipmentProfile | None = None,
) -> DeviceInfo:
    info = DeviceInfo(
        identifiers={(DOMAIN, f"equipment_{profile.equipment_id}")},
        name=profile.name or f"Brewing Equipment {profile.equipment_id}",
        manufacturer=DEVICE_MANUFACTURER,
        # Static model: card filters match on it. The system type goes to model_id.
        model=MODEL_BREWING_EQUIPMENT,
        entry_type=DeviceEntryType.SERVICE,
    )
    if system_profile is not None and system_profile.name:
        info["model_id"] = system_profile.name
    return info


class GrainfatherEquipmentEntity(CoordinatorEntity[GrainfatherDataUpdateCoordinator]):
    """Base entity bound to one equipment profile by its Grainfather ID."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        equipment_id: int,
        key: str,
        name: str,
    ) -> None:
        super().__init__(coordinator)
        self._equipment_id = equipment_id
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_equipment_{equipment_id}_{key}"

    @property
    def profile(self) -> GrainfatherBrewingEquipment | None:
        return next(
            (
                profile
                for profile in self.coordinator.data.brewing_equipment
                if profile.equipment_id == self._equipment_id
            ),
            None,
        )

    @property
    def system_profile(self) -> GrainfatherSystemEquipmentProfile | None:
        profile = self.profile
        if profile is None or profile.system_equipment_profile_id is None:
            return None
        return self.coordinator.data.system_equipment_profiles.get(
            profile.system_equipment_profile_id
        )

    @property
    def available(self) -> bool:
        return super().available and self.profile is not None

    @property
    def device_info(self) -> DeviceInfo | None:
        profile = self.profile
        return equipment_device_info(profile, self.system_profile) if profile else None

    def _mqtt_state(self) -> GrainfatherRawMqttState | None:
        profile = self.profile
        if profile is None or not supports_live_mqtt(profile):
            return None
        subscriber = self.coordinator.equipment_mqtt.get(profile.esp_chip_id)
        return subscriber.state if subscriber else None


class GrainfatherEquipmentProfileSensor(GrainfatherEquipmentEntity, SensorEntity):
    """Profile name as state; every field from /2/equipment as attributes."""

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(
            coordinator, entry, equipment_id, "profile", "Equipment Profile"
        )

    @property
    def native_value(self) -> str | None:
        profile = self.profile
        return profile.name if profile else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        profile = self.profile
        if profile is None:
            return None
        system_profile = self.system_profile
        return {
            "grainfather_entity_type": "brewing_equipment",
            **profile.raw_payload,
            "system_equipment_profile_name": (
                system_profile.name if system_profile else None
            ),
            "system_equipment_profile_brand": (
                system_profile.brand if system_profile else None
            ),
            "live_mqtt_supported": supports_live_mqtt(profile),
        }


class GrainfatherEquipmentSystemSensor(GrainfatherEquipmentEntity, SensorEntity):
    """Catalog type of the equipment (e.g. "Grainfather G40")."""

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(
            coordinator, entry, equipment_id, "system_profile", "Brewing System"
        )

    @property
    def native_value(self) -> str | None:
        system_profile = self.system_profile
        return system_profile.name if system_profile else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        system_profile = self.system_profile
        if system_profile is None:
            return None
        return dict(system_profile.raw_payload)


class GrainfatherEquipmentChipIdSensor(GrainfatherEquipmentEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(
            coordinator, entry, equipment_id, "chip_id", "Controller Chip ID"
        )

    @property
    def native_value(self) -> str | None:
        profile = self.profile
        return profile.esp_chip_id if profile else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        profile = self.profile
        if profile is None:
            return None
        return {
            "controller_type_id": profile.controller_type_id,
            "particle_device_id": profile.particle_device_id,
        }


class GrainfatherEquipmentMqttStatusSensor(GrainfatherEquipmentEntity, SensorEntity):
    """Passive MQTT status, with the latest payload per topic as attributes."""

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(coordinator, entry, equipment_id, "mqtt_status", "MQTT Status")

    @property
    def native_value(self) -> str:
        state = self._mqtt_state()
        return "off" if state is None else state.status

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        if state is None:
            return None
        return {
            "chip_id": state.chip_id,
            "broker": state.broker,
            "last_error": state.last_error,
            "last_topic": state.last_topic,
            "last_message_at": (
                state.last_message_at.isoformat() if state.last_message_at else None
            ),
            "message_count": state.message_count,
            "messages": state.messages,
        }


class GrainfatherEquipmentMqttLastMessageSensor(
    GrainfatherEquipmentEntity, SensorEntity
):
    """Topic of the most recent message; its payload is in the attributes."""

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(
            coordinator, entry, equipment_id, "mqtt_last_message", "MQTT Last Message"
        )

    @property
    def native_value(self) -> str | None:
        state = self._mqtt_state()
        return state.last_topic if state else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        if state is None or state.last_topic is None:
            return None
        message = state.messages.get(state.last_topic, {})
        return {
            "topic": state.last_topic,
            "received_at": message.get("received_at"),
            "payload": message.get("payload"),
        }


def build_equipment_sensors(
    coordinator: GrainfatherDataUpdateCoordinator,
    entry: ConfigEntry,
    known_unique_ids: set[str],
) -> list[SensorEntity]:
    entities: list[SensorEntity] = []
    for profile in coordinator.data.brewing_equipment:
        if profile.equipment_id is None:
            continue
        classes: list[type[GrainfatherEquipmentEntity]] = [
            GrainfatherEquipmentProfileSensor,
            GrainfatherEquipmentSystemSensor,
            GrainfatherEquipmentChipIdSensor,
        ]
        if supports_live_mqtt(profile):
            classes += [
                GrainfatherEquipmentMqttStatusSensor,
                GrainfatherEquipmentMqttLastMessageSensor,
            ]
        for cls in classes:
            entity = cls(coordinator, entry, profile.equipment_id)
            if entity.unique_id in known_unique_ids:
                continue
            known_unique_ids.add(entity.unique_id)
            entities.append(entity)
    return entities
