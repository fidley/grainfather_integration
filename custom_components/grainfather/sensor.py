from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature, UnitOfTime, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import (
    GrainfatherBrewSession,
    GrainfatherFermentationDevice,
    GrainfatherHistoryPoint,
    GrainfatherSnapshot,
    brew_session_device_identifier,
    brew_session_display_name,
    brew_session_title,
    brew_session_unique_fragment,
    serialize_recipe_ingredients,
)
from .const import (
    ACTIVE_BREW_SESSION_STATUSES,
    BREW_SESSION_STATUS_NAME_BY_CODE,
    CONF_DEFAULT_DENSITY_UNIT,
    DEFAULT_DENSITY_UNIT,
    DEVICE_MANUFACTURER,
    DOMAIN,
    MODEL_BREW_SESSION,
    MODEL_FERMENTATION_DEVICE,
)
from .coordinator import GrainfatherDataUpdateCoordinator
from .density import sg_to_plato
from .entity_ids import EnglishEntityIdMixin
from .equipment import build_equipment_sensors
from .esp_runtime import controller_operating_state, event_age_seconds, event_is_fresh
from .history_importer import batch_statistic_id

_MAX_EXPOSED_BATCH_HISTORY_POINTS = 20
_MAX_EXPOSED_DEVICE_HISTORY_POINTS = 5
_MAX_EXPOSED_NOTES_CHARS = 400
_MAX_EXPOSED_INGREDIENTS = 30
_DEVICE_INFO_USES_VIA_DEVICE_ID = "via_device_id" in DeviceInfo.__annotations__


@dataclass(frozen=True, kw_only=True)
class GrainfatherSessionSensorDescription(SensorEntityDescription):
    value_fn: Callable[[GrainfatherBrewSession], Any]
    attributes_fn: (
        Callable[[GrainfatherBrewSession, GrainfatherSnapshot], dict[str, Any] | None]
        | None
    ) = None


def _calc_abv(og: float | None, fg: float | None) -> float | None:
    if og is None or fg is None:
        return None
    return round((og - fg) * 131.25, 2)


def _diagnostic(key: str, name: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key, name=name, entity_category=EntityCategory.DIAGNOSTIC
    )


LIVE_CONTROLLER_SENSORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="controller_state",
        name="Controller State",
        device_class=SensorDeviceClass.ENUM,
        options=[
            "idle",
            "heating",
            "cooling",
            "control_inactive",
            "offline",
            "mqtt_disconnected",
            "telemetry_stale",
            "unknown",
        ],
    ),
    SensorEntityDescription(
        key="controller_rssi",
        name="Controller RSSI",
        native_unit_of_measurement="dBm",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="controller_hysteresis",
        name="Controller Hysteresis",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
    ),
    SensorEntityDescription(
        key="controller_temperature_offset",
        name="Controller Temperature Offset",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    _diagnostic("control_mode", "Control Mode Code"),
    _diagnostic("controller_units", "Units Code"),
    _diagnostic("firmware_version", "Firmware Version"),
    _diagnostic("controller_error_code", "Controller Error Code"),
    _diagnostic("controller_ota_status", "OTA Status Code"),
    _diagnostic("session_id", "Controller Session ID"),
    _diagnostic("session_stage", "Controller Session Stage"),
    _diagnostic("stage_end_time", "Controller Stage End Time"),
    _diagnostic("live_mqtt_event_subscription_time", "MQTT Event Subscription Value"),
)


def _plato_from_session(
    session: GrainfatherBrewSession, attr_name: str
) -> float | None:
    return sg_to_plato(getattr(session, attr_name, None))


def _recipe_value(session: GrainfatherBrewSession, attr_name: str) -> Any:
    recipe = session.recipe
    if recipe is None:
        return None
    return getattr(recipe, attr_name, None)


def _raw_first(session: GrainfatherBrewSession, *keys: str) -> Any:
    for key in keys:
        value = session.raw_payload.get(key)
        if value is not None:
            return value
    return None


def _raw_float(session: GrainfatherBrewSession, *keys: str) -> float | None:
    value = _raw_first(session, *keys)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _priming_sugar_attributes(
    session: GrainfatherBrewSession,
    snapshot: GrainfatherSnapshot,
) -> dict[str, Any]:
    del snapshot
    return {
        "priming_sugar_type": _raw_first(session, "priming_sugar_type"),
        "priming_sugar_amount": _raw_float(session, "priming_sugar_amount"),
    }


def _recipe_info_attributes(
    session: GrainfatherBrewSession,
    snapshot: GrainfatherSnapshot,
) -> dict[str, Any]:
    del snapshot
    recipe = session.recipe
    attributes: dict[str, Any] = {
        "grainfather_entity_type": "recipe",
        "recipe_id": recipe.recipe_id if recipe is not None else session.recipe_id,
        "recipe_name": (recipe.name if recipe is not None else None)
        or session.recipe_name,
        "abv": recipe.abv if recipe is not None else None,
        "ibu": recipe.ibu if recipe is not None else None,
        "srm": recipe.srm if recipe is not None else None,
        "og": recipe.og if recipe is not None else None,
        "fg": recipe.fg if recipe is not None else None,
    }
    attributes.update(serialize_recipe_ingredients(recipe, _MAX_EXPOSED_INGREDIENTS))
    return attributes


