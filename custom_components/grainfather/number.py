from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import (
    GrainfatherBrewSession,
    brew_session_device_identifier,
    brew_session_display_name,
    brew_session_unique_fragment,
)
from .const import (
    DEVICE_MANUFACTURER,
    DOMAIN,
    MODEL_BREW_SESSION,
)
from .coordinator import GrainfatherDataUpdateCoordinator

_MINUTES_PER_HOUR = 60


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: GrainfatherDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_unique_ids: set[str] = set()

    entities = _build_number_entities(coordinator, entry, known_unique_ids)
    async_add_entities(entities)

    def _async_handle_coordinator_update() -> None:
        new_entities = _build_number_entities(coordinator, entry, known_unique_ids)
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(
        coordinator.async_add_listener(_async_handle_coordinator_update)
    )


def _build_number_entities(
    coordinator: GrainfatherDataUpdateCoordinator,
    entry: ConfigEntry,
    known_unique_ids: set[str],
) -> list[NumberEntity]:
    entities: list[NumberEntity] = []

    for session in coordinator.data.brew_sessions:
        session_fragment = brew_session_unique_fragment(session)
        for step_index in range(len(session.fermentation_steps)):
            duration_unique_id = (
                f"{entry.entry_id}_session_{session_fragment}_"
                f"step_{step_index}_duration"
            )
            if duration_unique_id not in known_unique_ids:
                known_unique_ids.add(duration_unique_id)
                entities.append(
                    GrainfatherFermentationStepDurationNumber(
                        coordinator,
                        entry,
                        session.batch_id,
                        session_fragment,
                        step_index,
                    )
                )

            temperature_unique_id = (
                f"{entry.entry_id}_session_{session_fragment}_"
                f"step_{step_index}_temperature"
            )
            if temperature_unique_id not in known_unique_ids:
                known_unique_ids.add(temperature_unique_id)
                entities.append(
                    GrainfatherFermentationStepTemperatureNumber(
                        coordinator,
                        entry,
                        session.batch_id,
                        session_fragment,
                        step_index,
                    )
                )

            finish_temperature_unique_id = (
                f"{entry.entry_id}_session_{session_fragment}_"
                f"step_{step_index}_finish_temperature"
            )
            if finish_temperature_unique_id not in known_unique_ids:
                known_unique_ids.add(finish_temperature_unique_id)
                entities.append(
                    GrainfatherFermentationStepFinishTemperatureNumber(
                        coordinator,
                        entry,
                        session.batch_id,
                        session_fragment,
                        step_index,
                    )
                )

    return entities


