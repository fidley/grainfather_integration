"""Entities for Grainfather brewing equipment profiles (e.g. G40)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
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
from .equipment_mqtt import OFFLINE_AFTER_SECONDS, GrainfatherRawMqttState
from .g40 import (
    G40_BINARY_SENSORS,
    G40_SENSORS,
    G40BinarySensorDescription,
    G40SensorDescription,
    describe_command,
    temperature_unit,
)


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
        self._key = key
        self._attr_name = name
        self._attr_unique_id = f"{entry.entry_id}_equipment_{equipment_id}_{key}"

    def _extra_attributes(self) -> dict[str, Any] | None:
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Fixed keys let the dashboard card find each entity of a device.
        return {
            **(self._extra_attributes() or {}),
            "grainfather_entity_type": "brewing_equipment",
            "grainfather_measurement": self._key,
            "equipment_id": self._equipment_id,
        }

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

    def _extra_attributes(self) -> dict[str, Any] | None:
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

    def _extra_attributes(self) -> dict[str, Any] | None:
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

    def _extra_attributes(self) -> dict[str, Any] | None:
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

    def _extra_attributes(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        if state is None:
            return None
        return {
            "chip_id": state.chip_id,
            "broker": state.broker,
            "last_error": state.last_error,
            "primary_broker_error": state.primary_error,
            "last_topic": state.last_topic,
            "last_message_at": (
                state.last_message_at.isoformat() if state.last_message_at else None
            ),
            "message_count": state.message_count,
            "messages": state.messages,
            "last_event": state.last_event,
            "last_event_at": (
                state.last_event_at.isoformat() if state.last_event_at else None
            ),
            "last_command": state.last_command,
            "sent_command": state.sent_command,
            "sent_command_at": (
                state.sent_command_at.isoformat() if state.sent_command_at else None
            ),
            "sent_command_count": state.sent_command_count,
            "controller_online": state.online(),
            "controller_last_seen_at": (
                state.last_seen_at.isoformat() if state.last_seen_at else None
            ),
            "offline_after_seconds": OFFLINE_AFTER_SECONDS,
            "timer_paused_remaining": state.timer_paused_remaining,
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

    def _extra_attributes(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        if state is None or state.last_topic is None:
            return None
        message = state.messages.get(state.last_topic, {})
        return {
            "topic": state.last_topic,
            "received_at": message.get("received_at"),
            "payload": message.get("payload"),
        }


class GrainfatherG40Entity(GrainfatherEquipmentEntity):
    """Value decoded from the latest G40 MQTT event."""

    @property
    def available(self) -> bool:
        # Hide the last event's values once the controller is offline.
        state = self._mqtt_state()
        return super().available and (state is None or state.online() is not False)

    def _event(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        return state.last_event if state else None

    def _extra_attributes(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        if state is None or state.last_event_at is None:
            return None
        return {"received_at": state.last_event_at.isoformat()}


class GrainfatherG40Sensor(GrainfatherG40Entity, SensorEntity):
    def __init__(
        self, coordinator, entry, equipment_id: int, description: G40SensorDescription
    ) -> None:
        super().__init__(
            coordinator, entry, equipment_id, f"g40_{description.key}", description.name
        )
        self._description = description
        self._attr_device_class = description.device_class
        self._attr_state_class = description.state_class
        self._attr_options = description.options
        self._attr_entity_category = description.entity_category
        self._attr_suggested_display_precision = (
            description.suggested_display_precision
        )
        if not description.temperature:
            self._attr_native_unit_of_measurement = description.unit

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self._description.temperature:
            return temperature_unit(self._event())
        return self._description.unit

    @property
    def native_value(self) -> Any:
        event = self._event()
        return self._description.value_fn(event) if event is not None else None


class GrainfatherG40BinarySensor(GrainfatherG40Entity, BinarySensorEntity):
    def __init__(
        self,
        coordinator,
        entry,
        equipment_id: int,
        description: G40BinarySensorDescription,
    ) -> None:
        super().__init__(
            coordinator, entry, equipment_id, f"g40_{description.key}", description.name
        )
        self._description = description
        self._attr_device_class = description.device_class

    @property
    def is_on(self) -> bool | None:
        event = self._event()
        return self._description.value_fn(event) if event is not None else None


class GrainfatherG40OnlineBinarySensor(GrainfatherEquipmentEntity, BinarySensorEntity):
    """Whether the G40 controller itself is online (needs Live MQTT)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(
            coordinator, entry, equipment_id, "g40_online", "Controller Online"
        )

    @property
    def is_on(self) -> bool | None:
        state = self._mqtt_state()
        return state.online() if state else None

    def _extra_attributes(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        if state is None:
            return None
        return {
            "last_seen_at": (
                state.last_seen_at.isoformat() if state.last_seen_at else None
            ),
            "status_payload": state.device_online,
        }


class GrainfatherG40LastCommandSensor(GrainfatherEquipmentEntity, SensorEntity):
    """Raw command another client (the app) sent, e.g. "T26.00" or "L1"."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry, equipment_id: int) -> None:
        super().__init__(
            coordinator, entry, equipment_id, "g40_last_command", "Last App Command"
        )

    @property
    def native_value(self) -> str | None:
        state = self._mqtt_state()
        if state is None or state.last_command is None:
            return None
        # HA states are limited to 255 characters; full text is in attributes.
        return state.last_command[:255]

    def _extra_attributes(self) -> dict[str, Any] | None:
        state = self._mqtt_state()
        if state is None or state.last_command is None:
            return None
        return {
            "received_at": (
                state.last_command_at.isoformat() if state.last_command_at else None
            ),
            "command": state.last_command,
            **(describe_command(state.last_command) or {}),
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
        candidates: list[SensorEntity] = [
            cls(coordinator, entry, profile.equipment_id) for cls in classes
        ]
        if supports_live_mqtt(profile):
            candidates.append(
                GrainfatherG40LastCommandSensor(
                    coordinator, entry, profile.equipment_id
                )
            )
            candidates.extend(
                GrainfatherG40Sensor(
                    coordinator, entry, profile.equipment_id, description
                )
                for description in G40_SENSORS
            )
        for entity in candidates:
            if entity.unique_id in known_unique_ids:
                continue
            known_unique_ids.add(entity.unique_id)
            entities.append(entity)
    return entities


def build_equipment_binary_sensors(
    coordinator: GrainfatherDataUpdateCoordinator,
    entry: ConfigEntry,
    known_unique_ids: set[str],
) -> list[BinarySensorEntity]:
    entities: list[BinarySensorEntity] = []
    for profile in coordinator.data.brewing_equipment:
        if profile.equipment_id is None or not supports_live_mqtt(profile):
            continue
        candidates: list[BinarySensorEntity] = [
            GrainfatherG40OnlineBinarySensor(coordinator, entry, profile.equipment_id)
        ]
        candidates.extend(
            GrainfatherG40BinarySensor(
                coordinator, entry, profile.equipment_id, description
            )
            for description in G40_BINARY_SENSORS
        )
        for entity in candidates:
            if entity.unique_id in known_unique_ids:
                continue
            known_unique_ids.add(entity.unique_id)
            entities.append(entity)
    return entities