SESSION_SENSORS: tuple[GrainfatherSessionSensorDescription, ...] = (
    GrainfatherSessionSensorDescription(
        key="batch_number",
        translation_key="session_batch_number",
        value_fn=lambda s: s.batch_number,
        attributes_fn=lambda s, snapshot: _session_batch_number_attributes(s, snapshot),
    ),
    GrainfatherSessionSensorDescription(
        key="abv",
        translation_key="session_abv",
        native_unit_of_measurement="%vol",
        suggested_display_precision=1,
        value_fn=lambda s: _calc_abv(s.original_gravity, s.final_gravity),
    ),
    GrainfatherSessionSensorDescription(
        key="style",
        translation_key="session_style",
        value_fn=lambda s: s.style_name,
    ),
    GrainfatherSessionSensorDescription(
        key="original_gravity",
        translation_key="session_original_gravity",
        suggested_display_precision=4,
        value_fn=lambda s: s.original_gravity,
    ),
    GrainfatherSessionSensorDescription(
        key="original_gravity_plato",
        translation_key="session_original_gravity_plato",
        native_unit_of_measurement="°P",
        suggested_display_precision=1,
        value_fn=lambda s: _plato_from_session(s, "original_gravity"),
    ),
    GrainfatherSessionSensorDescription(
        key="final_gravity",
        translation_key="session_final_gravity",
        suggested_display_precision=4,
        value_fn=lambda s: s.final_gravity,
    ),
    GrainfatherSessionSensorDescription(
        key="final_gravity_plato",
        translation_key="session_final_gravity_plato",
        native_unit_of_measurement="°P",
        suggested_display_precision=1,
        value_fn=lambda s: _plato_from_session(s, "final_gravity"),
    ),
    GrainfatherSessionSensorDescription(
        key="batch_variant_name",
        translation_key="session_batch_variant_name",
        value_fn=lambda s: s.batch_variant_name,
    ),
    GrainfatherSessionSensorDescription(
        key="recipe_image_url",
        translation_key="session_recipe_image_url",
        value_fn=lambda s: s.recipe_image_url,
    ),
    GrainfatherSessionSensorDescription(
        key="target_abv",
        translation_key="session_target_abv",
        native_unit_of_measurement="%vol",
        suggested_display_precision=1,
        value_fn=lambda s: _recipe_value(s, "abv"),
    ),
    GrainfatherSessionSensorDescription(
        key="ibu",
        translation_key="session_ibu",
        native_unit_of_measurement="IBU",
        suggested_display_precision=0,
        value_fn=lambda s: _recipe_value(s, "ibu"),
    ),
    GrainfatherSessionSensorDescription(
        key="color_srm",
        translation_key="session_color_srm",
        native_unit_of_measurement="SRM",
        suggested_display_precision=1,
        value_fn=lambda s: _recipe_value(s, "srm"),
    ),
    GrainfatherSessionSensorDescription(
        key="calories",
        translation_key="session_calories",
        native_unit_of_measurement="kcal",
        suggested_display_precision=0,
        value_fn=lambda s: _recipe_value(s, "calories"),
    ),
    GrainfatherSessionSensorDescription(
        key="batch_size",
        translation_key="session_batch_size",
        native_unit_of_measurement=UnitOfVolume.LITERS,
        device_class=SensorDeviceClass.VOLUME,
        suggested_display_precision=1,
        value_fn=lambda s: _recipe_value(s, "batch_size"),
    ),
    GrainfatherSessionSensorDescription(
        key="boil_time",
        translation_key="session_boil_time",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        value_fn=lambda s: _recipe_value(s, "boil_time"),
    ),
    GrainfatherSessionSensorDescription(
        key="pre_boil_gravity",
        translation_key="session_pre_boil_gravity",
        suggested_display_precision=4,
        value_fn=lambda s: _raw_float(s, "pre_boil_gravity", "preBoilGravity"),
    ),
    GrainfatherSessionSensorDescription(
        key="pre_boil_gravity_plato",
        translation_key="session_pre_boil_gravity_plato",
        native_unit_of_measurement="°P",
        suggested_display_precision=1,
        value_fn=lambda s: sg_to_plato(
            _raw_float(s, "pre_boil_gravity", "preBoilGravity")
        ),
    ),
    GrainfatherSessionSensorDescription(
        key="conditioning_temperature",
        translation_key="session_conditioning_temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        suggested_display_precision=1,
        value_fn=lambda s: _raw_float(
            s, "conditioning_temperature", "conditioningTemperature"
        ),
    ),
    GrainfatherSessionSensorDescription(
        key="conditioning_duration",
        translation_key="session_conditioning_duration",
        native_unit_of_measurement=UnitOfTime.DAYS,
        device_class=SensorDeviceClass.DURATION,
        value_fn=lambda s: _raw_float(
            s, "conditioning_duration", "conditioningDuration"
        ),
    ),
    GrainfatherSessionSensorDescription(
        key="ferment_volume",
        translation_key="session_ferment_volume",
        native_unit_of_measurement=UnitOfVolume.LITERS,
        device_class=SensorDeviceClass.VOLUME,
        suggested_display_precision=1,
        value_fn=lambda s: _raw_float(
            s,
            "ferment_volume_actual",
            "ferment_volume_est",
            "fermentVolumeActual",
            "fermentVolumeEst",
        ),
    ),
    GrainfatherSessionSensorDescription(
        key="priming_sugar",
        translation_key="session_priming_sugar",
        value_fn=lambda s: _raw_float(s, "priming_sugar_amount", "primingSugarAmount"),
        attributes_fn=lambda s, snapshot: _priming_sugar_attributes(s, snapshot),
    ),
    GrainfatherSessionSensorDescription(
        key="recipe_info",
        translation_key="session_recipe_info",
        value_fn=lambda s: (
            (s.recipe.name if s.recipe is not None else None) or s.recipe_name
        ),
        attributes_fn=lambda s, snapshot: _recipe_info_attributes(s, snapshot),
    ),
)