class GrainfatherFermentationStepDurationNumber(
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    NumberEntity,
):
    _attr_native_min_value = 1.0
    _attr_native_max_value = 1440.0  # 60 days in hours
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        batch_id: int | str | None,
        session_unique_fragment: str,
        step_index: int,
    ) -> None:
        super().__init__(coordinator)
        self._batch_id = batch_id
        self._step_index = step_index
        self._attr_has_entity_name = True
        self._attr_unique_id = (
            f"{entry.entry_id}_session_{session_unique_fragment}_"
            f"step_{step_index}_duration"
        )

    @property
    def _session(self) -> GrainfatherBrewSession | None:
        for session in self.coordinator.data.brew_sessions:
            if str(session.batch_id) == str(self._batch_id):
                return session
        return None

    @property
    def available(self) -> bool:
        session = self._session
        if session is None:
            return False
        return self._step_index < len(session.fermentation_steps)

    @property
    def name(self) -> str:
        session = self._session
        if session is not None and self._step_index < len(session.fermentation_steps):
            step = session.fermentation_steps[self._step_index]
            step_name = step.name or f"Step {self._step_index + 1}"
            return f"{step_name} duration"
        return f"Step {self._step_index + 1} duration"

    @property
    def device_info(self) -> DeviceInfo | None:
        session = self._session
        if session is None:
            return None
        return DeviceInfo(
            identifiers={(DOMAIN, brew_session_device_identifier(session))},
            name=brew_session_display_name(session),
            manufacturer=DEVICE_MANUFACTURER,
            model=MODEL_BREW_SESSION,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | None:
        session = self._session
        if session is None or self._step_index >= len(session.fermentation_steps):
            return None
        duration_minutes = session.fermentation_steps[self._step_index].duration
        if duration_minutes is None:
            return None
        return round(duration_minutes / _MINUTES_PER_HOUR, 1)

    async def async_set_native_value(self, value: float) -> None:
        session = self._session
        if session is None:
            raise HomeAssistantError("Brew session not found")
        if self._step_index >= len(session.fermentation_steps):
            raise HomeAssistantError(
                f"Step index {self._step_index} is out of range for this session"
            )
        if session.recipe_id is None or session.batch_id is None:
            raise HomeAssistantError(
                "Cannot resolve recipe_id or batch_id for this session"
            )
        duration_minutes = int(round(value * _MINUTES_PER_HOUR))
        await self.coordinator.api.async_set_fermentation_step_duration(
            session.recipe_id,
            int(session.batch_id),
            self._step_index,
            duration_minutes,
        )
        self.coordinator.note_user_action()


class GrainfatherFermentationStepTemperatureNumber(
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    NumberEntity,
):
    _attr_native_min_value = -10.0
    _attr_native_max_value = 50.0
    _attr_native_step = 0.1
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        batch_id: int | str | None,
        session_unique_fragment: str,
        step_index: int,
    ) -> None:
        super().__init__(coordinator)
        self._batch_id = batch_id
        self._step_index = step_index
        self._attr_has_entity_name = True
        self._attr_unique_id = (
            f"{entry.entry_id}_session_{session_unique_fragment}_"
            f"step_{step_index}_temperature"
        )

    @property
    def _session(self) -> GrainfatherBrewSession | None:
        for session in self.coordinator.data.brew_sessions:
            if str(session.batch_id) == str(self._batch_id):
                return session
        return None

    @property
    def available(self) -> bool:
        session = self._session
        if session is None:
            return False
        return self._step_index < len(session.fermentation_steps)

    @property
    def name(self) -> str:
        session = self._session
        if session is not None and self._step_index < len(session.fermentation_steps):
            step = session.fermentation_steps[self._step_index]
            step_name = step.name or f"Step {self._step_index + 1}"
            return f"{step_name} temperature"
        return f"Step {self._step_index + 1} temperature"

    @property
    def device_info(self) -> DeviceInfo | None:
        session = self._session
        if session is None:
            return None
        return DeviceInfo(
            identifiers={(DOMAIN, brew_session_device_identifier(session))},
            name=brew_session_display_name(session),
            manufacturer=DEVICE_MANUFACTURER,
            model=MODEL_BREW_SESSION,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | None:
        session = self._session
        if session is None or self._step_index >= len(session.fermentation_steps):
            return None
        return session.fermentation_steps[self._step_index].temperature

    async def async_set_native_value(self, value: float) -> None:
        session = self._session
        if session is None:
            raise HomeAssistantError("Brew session not found")
        if self._step_index >= len(session.fermentation_steps):
            raise HomeAssistantError(
                f"Step index {self._step_index} is out of range for this session"
            )
        if session.recipe_id is None or session.batch_id is None:
            raise HomeAssistantError(
                "Cannot resolve recipe_id or batch_id for this session"
            )
        await self.coordinator.api.async_set_fermentation_step_duration(
            session.recipe_id,
            int(session.batch_id),
            self._step_index,
            temperature=float(value),
        )
        self.coordinator.note_user_action()


class GrainfatherFermentationStepFinishTemperatureNumber(
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    NumberEntity,
):
    _attr_native_min_value = -10.0
    _attr_native_max_value = 50.0
    _attr_native_step = 0.1
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        batch_id: int | str | None,
        session_unique_fragment: str,
        step_index: int,
    ) -> None:
        super().__init__(coordinator)
        self._batch_id = batch_id
        self._step_index = step_index
        self._attr_has_entity_name = True
        self._attr_unique_id = (
            f"{entry.entry_id}_session_{session_unique_fragment}_"
            f"step_{step_index}_finish_temperature"
        )

    @property
    def _session(self) -> GrainfatherBrewSession | None:
        for session in self.coordinator.data.brew_sessions:
            if str(session.batch_id) == str(self._batch_id):
                return session
        return None

    @property
    def available(self) -> bool:
        session = self._session
        if session is None:
            return False
        return self._step_index < len(session.fermentation_steps)

    @property
    def name(self) -> str:
        session = self._session
        if session is not None and self._step_index < len(session.fermentation_steps):
            step = session.fermentation_steps[self._step_index]
            step_name = step.name or f"Step {self._step_index + 1}"
            return f"{step_name} finish temperature"
        return f"Step {self._step_index + 1} finish temperature"

    @property
    def device_info(self) -> DeviceInfo | None:
        session = self._session
        if session is None:
            return None
        return DeviceInfo(
            identifiers={(DOMAIN, brew_session_device_identifier(session))},
            name=brew_session_display_name(session),
            manufacturer=DEVICE_MANUFACTURER,
            model=MODEL_BREW_SESSION,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | None:
        session = self._session
        if session is None or self._step_index >= len(session.fermentation_steps):
            return None
        return session.fermentation_steps[self._step_index].finish_temperature

    async def async_set_native_value(self, value: float) -> None:
        session = self._session
        if session is None:
            raise HomeAssistantError("Brew session not found")
        if self._step_index >= len(session.fermentation_steps):
            raise HomeAssistantError(
                f"Step index {self._step_index} is out of range for this session"
            )
        if session.recipe_id is None or session.batch_id is None:
            raise HomeAssistantError(
                "Cannot resolve recipe_id or batch_id for this session"
            )
        await self.coordinator.api.async_set_fermentation_step_duration(
            session.recipe_id,
            int(session.batch_id),
            self._step_index,
            finish_temperature=float(value),
            set_finish_temperature=True,
        )
        self.coordinator.note_user_action()