def _serialize_history_points(
    points: tuple[GrainfatherHistoryPoint, ...],
    max_points: int,
) -> list[dict[str, Any]]:
    # Keep attributes reasonably small for Home Assistant state storage.
    recent_points = points[-max_points:]
    return [
        {
            "timestamp": point.timestamp,
            "temperature": point.temperature,
            "specific_gravity": point.specific_gravity,
            "target_temperature": point.target_temperature,
        }
        for point in recent_points
    ]


def _truncate_text(value: str | None, max_chars: int) -> str | None:
    if value is None:
        return None
    if len(value) <= max_chars:
        return value
    return f"{value[:max_chars]}..."


def _last_history_value(
    points: tuple[GrainfatherHistoryPoint, ...],
    attr_name: str,
) -> float | None:
    for point in reversed(points):
        value = getattr(point, attr_name, None)
        if value is not None:
            return value
    return None


def _resolved_linked_session_id(
    device: GrainfatherFermentationDevice,
    snapshot: GrainfatherSnapshot,
) -> int | None:
    if device.linked_brew_session_id is not None:
        return device.linked_brew_session_id

    if device.device_id is None:
        return None

    for session in snapshot.brew_sessions:
        if (
            session.status in ACTIVE_BREW_SESSION_STATUSES
            and device.device_id in session.fermentation_device_ids
        ):
            return session.batch_id

    return None


def _gravity_fallback(
    device: GrainfatherFermentationDevice,
    snapshot: GrainfatherSnapshot,
) -> float | None:
    """Fallback chain for gravity: linked session final_gravity → linked devices."""
    if device.last_specific_gravity is not None:
        return device.last_specific_gravity

    history = snapshot.fermentation_history_by_device_id.get(
        device.device_id or -1,
        tuple(),
    )
    history_gravity = _last_history_value(history, "specific_gravity")
    if history_gravity is not None:
        return history_gravity

    linked_session_id = _resolved_linked_session_id(device, snapshot)
    if linked_session_id is not None:
        linked_session = next(
            (
                s
                for s in snapshot.brew_sessions
                if str(s.batch_id) == str(linked_session_id)
            ),
            None,
        )
        other_device_gravity = next(
            (
                d.last_specific_gravity
                for d in snapshot.fermentation_devices
                if d.device_id != device.device_id
                and str(_resolved_linked_session_id(d, snapshot))
                == str(linked_session_id)
                and d.last_specific_gravity is not None
            ),
            None,
        )
        if other_device_gravity is not None:
            return other_device_gravity

        if linked_session is not None and linked_session.final_gravity is not None:
            return linked_session.final_gravity

    return None


def _get_collaborating_devices(
    device: GrainfatherFermentationDevice,
    snapshot: GrainfatherSnapshot,
) -> list[dict[str, Any]]:
    """Find other fermentation devices for the same session that provide data."""
    collaborators = []
    linked_session_id = _resolved_linked_session_id(device, snapshot)
    if linked_session_id is None:
        return collaborators

    for other in snapshot.fermentation_devices:
        if other.device_id == device.device_id:
            continue
        other_linked_session_id = _resolved_linked_session_id(other, snapshot)
        if str(other_linked_session_id) != str(linked_session_id):
            continue

        has_data = (
            other.last_temperature is not None
            or other.last_specific_gravity is not None
        )
        if not has_data:
            history = snapshot.fermentation_history_by_device_id.get(
                other.device_id or -1,
                tuple(),
            )
            has_data = len(history) > 0

        if has_data:
            collaborators.append(
                {
                    "device_id": other.device_id,
                    "name": other.name or f"Fermentation Device {other.device_id}",
                }
            )

    return collaborators


def _fresh_live_event(
    device: GrainfatherFermentationDevice,
    coordinator: GrainfatherDataUpdateCoordinator,
):
    """Return current ESP event only while it is fresh enough to beat REST."""
    if not device.esp_chip_id:
        return None
    live = coordinator.esp_runtime.get(device.esp_chip_id)
    if not event_is_fresh(live):
        return None
    return live.event if live else None


def _controller_runtime_metadata(
    device: GrainfatherFermentationDevice,
    coordinator: GrainfatherDataUpdateCoordinator,
) -> dict[str, Any]:
    """Describe controller transport and live MQTT telemetry observations."""
    snapshot = coordinator.data
    if device.esp_chip_id:
        accessory = next(
            (
                item
                for item in snapshot.accessory_devices
                if item.chip_id
                and item.chip_id.casefold() == device.esp_chip_id.casefold()
            ),
            None,
        )
        live = coordinator.esp_runtime.get(device.esp_chip_id)
        event = live.event if live else None
        meta = live.meta if live else None
        event_age = event_age_seconds(live)
        event_fresh = event_is_fresh(live)
        return {
            "controller_transport": "esp_mqtt",
            "esp_chip_id": device.esp_chip_id,
            "particle_device_id": device.particle_device_id,
            "accessory_device_discovered": accessory is not None,
            "accessory_device_id": accessory.accessory_id if accessory else None,
            "accessory_device_type_id": accessory.device_type_id if accessory else None,
            "accessory_device_name": accessory.name if accessory else None,
            "live_mqtt_transport_connected": (
                live.broker_connected if live else False
            ),
            "live_mqtt_subscribed": live.mqtt_subscribed if live else False,
            "live_mqtt_subscription_codes": (
                list(live.subscription_codes)
                if live and live.subscription_codes is not None
                else None
            ),
            "live_mqtt_connected": (
                bool(live and live.broker_connected and live.mqtt_subscribed)
            ),
            "live_mqtt_broker": live.broker if live else None,
            "controller_online": live.device_online if live else None,
            "live_mqtt_last_message_at": (
                live.last_message_at.isoformat()
                if live and live.last_message_at
                else None
            ),
            "live_mqtt_last_topic": live.last_topic if live else None,
            "live_mqtt_event_last_received_at": (
                live.last_event_at.isoformat()
                if live and live.last_event_at
                else None
            ),
            "live_mqtt_event_age_seconds": (
                round(event_age, 1) if event_age is not None else None
            ),
            "live_mqtt_event_fresh": event_fresh,
            "live_mqtt_last_error": (
                live.last_connection_error if live else None
            ),
            "live_mqtt_observed_external_command_at": (
                live.observed_external_command_at.isoformat()
                if live and live.observed_external_command_at
                else None
            ),
            "live_mqtt_observed_external_command_id": (
                live.observed_external_command_id if live else None
            ),
            "live_mqtt_observed_external_command_value": (
                live.observed_external_command_value if live else None
            ),
            "live_mqtt_observed_external_command_payload": (
                live.observed_external_command_payload if live else None
            ),
            "live_mqtt_observed_external_command_count": (
                live.observed_external_command_count if live else 0
            ),
            "target_write_last_requested_at": (
                live.target_write_last_requested_at.isoformat()
                if live and live.target_write_last_requested_at
                else None
            ),
            "target_write_last_requested_value": (
                live.target_write_last_requested_value if live else None
            ),
            "target_write_last_result": (
                live.target_write_last_result if live else None
            ),
            "target_write_last_readback_at": (
                live.target_write_last_readback_at.isoformat()
                if live and live.target_write_last_readback_at
                else None
            ),
            "target_write_last_readback_value": (
                live.target_write_last_readback_value if live else None
            ),
            "live_mqtt_telemetry_keepalive_last_sent_at": (
                live.telemetry_keepalive_last_sent_at.isoformat()
                if live and live.telemetry_keepalive_last_sent_at
                else None
            ),
            "live_mqtt_telemetry_keepalive_seconds": (
                live.telemetry_keepalive_seconds if live else None
            ),
            "live_mqtt_telemetry_keepalive_count": (
                live.telemetry_keepalive_count if live else 0
            ),
            "live_temperature": event.temperature if event else None,
            "live_target_temperature": event.target_temperature if event else None,
            "live_mqtt_event_subscription_time": (
                event.subscription_time if event else None
            ),
            "heating": event.heating if event else None,
            "cooling": event.cooling if event else None,
            "controller_rssi": event.rssi if event else (meta.rssi if meta else None),
            "control_mode": event.control_mode if event else None,
            "control_active": event.control_active if event else None,
            "controller_units": event.units if event else None,
            "controller_hysteresis": event.hysteresis if event else None,
            "controller_temperature_offset": (
                event.temperature_offset if event else None
            ),
            "lower_temp_alert_enabled": (
                event.lower_temp_alert_enabled if event else None
            ),
            "session_id": event.session_id if event else None,
            "managed_mode": event.managed_mode if event else None,
            "session_stage": event.session_stage if event else None,
            "stage_end_time": event.stage_end_time if event else None,
            "firmware_version": meta.firmware_version if meta else None,
            "controller_error_code": meta.error_code if meta else None,
            "controller_ota_available": meta.ota_available if meta else None,
            "controller_ota_status": meta.ota_status if meta else None,
        }

    if device.particle_device_id:
        return {
            "controller_transport": "particle",
            "esp_chip_id": None,
            "particle_device_id": device.particle_device_id,
            "accessory_device_discovered": False,
            "live_mqtt_connected": False,
        }

    return {
        "controller_transport": "unknown",
        "esp_chip_id": None,
        "particle_device_id": None,
        "accessory_device_discovered": False,
        "live_mqtt_connected": False,
    }


def _session_batch_number_attributes(
    session: GrainfatherBrewSession,
    snapshot: GrainfatherSnapshot,
) -> dict[str, Any]:
    history: tuple[GrainfatherHistoryPoint, ...] = tuple()
    batch_id_int = None
    if session.batch_id is not None:
        try:
            batch_id_int = int(session.batch_id)
        except (TypeError, ValueError):
            batch_id_int = None

    if batch_id_int is not None:
        history = snapshot.brew_session_history_by_batch_id.get(batch_id_int, tuple())

    fermentation_devices = [
        {
            "device_id": device.device_id,
            "name": device.name or f"Fermentation Device {device.device_id}",
            "fermentation_device_type_id": device.fermentation_device_type_id,
        }
        for device in snapshot.fermentation_devices
        if str(_resolved_linked_session_id(device, snapshot)) == str(session.batch_id)
    ]

    return {
        "grainfather_entity_type": "brew_session",
        "batch_number": session.batch_number if session.batch_number is not None else 0,
        "batch_variant_name": session.batch_variant_name,
        "status": BREW_SESSION_STATUS_NAME_BY_CODE.get(session.status or -1, "unknown"),
        "is_current_batch": session.status == 20,
        "brew_session_id": session.batch_id,
        "recipe_id": session.recipe_id,
        "session_name": session.session_name,
        "recipe_name": session.recipe_name,
        "condition_date": session.condition_date,
        "fermentation_start_date": session.fermentation_start_date,
        "created_at": session.created_at,
        "recipe_image_url": session.recipe_image_url,
        "notes": _truncate_text(session.notes, _MAX_EXPOSED_NOTES_CHARS),
        "equipment_name": session.equipment_name,
        "fermentation_device_ids": list(session.fermentation_device_ids),
        "fermentation_devices": fermentation_devices,
        "fermentation_steps": [
            {
                "index": i,
                "name": step.name,
                "temperature": step.temperature,
                "duration_minutes": step.duration,
                "is_ramp_step": step.is_ramp_step,
            }
            for i, step in enumerate(session.fermentation_steps)
        ],
        "history_points": _serialize_history_points(
            history, _MAX_EXPOSED_BATCH_HISTORY_POINTS
        ),
        "history_points_count": len(history),
    }


def _session_device_info(session: GrainfatherBrewSession) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, brew_session_device_identifier(session))},
        name=brew_session_display_name(session),
        manufacturer=DEVICE_MANUFACTURER,
        model=MODEL_BREW_SESSION,
        entry_type=DeviceEntryType.SERVICE,
    )


def _ferm_device_info(
    device: GrainfatherFermentationDevice,
    snapshot: GrainfatherSnapshot,
    hass: HomeAssistant | None = None,
    config_entry_id: str | None = None,
) -> DeviceInfo:
    kwargs: dict[str, Any] = {
        "identifiers": {(DOMAIN, f"fermdevice_{device.device_id}")},
        "name": device.name or f"Fermentation Device {device.device_id}",
        "manufacturer": DEVICE_MANUFACTURER,
        "model": MODEL_FERMENTATION_DEVICE,
        "entry_type": DeviceEntryType.SERVICE,
    }
    linked_session_id = _resolved_linked_session_id(device, snapshot)
    linked_session = next(
        (
            session
            for session in snapshot.brew_sessions
            if linked_session_id is not None
            and str(session.batch_id) == str(linked_session_id)
        ),
        None,
    )
    if linked_session is None:
        return DeviceInfo(**kwargs)
    if not _DEVICE_INFO_USES_VIA_DEVICE_ID:
        kwargs["via_device"] = (DOMAIN, brew_session_device_identifier(linked_session))
    elif hass is not None and config_entry_id is not None:
        # Newer Home Assistant rejects `via_device` and links by registry ID. The
        # session device may not be registered yet, so create it if needed.
        parent = dr.async_get(hass).async_get_or_create(
            config_entry_id=config_entry_id,
            **_session_device_info(linked_session),
        )
        kwargs["via_device_id"] = parent.id
    return DeviceInfo(**kwargs)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: GrainfatherDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    known_unique_ids: set[str] = set()

    entities = _build_sensor_entities(coordinator, entry, known_unique_ids)
    async_add_entities(entities)

    def _async_handle_coordinator_update() -> None:
        new_entities = _build_sensor_entities(coordinator, entry, known_unique_ids)
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(
        coordinator.async_add_listener(_async_handle_coordinator_update)
    )


def _build_sensor_entities(
    coordinator: GrainfatherDataUpdateCoordinator,
    entry: ConfigEntry,
    known_unique_ids: set[str],
) -> list[SensorEntity]:
    entities: list[SensorEntity] = []

    for session in coordinator.data.brew_sessions:
        session_fragment = brew_session_unique_fragment(session)
        for description in SESSION_SENSORS:
            unique_id = f"{entry.entry_id}_session_{session_fragment}_{description.key}"
            if unique_id in known_unique_ids:
                continue
            known_unique_ids.add(unique_id)
            entities.append(
                GrainfatherSessionSensor(
                    coordinator,
                    entry,
                    session.batch_id,
                    session_fragment,
                    description,
                )
            )

    for device in coordinator.data.fermentation_devices:

        if device.device_id is None:
            continue
        active_charge_unique_id = (
            f"{entry.entry_id}_fermdevice_{device.device_id}_active_charge"
        )
        if active_charge_unique_id not in known_unique_ids:
            known_unique_ids.add(active_charge_unique_id)
            entities.append(
                GrainfatherFermDeviceActiveChargeSensor(
                    coordinator, entry, device.device_id
                )
            )

        temp_unique_id = f"{entry.entry_id}_fermdevice_{device.device_id}_temperature"
        if temp_unique_id not in known_unique_ids:
            known_unique_ids.add(temp_unique_id)
            entities.append(
                GrainfatherFermDeviceTemperatureSensor(
                    coordinator, entry, device.device_id
                )
            )

        gravity_unique_id = f"{entry.entry_id}_fermdevice_{device.device_id}_gravity"
        if gravity_unique_id not in known_unique_ids:
            known_unique_ids.add(gravity_unique_id)
            entities.append(
                GrainfatherFermDeviceGravitySensor(coordinator, entry, device.device_id)
            )
        plato_unique_id = (
            f"{entry.entry_id}_fermdevice_{device.device_id}_gravity_plato"
        )
        if plato_unique_id not in known_unique_ids:
            known_unique_ids.add(plato_unique_id)
            entities.append(
                GrainfatherFermDeviceGravityPlatoSensor(
                    coordinator, entry, device.device_id
                )
            )

        if (
            device.fermentation_device_type_id == 30
            or device.esp_chip_id
            or device.is_controller_linked is True
            or _last_history_value(
                coordinator.data.fermentation_history_by_device_id.get(
                    device.device_id, ()
                ),
                "target_temperature",
            )
            is not None
        ):
            target_temp_unique_id = (
                f"{entry.entry_id}_fermdevice_{device.device_id}_target_temperature"
            )
            if target_temp_unique_id not in known_unique_ids:
                known_unique_ids.add(target_temp_unique_id)
                entities.append(
                    GrainfatherFermDeviceTargetTemperatureSensor(
                        coordinator, entry, device.device_id
                    )
                )

        if device.esp_chip_id:
            for description in LIVE_CONTROLLER_SENSORS:
                live_unique_id = (
                    f"{entry.entry_id}_fermdevice_{device.device_id}_"
                    f"{description.key}"
                )
                if live_unique_id in known_unique_ids:
                    continue
                known_unique_ids.add(live_unique_id)
                entities.append(
                    GrainfatherFermDeviceLiveSensor(
                        coordinator, entry, device.device_id, description
                    )
                )

    entities.extend(build_equipment_sensors(coordinator, entry, known_unique_ids))
    return entities


class GrainfatherSessionSensor(
    EnglishEntityIdMixin,
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    SensorEntity,
):
    entity_description: GrainfatherSessionSensorDescription

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        batch_id: int | str | None,
        session_unique_fragment: str,
        description: GrainfatherSessionSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._batch_id = batch_id
        self._attr_has_entity_name = True
        self._attr_unique_id = (
            f"{entry.entry_id}_session_{session_unique_fragment}_{description.key}"
        )

    @property
    def _session(self) -> GrainfatherBrewSession | None:
        for session in self.coordinator.data.brew_sessions:
            if str(session.batch_id) == str(self._batch_id):
                return session
        return None

    @property
    def available(self) -> bool:
        return self._session is not None

    @property
    def device_info(self) -> DeviceInfo | None:
        session = self._session
        if session is None:
            return None
        return _session_device_info(session)

    @property
    def native_value(self) -> Any:
        session = self._session
        if session is None:
            return None
        return self.entity_description.value_fn(session)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        session = self._session
        if session is None or self.entity_description.attributes_fn is None:
            return None
        attrs = self.entity_description.attributes_fn(session, self.coordinator.data)
        if attrs is None:
            return None
        if self.entity_description.key == "batch_number":
            try:
                batch_id = int(session.batch_id)
            except (TypeError, ValueError):
                pass
            else:
                attrs.update(
                    {
                        f"{metric}_statistic_id": batch_statistic_id(
                            self.coordinator.entry.entry_id, batch_id, metric
                        )
                        for metric in (
                            "temperature",
                            "specific_gravity",
                            "plato",
                        )
                    }
                )
        attrs["default_density_unit"] = self.coordinator.entry.options.get(
            CONF_DEFAULT_DENSITY_UNIT,
            DEFAULT_DENSITY_UNIT,
        )
        return attrs

    async def async_added_to_hass(self) -> None:
        """Write updated state whenever coordinator data changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_listener(self._force_state_write_if_batch_number)
        )

    def _force_state_write_if_batch_number(self) -> None:
        """Force state write for the batch-number anchor sensor."""
        if self.entity_description.key == "batch_number":
            self.async_write_ha_state()

    @property
    def entity_picture(self) -> str | None:
        if self.entity_description.key != "recipe_image_url":
            return None
        session = self._session
        if session is None:
            return None
        return session.recipe_image_url


class GrainfatherFermDeviceActiveChargeSensor(
    EnglishEntityIdMixin,
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    SensorEntity,
):
    """Reference the fermenting brew session linked to a device."""

    _attr_translation_key = "fermdevice_active_charge"

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        device_id: int,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._entry_id = entry.entry_id
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_fermdevice_{device_id}_active_charge"

    @property
    def _device(self) -> GrainfatherFermentationDevice | None:
        return next(
            (
                device
                for device in self.coordinator.data.fermentation_devices
                if device.device_id == self._device_id
            ),
            None,
        )

    @property
    def _session(self) -> GrainfatherBrewSession | None:
        device = self._device
        if device is None:
            return None
        linked_session_id = _resolved_linked_session_id(device, self.coordinator.data)
        if linked_session_id is None:
            return None
        return next(
            (
                session
                for session in self.coordinator.data.brew_sessions
                if str(session.batch_id) == str(linked_session_id)
                and session.status == 20
            ),
            None,
        )

    @property
    def available(self) -> bool:
        return self._device is not None

    @property
    def native_value(self) -> str | None:
        session = self._session
        if session is None:
            return None
        return brew_session_title(session)

    @property
    def device_info(self) -> DeviceInfo | None:
        device = self._device
        if device is None:
            return None
        return _ferm_device_info(
            device,
            self.coordinator.data,
            self.hass,
            self.coordinator.entry.entry_id,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        session = self._session
        if session is None:
            return None
        session_unique_id = (
            f"{self._entry_id}_session_{brew_session_unique_fragment(session)}_batch_number"
        )
        attrs: dict[str, Any] = {
            "grainfather_entity_type": "fermentation_device_active_charge",
            "brew_session_id": session.batch_id,
            "brew_session_unique_id": session_unique_id,
            "status": BREW_SESSION_STATUS_NAME_BY_CODE.get(
                session.status or -1, "unknown"
            ),
            "is_current_batch": True,
        }
        hass = getattr(self, "hass", None)
        if hass is not None:
            entity_id = er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, session_unique_id
            )
            if entity_id is not None:
                attrs["brew_session_entity_id"] = entity_id
        return attrs


class GrainfatherFermDeviceLiveSensor(
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    SensorEntity,
):
    """One normalized live controller value exposed as a real HA sensor."""

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        device_id: int,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._device_id = device_id
        self._attr_has_entity_name = True
        self._attr_unique_id = (
            f"{entry.entry_id}_fermdevice_{device_id}_{description.key}"
        )

    @property
    def _device(self) -> GrainfatherFermentationDevice | None:
        return next(
            (
                device
                for device in self.coordinator.data.fermentation_devices
                if device.device_id == self._device_id
            ),
            None,
        )

    @property
    def available(self) -> bool:
        device = self._device
        return bool(device and device.esp_chip_id)

    @property
    def device_info(self) -> DeviceInfo | None:
        device = self._device
        if device is None:
            return None
        return _ferm_device_info(
            device,
            self.coordinator.data,
            self.hass,
            self.coordinator.entry.entry_id,
        )

    @property
    def native_value(self) -> Any:
        device = self._device
        if device is None or not device.esp_chip_id:
            return None
        live = self.coordinator.esp_runtime.get(device.esp_chip_id)
        if live is None:
            return None
        event = live.event
        meta = live.meta
        key = self.entity_description.key

        if key == "controller_state":
            return controller_operating_state(live)
        if key == "controller_rssi":
            if event and event.rssi is not None:
                return event.rssi
            return meta.rssi if meta else None
        if key == "controller_hysteresis":
            return event.hysteresis if event else None
        if key == "controller_temperature_offset":
            return event.temperature_offset if event else None
        if key == "control_mode":
            return event.control_mode if event else None
        if key == "controller_units":
            return event.units if event else None
        if key == "firmware_version":
            return meta.firmware_version if meta else None
        if key == "controller_error_code":
            return meta.error_code if meta else None
        if key == "controller_ota_status":
            return meta.ota_status if meta else None
        if key == "session_id":
            return event.session_id if event else None
        if key == "session_stage":
            return event.session_stage if event else None
        if key == "stage_end_time":
            return event.stage_end_time if event else None
        if key == "live_mqtt_event_subscription_time":
            return event.subscription_time if event else None
        return None


class GrainfatherFermDeviceTemperatureSensor(
    EnglishEntityIdMixin,
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    SensorEntity,
):
    _attr_translation_key = "fermdevice_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        device_id: int | None,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_fermdevice_{device_id}_temperature"

    @property
    def _device(self) -> GrainfatherFermentationDevice | None:
        for device in self.coordinator.data.fermentation_devices:
            if device.device_id == self._device_id:
                return device
        return None

    @property
    def available(self) -> bool:
        return self._device is not None

    @property
    def native_value(self) -> Any:
        device = self._device
        if device is None:
            return None
        event = _fresh_live_event(device, self.coordinator)
        if event is not None and event.temperature is not None:
            return event.temperature
        if device.last_temperature is not None:
            return device.last_temperature
        history = self.coordinator.data.fermentation_history_by_device_id.get(
            device.device_id or -1,
            tuple(),
        )
        return _last_history_value(history, "temperature")

    @property
    def device_info(self) -> DeviceInfo | None:
        device = self._device
        if device is None:
            return None
        return _ferm_device_info(
            device,
            self.coordinator.data,
            self.hass,
            self.coordinator.entry.entry_id,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        device = self._device
        if device is None:
            return None
        history = self.coordinator.data.fermentation_history_by_device_id.get(
            device.device_id or -1,
            tuple(),
        )
        collaborators = _get_collaborating_devices(device, self.coordinator.data)
        live_event = _fresh_live_event(device, self.coordinator)
        return {
            "grainfather_entity_type": "fermentation_device",
            "grainfather_measurement": "temperature",
            "effective_temperature_source": (
                "mqtt_live"
                if live_event is not None and live_event.temperature is not None
                else "rest_history"
            ),
            "device_id": device.device_id,
            "last_heard": device.last_heard,
            "last_specific_gravity": device.last_specific_gravity,
            "linked_brew_session_id": _resolved_linked_session_id(
                device, self.coordinator.data
            ),
            "linked_brew_session_name": device.linked_brew_session_name,
            "is_controller_linked": device.is_controller_linked,
            **_controller_runtime_metadata(device, self.coordinator),
            "collaborating_devices": collaborators,
            "default_density_unit": self.coordinator.entry.options.get(
                CONF_DEFAULT_DENSITY_UNIT,
                DEFAULT_DENSITY_UNIT,
            ),
            "history_points": _serialize_history_points(
                history, _MAX_EXPOSED_DEVICE_HISTORY_POINTS
            ),
            "history_points_count": len(history),
        }


class GrainfatherFermDeviceGravitySensor(
    EnglishEntityIdMixin,
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    SensorEntity,
):
    _attr_translation_key = "fermdevice_gravity"
    _attr_suggested_display_precision = 4

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        device_id: int | None,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_has_entity_name = True
        self._attr_unique_id = f"{entry.entry_id}_fermdevice_{device_id}_gravity"

    @property
    def _device(self) -> GrainfatherFermentationDevice | None:
        for device in self.coordinator.data.fermentation_devices:
            if device.device_id == self._device_id:
                return device
        return None

    @property
    def available(self) -> bool:
        return self._device is not None

    @property
    def native_value(self) -> Any:
        device = self._device
        if device is None:
            return None
        return _gravity_fallback(device, self.coordinator.data)

    @property
    def device_info(self) -> DeviceInfo | None:
        device = self._device
        if device is None:
            return None
        return _ferm_device_info(
            device,
            self.coordinator.data,
            self.hass,
            self.coordinator.entry.entry_id,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        device = self._device
        if device is None:
            return None
        history = self.coordinator.data.fermentation_history_by_device_id.get(
            device.device_id or -1,
            tuple(),
        )
        collaborators = _get_collaborating_devices(device, self.coordinator.data)
        return {
            "grainfather_entity_type": "fermentation_device",
            "grainfather_measurement": "gravity",
            "device_id": device.device_id,
            "last_heard": device.last_heard,
            "linked_brew_session_id": _resolved_linked_session_id(
                device, self.coordinator.data
            ),
            "linked_brew_session_name": device.linked_brew_session_name,
            "collaborating_devices": collaborators,
            "default_density_unit": self.coordinator.entry.options.get(
                CONF_DEFAULT_DENSITY_UNIT,
                DEFAULT_DENSITY_UNIT,
            ),
            "history_points": _serialize_history_points(
                history, _MAX_EXPOSED_DEVICE_HISTORY_POINTS
            ),
            "history_points_count": len(history),
        }


class GrainfatherFermDeviceGravityPlatoSensor(GrainfatherFermDeviceGravitySensor):
    _attr_translation_key = "fermdevice_gravity_plato"
    _attr_native_unit_of_measurement = "°P"
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        device_id: int | None,
    ) -> None:
        super().__init__(coordinator, entry, device_id)
        self._attr_unique_id = f"{entry.entry_id}_fermdevice_{device_id}_gravity_plato"

    @property
    def native_value(self) -> Any:
        return sg_to_plato(super().native_value)


class GrainfatherFermDeviceTargetTemperatureSensor(
    EnglishEntityIdMixin,
    CoordinatorEntity[GrainfatherDataUpdateCoordinator],
    SensorEntity,
):
    _attr_translation_key = "fermdevice_target_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: GrainfatherDataUpdateCoordinator,
        entry: ConfigEntry,
        device_id: int | None,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_has_entity_name = True
        self._attr_unique_id = (
            f"{entry.entry_id}_fermdevice_{device_id}_target_temperature"
        )

    @property
    def _device(self) -> GrainfatherFermentationDevice | None:
        for device in self.coordinator.data.fermentation_devices:
            if device.device_id == self._device_id:
                return device
        return None

    @property
    def available(self) -> bool:
        return self._device is not None

    @property
    def native_value(self) -> Any:
        device = self._device
        if device is None:
            return None
        event = _fresh_live_event(device, self.coordinator)
        if event is not None and event.target_temperature is not None:
            return event.target_temperature
        history = self.coordinator.data.fermentation_history_by_device_id.get(
            device.device_id or -1,
            tuple(),
        )
        return _last_history_value(history, "target_temperature")

    @property
    def device_info(self) -> DeviceInfo | None:
        device = self._device
        if device is None:
            return None
        return _ferm_device_info(
            device,
            self.coordinator.data,
            self.hass,
            self.coordinator.entry.entry_id,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        device = self._device
        if device is None:
            return None
        live_event = _fresh_live_event(device, self.coordinator)
        return {
            "grainfather_entity_type": "fermentation_device",
            "grainfather_measurement": "target_temperature",
            "effective_target_temperature_source": (
                "mqtt_live"
                if live_event is not None
                and live_event.target_temperature is not None
                else "rest_history"
            ),
            "device_id": device.device_id,
            "last_heard": device.last_heard,
            "linked_brew_session_id": _resolved_linked_session_id(
                device, self.coordinator.data
            ),
            "linked_brew_session_name": device.linked_brew_session_name,
            "is_controller_linked": device.is_controller_linked,
            **_controller_runtime_metadata(device, self.coordinator),
        }
