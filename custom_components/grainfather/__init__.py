from __future__ import annotations

import logging
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import homeassistant.helpers.config_validation as cv
import homeassistant.helpers.device_registry as dr
import homeassistant.helpers.entity_registry as er
import voluptuous as vol
from aiohttp import ClientSession
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    GrainfatherApiClient,
    GrainfatherFermentationDevice,
    brew_session_unique_fragment,
)
from .const import (
    CONF_ACTION,
    CONF_BREW_SESSION_ID,
    CONF_CONFIRM,
    CONF_DEVICE_ID,
    CONF_DURATION_MINUTES,
    CONF_EMAIL,
    CONF_ENTRY_ID,
    CONF_EQUIPMENT_ID,
    CONF_FERMENTATION_STEPS,
    CONF_FINISH_TEMPERATURE,
    CONF_IS_RAMP_STEP,
    CONF_PASSWORD,
    CONF_RECIPE_ID,
    CONF_STATUS,
    CONF_STEP_INDEX,
    CONF_TEMPERATURE,
    CONF_VALUE,
    DOMAIN,
    SERVICE_ADJUST_CURRENT_STEP_DURATION,
    SERVICE_ADJUST_CURRENT_STEP_TEMPERATURE,
    SERVICE_ADVANCE_TO_NEXT_FERMENTATION_STEP,
    SERVICE_CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE,
    SERVICE_G40_COMMAND,
    SERVICE_SET_BREW_SESSION_STATUS,
    SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE,
    SERVICE_SET_FERMENTATION_STEP_DURATION,
    SERVICE_SET_FERMENTATION_STEPS,
    normalize_brew_session_status,
)
from .coordinator import GrainfatherDataUpdateCoordinator
from .entity_ids import async_migrate_localized_entity_ids
from .esp_mqtt import GrainfatherEspMqttSubscriber
from .g40 import G40_ACTIONS
from .history_importer import GrainfatherHistoryImporter

_CARD_DIRECTORY = Path(__file__).parent / "www"
_CARD_FILES = (
    "grainfather-brew-session-card-v2.js",
    "grainfather-brew-session-card-v3.js",
    "grainfather-on-tap-card.js",
    "grainfather-brew-collection-card.js",
    "grainfather-fermentation-device-card.js",
    "grainfather-gf30-control-card.js",
    "grainfather-g40-card.js",
)
_FONT_FILES = ("Kalam-Regular.ttf", "Kalam-Bold.ttf")
_CARD_RESOURCES_KEY = f"{__name__}_card_registered"

LOGGER = logging.getLogger(__name__)


PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

STEP_SCHEMA = vol.Schema(
    {
        vol.Optional("id"): vol.Coerce(int),
        vol.Required("name"): cv.string,
        vol.Required("temperature"): vol.Coerce(float),
        vol.Required("time"): vol.Coerce(int),
        vol.Optional("order"): vol.Coerce(int),
        vol.Optional("time_unit_id"): vol.Coerce(int),
        vol.Optional("is_ramp_step"): cv.boolean,
        vol.Optional("finish_temperature"): vol.Any(None, vol.Coerce(float)),
    }
)

SET_STATUS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Optional(CONF_BREW_SESSION_ID): vol.Coerce(int),
        vol.Optional(CONF_RECIPE_ID): vol.Coerce(int),
        vol.Required(CONF_STATUS): vol.Any(vol.Coerce(int), cv.string),
    }
)

SET_FERMENTATION_STEPS_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Optional(CONF_BREW_SESSION_ID): vol.Coerce(int),
        vol.Optional(CONF_RECIPE_ID): vol.Coerce(int),
        vol.Required(CONF_FERMENTATION_STEPS): vol.All(cv.ensure_list, [STEP_SCHEMA]),
    }
)

SET_FERMENTATION_STEP_DURATION_SCHEMA = vol.Schema(
    vol.All(
        {
            vol.Optional(CONF_ENTRY_ID): cv.string,
            vol.Optional(CONF_BREW_SESSION_ID): vol.Coerce(int),
            vol.Optional(CONF_RECIPE_ID): vol.Coerce(int),
            vol.Required(CONF_STEP_INDEX): vol.Coerce(int),
            vol.Optional(CONF_DURATION_MINUTES): vol.Coerce(int),
            vol.Optional(CONF_TEMPERATURE): vol.Coerce(float),
            vol.Optional(CONF_IS_RAMP_STEP): cv.boolean,
            vol.Optional(CONF_FINISH_TEMPERATURE): vol.Any(None, vol.Coerce(float)),
        },
        lambda value: _validate_step_field_update_request(value),
    )
)

CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Optional(CONF_BREW_SESSION_ID): vol.Coerce(int),
        vol.Optional(CONF_RECIPE_ID): vol.Coerce(int),
        vol.Required(CONF_STEP_INDEX): vol.Coerce(int),
    }
)

ADJUST_CURRENT_STEP_TEMPERATURE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Optional(CONF_BREW_SESSION_ID): vol.Coerce(int),
        vol.Optional(CONF_RECIPE_ID): vol.Coerce(int),
        vol.Required(CONF_TEMPERATURE): vol.Coerce(float),
    }
)

ADJUST_CURRENT_STEP_DURATION_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Optional(CONF_BREW_SESSION_ID): vol.Coerce(int),
        vol.Optional(CONF_RECIPE_ID): vol.Coerce(int),
        vol.Required(CONF_DURATION_MINUTES): vol.Coerce(int),
    }
)

ADVANCE_TO_NEXT_FERMENTATION_STEP_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Optional(CONF_BREW_SESSION_ID): vol.Coerce(int),
        vol.Optional(CONF_RECIPE_ID): vol.Coerce(int),
    }
)

G40_COMMAND_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Required(CONF_EQUIPMENT_ID): vol.Coerce(int),
        vol.Required(CONF_ACTION): vol.In(G40_ACTIONS),
        vol.Optional(CONF_VALUE): vol.Any(None, vol.Coerce(float), cv.string),
    }
)

SET_CONTROLLER_TARGET_TEMPERATURE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_ENTRY_ID): cv.string,
        vol.Required(CONF_DEVICE_ID): vol.Coerce(int),
        vol.Required(CONF_TEMPERATURE): vol.All(
            vol.Coerce(float),
            vol.Range(min=0.0, max=40.0),
        ),
        vol.Required(CONF_CONFIRM): cv.boolean,
    }
)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Grainfather integration domain.

    Register static resources early so Lovelace can resolve custom cards even
    before/while config entries are being set up.
    """
    hass.data.setdefault(DOMAIN, {})
    await _async_register_card_resources(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})
    await _async_remove_legacy_image_entities(hass, entry)
    await _async_register_card_resources(hass)

    session: ClientSession = async_get_clientsession(hass)
    api = GrainfatherApiClient(
        session,
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
    )
    coordinator = GrainfatherDataUpdateCoordinator(hass, api, entry)
    await coordinator.async_config_entry_first_refresh()
    history_importer = GrainfatherHistoryImporter(hass, api, entry)

    await _async_prune_stale_registry_entries(hass, entry, coordinator)

    # MQTT telemetry calls async_update_listeners frequently; only react to a
    # new REST snapshot so pruning/history import do not run on every message.
    last_rest_snapshot = coordinator.data

    def _async_handle_coordinator_update() -> None:
        nonlocal last_rest_snapshot
        if coordinator.data is last_rest_snapshot:
            return
        last_rest_snapshot = coordinator.data
        hass.async_create_task(
            _async_prune_stale_registry_entries(hass, entry, coordinator)
        )
        hass.async_create_task(_async_reconcile_esp_mqtt_subscriber(coordinator))
        history_importer.async_import_recent_history(coordinator.data)

    entry.async_on_unload(
        coordinator.async_add_listener(_async_handle_coordinator_update)
    )

    hass.data[DOMAIN][entry.entry_id] = coordinator
    _async_register_services(hass)
    await _async_create_helpers(hass, entry)
    await async_migrate_localized_entity_ids(hass, entry.entry_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    await _async_reconcile_esp_mqtt_subscriber(coordinator)

    entry.async_create_background_task(
        hass,
        history_importer.async_import_full_history(coordinator.data),
        name=f"{DOMAIN}_history_import_{entry.entry_id}",
    )
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_reconcile_esp_mqtt_subscriber(
    coordinator: GrainfatherDataUpdateCoordinator,
) -> None:
    """Start or repair ESP MQTT telemetry after REST discovery changes.

    The initial REST refresh may finish before an ESP chip ID is available, so
    later refreshes must be able to start MQTT without a config-entry reload.
    """
    account = coordinator.data.account
    # Keep the exact API casing: MQTT topics are case-sensitive.
    chip_ids = tuple(
        dict.fromkeys(
            device.esp_chip_id.strip()
            for device in coordinator.data.fermentation_devices
            if device.esp_chip_id and device.esp_chip_id.strip()
        )
    )
    subscriber = coordinator.esp_mqtt_subscriber
    if not account or not account.user_id or not chip_ids:
        if subscriber is not None:
            await subscriber.async_stop()
            coordinator.esp_mqtt_subscriber = None
        return

    if (
        subscriber is not None
        and subscriber.chip_ids == chip_ids
        and subscriber.running
    ):
        return

    if subscriber is not None:
        await subscriber.async_stop()
        coordinator.esp_mqtt_subscriber = None

    try:
        subscriber = GrainfatherEspMqttSubscriber(
            user_id=account.user_id,
            chip_ids=chip_ids,
            runtime_store=coordinator.esp_runtime,
            on_update=coordinator.async_update_listeners,
        )
    except ValueError as err:
        LOGGER.warning("Grainfather ESP MQTT telemetry disabled: %s", err)
        return
    coordinator.esp_mqtt_subscriber = subscriber
    subscriber.start()


def _card_module_urls(paths: list[StaticPathConfig]) -> list[str]:
    """Version each module URL by its file contents."""
    return [
        f"{path.url_path}?v={sha256(Path(path.path).read_bytes()).hexdigest()[:16]}"
        for path in paths
    ]


async def _async_register_card_resources(hass: HomeAssistant) -> None:
    """Register the custom Lovelace card modules as static HTTP resources.

    Registration is guarded so it only runs once per HA instance regardless of
    how many Grainfather config entries are loaded.
    """
    if hass.data.get(_CARD_RESOURCES_KEY):
        return
    paths = [
        StaticPathConfig(
            url_path=f"/grainfather/{filename}",
            path=str(_CARD_DIRECTORY / filename),
            cache_headers=False,
        )
        for filename in (
            *_CARD_FILES,
            "grainfather-fermentation-graphs.js",
            "grainfather-i18n.js",
        )
    ]
    paths.extend(
        StaticPathConfig(
            url_path=f"/grainfather/fonts/{filename}",
            path=str(_CARD_DIRECTORY / "fonts" / filename),
            cache_headers=True,
        )
        for filename in _FONT_FILES
    )
    module_urls = await hass.async_add_executor_job(
        _card_module_urls, paths[: len(_CARD_FILES)]
    )
    await hass.http.async_register_static_paths(paths)
    for url in module_urls:
        add_extra_js_url(hass, url)
    hass.data[_CARD_RESOURCES_KEY] = True


async def _async_remove_legacy_image_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> None:
    entity_registry = er.async_get(hass)
    for entity_entry in er.async_entries_for_config_entry(
        entity_registry, entry.entry_id
    ):
        if entity_entry.domain == Platform.IMAGE:
            entity_registry.async_remove(entity_entry.entity_id)


async def _async_remove_stale_session_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: GrainfatherDataUpdateCoordinator,
) -> None:
    """Remove session entities not present in the current snapshot.

    This is used when completed sessions are excluded, so old completed entities
    are fully removed from the registry instead of remaining unavailable.
    """
    entity_registry = er.async_get(hass)
    active_fragments = {
        brew_session_unique_fragment(session)
        for session in coordinator.data.brew_sessions
    }
    prefix = f"{entry.entry_id}_session_"

    for entity_entry in er.async_entries_for_config_entry(
        entity_registry, entry.entry_id
    ):
        unique_id = entity_entry.unique_id or ""
        if not unique_id.startswith(prefix):
            continue

        is_active = any(
            unique_id.startswith(f"{prefix}{fragment}_")
            for fragment in active_fragments
        )
        if not is_active:
            entity_registry.async_remove(entity_entry.entity_id)


async def _async_prune_stale_registry_entries(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: GrainfatherDataUpdateCoordinator,
) -> None:
    await _async_remove_stale_session_entities(hass, entry, coordinator)
    await _async_remove_stale_fermentation_device_entities(hass, entry, coordinator)
    if coordinator.data.brewing_equipment:
        await _async_remove_stale_prefixed_entities(
            hass,
            entry,
            f"{entry.entry_id}_equipment_",
            {
                str(profile.equipment_id)
                for profile in coordinator.data.brewing_equipment
                if profile.equipment_id is not None
            },
        )
    await _async_remove_orphan_grainfather_devices(hass, entry, coordinator)


async def _async_remove_stale_fermentation_device_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: GrainfatherDataUpdateCoordinator,
) -> None:
    """Remove fermentation-device entities not present in the current snapshot."""
    await _async_remove_stale_prefixed_entities(
        hass,
        entry,
        f"{entry.entry_id}_fermdevice_",
        {
            str(device.device_id)
            for device in coordinator.data.fermentation_devices
            if device.device_id is not None
        },
    )


async def _async_remove_stale_prefixed_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    prefix: str,
    active_ids: set[str],
) -> None:
    entity_registry = er.async_get(hass)
    for entity_entry in er.async_entries_for_config_entry(
        entity_registry, entry.entry_id
    ):
        unique_id = entity_entry.unique_id or ""
        if not unique_id.startswith(prefix):
            continue

        is_active = any(
            unique_id.startswith(f"{prefix}{active_id}_") for active_id in active_ids
        )
        if not is_active:
            entity_registry.async_remove(entity_entry.entity_id)


async def _async_remove_orphan_grainfather_devices(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: GrainfatherDataUpdateCoordinator,
) -> None:
    """Remove stale Grainfather devices once all their entities are gone."""
    device_registry = dr.async_get(hass)
    active_device_identifiers = {
        brew_session_unique_fragment(session)
        for session in coordinator.data.brew_sessions
    }
    active_device_identifiers = {
        f"batch_{fragment}" for fragment in active_device_identifiers
    }
    active_device_identifiers.update(
        f"fermdevice_{device.device_id}"
        for device in coordinator.data.fermentation_devices
        if device.device_id is not None
    )
    active_device_identifiers.update(
        f"equipment_{profile.equipment_id}"
        for profile in coordinator.data.brewing_equipment
        if profile.equipment_id is not None
    )

    for device_entry in dr.async_entries_for_config_entry(
        device_registry, entry.entry_id
    ):
        grainfather_identifiers = {
            identifier
            for domain, identifier in device_entry.identifiers
            if domain == DOMAIN
        }
        if not grainfather_identifiers:
            continue
        # An empty equipment list may be a transient API failure; keep them.
        if not coordinator.data.brewing_equipment and any(
            identifier.startswith("equipment_")
            for identifier in grainfather_identifiers
        ):
            continue
        if grainfather_identifiers.isdisjoint(active_device_identifiers):
            device_registry.async_remove_device(device_entry.id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is not None and coordinator.esp_mqtt_subscriber is not None:
        await coordinator.esp_mqtt_subscriber.async_stop()
        coordinator.esp_mqtt_subscriber = None
    if coordinator is not None:
        await coordinator.async_stop_equipment_mqtt()

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, SERVICE_ADJUST_CURRENT_STEP_TEMPERATURE)
            hass.services.async_remove(DOMAIN, SERVICE_ADJUST_CURRENT_STEP_DURATION)
            hass.services.async_remove(
                DOMAIN, SERVICE_ADVANCE_TO_NEXT_FERMENTATION_STEP
            )
            hass.services.async_remove(DOMAIN, SERVICE_SET_BREW_SESSION_STATUS)
            hass.services.async_remove(
                DOMAIN, SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE
            )
            hass.services.async_remove(DOMAIN, SERVICE_G40_COMMAND)
            hass.services.async_remove(DOMAIN, SERVICE_SET_FERMENTATION_STEPS)
            hass.services.async_remove(DOMAIN, SERVICE_SET_FERMENTATION_STEP_DURATION)
            hass.services.async_remove(
                DOMAIN, SERVICE_CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE
            )
    return unload_ok


def _async_register_services(hass: HomeAssistant) -> None:
    if not hass.services.has_service(DOMAIN, SERVICE_G40_COMMAND):

        async def async_handle_g40_command(service_call) -> None:
            equipment_id = int(service_call.data[CONF_EQUIPMENT_ID])
            entry_id = service_call.data.get(CONF_ENTRY_ID)
            candidates = (
                [_get_coordinator(hass, entry_id)]
                if entry_id
                else list(hass.data.get(DOMAIN, {}).values())
            )
            owners = [
                coordinator
                for coordinator in candidates
                if any(
                    item.equipment_id == equipment_id
                    for item in coordinator.data.brewing_equipment
                )
            ]
            if not owners:
                raise HomeAssistantError(f"Brewing equipment {equipment_id} not found")
            if len(owners) > 1:
                raise HomeAssistantError(
                    f"Brewing equipment {equipment_id} is ambiguous; specify entry_id"
                )
            await owners[0].async_send_g40_command(
                equipment_id,
                service_call.data[CONF_ACTION],
                service_call.data.get(CONF_VALUE),
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_G40_COMMAND,
            async_handle_g40_command,
            schema=G40_COMMAND_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE):

        async def async_handle_set_controller_target_temperature(
            service_call,
        ) -> None:
            if service_call.data.get(CONF_CONFIRM) is not True:
                raise HomeAssistantError(
                    "Controller target write requires confirm: true"
                )

            coordinator, device = _resolve_fermentation_device(
                hass,
                service_call.data.get(CONF_ENTRY_ID),
                int(service_call.data[CONF_DEVICE_ID]),
            )
            if not device.esp_chip_id:
                raise HomeAssistantError("Fermentation device has no ESP controller")

            subscriber = coordinator.esp_mqtt_subscriber
            if subscriber is None:
                raise HomeAssistantError(
                    "Grainfather ESP MQTT subscriber is not available"
                )

            try:
                await subscriber.async_set_target_temperature(
                    device.esp_chip_id,
                    float(service_call.data[CONF_TEMPERATURE]),
                )
            except (ConnectionError, TimeoutError, ValueError) as err:
                raise HomeAssistantError(str(err)) from err

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE,
            async_handle_set_controller_target_temperature,
            schema=SET_CONTROLLER_TARGET_TEMPERATURE_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_ADJUST_CURRENT_STEP_TEMPERATURE):

        async def async_handle_adjust_current_step_temperature(service_call) -> None:
            coordinator = _get_coordinator(hass, service_call.data.get(CONF_ENTRY_ID))
            _, brew_session_id = _resolve_batch_target(
                coordinator,
                service_call.data.get(CONF_BREW_SESSION_ID),
                service_call.data.get(CONF_RECIPE_ID),
            )
            session = _find_session_by_batch_id(coordinator, brew_session_id)
            if session is None:
                raise HomeAssistantError(f"Brew session {brew_session_id} not found")

            step_index, current_step, _, _ = _resolve_current_fermentation_step(session)
            if current_step.temperature is None:
                raise HomeAssistantError("Current fermentation step has no temperature")
            if session.recipe_id is None or session.batch_id is None:
                raise HomeAssistantError(
                    "Cannot resolve recipe_id or batch_id for this session"
                )

            new_temperature = round(float(service_call.data[CONF_TEMPERATURE]), 2)
            await coordinator.api.async_set_fermentation_step_duration(
                session.recipe_id,
                int(session.batch_id),
                step_index,
                temperature=new_temperature,
            )
            coordinator.note_user_action()

        hass.services.async_register(
            DOMAIN,
            SERVICE_ADJUST_CURRENT_STEP_TEMPERATURE,
            async_handle_adjust_current_step_temperature,
            schema=ADJUST_CURRENT_STEP_TEMPERATURE_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_ADJUST_CURRENT_STEP_DURATION):

        async def async_handle_adjust_current_step_duration(service_call) -> None:
            coordinator = _get_coordinator(hass, service_call.data.get(CONF_ENTRY_ID))
            _, brew_session_id = _resolve_batch_target(
                coordinator,
                service_call.data.get(CONF_BREW_SESSION_ID),
                service_call.data.get(CONF_RECIPE_ID),
            )
            session = _find_session_by_batch_id(coordinator, brew_session_id)
            if session is None:
                raise HomeAssistantError(f"Brew session {brew_session_id} not found")

            step_index, current_step, _, _ = _resolve_current_fermentation_step(session)
            if current_step.duration is None:
                raise HomeAssistantError("Current fermentation step has no duration")
            if session.recipe_id is None or session.batch_id is None:
                raise HomeAssistantError(
                    "Cannot resolve recipe_id or batch_id for this session"
                )

            new_duration = max(1, int(service_call.data[CONF_DURATION_MINUTES]))

            await coordinator.api.async_set_fermentation_step_duration(
                session.recipe_id,
                int(session.batch_id),
                step_index,
                duration_minutes=new_duration,
            )
            coordinator.note_user_action()

        hass.services.async_register(
            DOMAIN,
            SERVICE_ADJUST_CURRENT_STEP_DURATION,
            async_handle_adjust_current_step_duration,
            schema=ADJUST_CURRENT_STEP_DURATION_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_ADVANCE_TO_NEXT_FERMENTATION_STEP):

        async def async_handle_advance_to_next_fermentation_step(service_call) -> None:
            coordinator = _get_coordinator(hass, service_call.data.get(CONF_ENTRY_ID))
            _, brew_session_id = _resolve_batch_target(
                coordinator,
                service_call.data.get(CONF_BREW_SESSION_ID),
                service_call.data.get(CONF_RECIPE_ID),
            )
            session = _find_session_by_batch_id(coordinator, brew_session_id)
            if session is None:
                raise HomeAssistantError(f"Brew session {brew_session_id} not found")
            if session.recipe_id is None or session.batch_id is None:
                raise HomeAssistantError(
                    "Cannot resolve recipe_id or batch_id for this session"
                )

            step_index, current_step, minutes_elapsed, _ = (
                _resolve_current_fermentation_step(session)
            )
            if step_index >= len(session.fermentation_steps) - 1:
                raise HomeAssistantError(
                    "Current fermentation step is already the last step"
                )

            # Move schedule boundary to now by shortening the current step to
            # elapsed minutes. If fermentation just started, use one minute.
            new_duration = max(1, int(minutes_elapsed))
            if current_step.duration is not None:
                new_duration = min(int(current_step.duration), new_duration)

            await coordinator.api.async_set_fermentation_step_duration(
                session.recipe_id,
                int(session.batch_id),
                step_index,
                duration_minutes=new_duration,
            )
            coordinator.note_user_action()

        hass.services.async_register(
            DOMAIN,
            SERVICE_ADVANCE_TO_NEXT_FERMENTATION_STEP,
            async_handle_advance_to_next_fermentation_step,
            schema=ADVANCE_TO_NEXT_FERMENTATION_STEP_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_BREW_SESSION_STATUS):

        async def async_handle_set_brew_session_status(service_call) -> None:
            coordinator = _get_coordinator(hass, service_call.data.get(CONF_ENTRY_ID))
            recipe_id, brew_session_id = _resolve_batch_target(
                coordinator,
                service_call.data.get(CONF_BREW_SESSION_ID),
                service_call.data.get(CONF_RECIPE_ID),
            )
            try:
                status = normalize_brew_session_status(service_call.data[CONF_STATUS])
            except ValueError as err:
                raise HomeAssistantError(str(err)) from err

            await coordinator.api.async_set_brew_session_status(
                recipe_id,
                brew_session_id,
                status,
            )
            coordinator.note_user_action()

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_BREW_SESSION_STATUS,
            async_handle_set_brew_session_status,
            schema=SET_STATUS_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_FERMENTATION_STEPS):

        async def async_handle_set_fermentation_steps(service_call) -> None:
            coordinator = _get_coordinator(hass, service_call.data.get(CONF_ENTRY_ID))
            recipe_id, brew_session_id = _resolve_batch_target(
                coordinator,
                service_call.data.get(CONF_BREW_SESSION_ID),
                service_call.data.get(CONF_RECIPE_ID),
            )
            await coordinator.api.async_set_fermentation_steps(
                recipe_id,
                brew_session_id,
                service_call.data[CONF_FERMENTATION_STEPS],
            )
            coordinator.note_user_action()

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_FERMENTATION_STEPS,
            async_handle_set_fermentation_steps,
            schema=SET_FERMENTATION_STEPS_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_FERMENTATION_STEP_DURATION):

        async def async_handle_set_fermentation_step_duration(service_call) -> None:
            coordinator = _get_coordinator(hass, service_call.data.get(CONF_ENTRY_ID))
            recipe_id, brew_session_id = _resolve_batch_target(
                coordinator,
                service_call.data.get(CONF_BREW_SESSION_ID),
                service_call.data.get(CONF_RECIPE_ID),
            )
            await coordinator.api.async_set_fermentation_step_duration(
                recipe_id,
                brew_session_id,
                service_call.data[CONF_STEP_INDEX],
                service_call.data.get(CONF_DURATION_MINUTES),
                temperature=service_call.data.get(CONF_TEMPERATURE),
                is_ramp_step=service_call.data.get(CONF_IS_RAMP_STEP),
                finish_temperature=service_call.data.get(CONF_FINISH_TEMPERATURE),
                set_finish_temperature=CONF_FINISH_TEMPERATURE in service_call.data,
            )
            coordinator.note_user_action()

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_FERMENTATION_STEP_DURATION,
            async_handle_set_fermentation_step_duration,
            schema=SET_FERMENTATION_STEP_DURATION_SCHEMA,
        )

    if not hass.services.has_service(
        DOMAIN, SERVICE_CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE
    ):

        async def async_handle_clear_fermentation_step_finish_temperature(
            service_call,
        ) -> None:
            coordinator = _get_coordinator(hass, service_call.data.get(CONF_ENTRY_ID))
            recipe_id, brew_session_id = _resolve_batch_target(
                coordinator,
                service_call.data.get(CONF_BREW_SESSION_ID),
                service_call.data.get(CONF_RECIPE_ID),
            )
            await coordinator.api.async_set_fermentation_step_duration(
                recipe_id,
                brew_session_id,
                service_call.data[CONF_STEP_INDEX],
                finish_temperature=None,
                set_finish_temperature=True,
            )
            coordinator.note_user_action()

        hass.services.async_register(
            DOMAIN,
            SERVICE_CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE,
            async_handle_clear_fermentation_step_finish_temperature,
            schema=CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE_SCHEMA,
        )


async def _async_create_helpers(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create dashboard filter helpers if they don't exist."""
    # input_number helper: max sessions to display
    max_sessions_entity = "input_number.grainfather_max_sessions"
    if hass.states.get(max_sessions_entity) is None:
        try:
            await hass.services.async_call(
                "input_number",
                "create",
                {
                    "name": "Grainfather: Max sessions",
                    "icon": "mdi:counter",
                    "min": 1,
                    "max": 100,
                    "step": 1,
                    "initial": 20,
                    "mode": "slider",
                    "unit_of_measurement": "",
                    "unique_id": f"{entry.entry_id}_max_sessions",
                },
                blocking=True,
            )
        except Exception:
            # Fallback: set state directly if service doesn't work
            hass.states.async_set(
                max_sessions_entity,
                "20",
                {
                    "friendly_name": "Grainfather: Max sessions",
                    "icon": "mdi:counter",
                    "unit_of_measurement": "",
                    "min": 1,
                    "max": 100,
                    "step": 1,
                    "mode": "slider",
                },
            )

    # input_boolean helpers: filter by status
    statuses = {
        "planning": "Pencil",
        "brewing": "Kettle",
        "fermenting": "Flask",
        "conditioning": "Wine Bottle",
        "serving": "Beer",
        "completed": "Check Circle",
    }

    for status_key, icon_name in statuses.items():
        helper_entity = f"input_boolean.grainfather_show_{status_key}"
        if hass.states.get(helper_entity) is None:
            try:
                await hass.services.async_call(
                    "input_boolean",
                    "create",
                    {
                        "name": f"Sessions: {status_key.capitalize()}",
                        "icon": f"mdi:{icon_name.replace(' ', '-').lower()}",
                        "unique_id": f"{entry.entry_id}_show_{status_key}",
                    },
                    blocking=True,
                )
            except Exception:
                # Fallback: set state directly
                hass.states.async_set(
                    helper_entity,
                    "on",
                    {
                        "friendly_name": f"Sessions: {status_key.capitalize()}",
                        "icon": f"mdi:{icon_name.replace(' ', '-').lower()}",
                    },
                )


def _get_coordinator(
    hass: HomeAssistant,
    entry_id: str | None,
) -> GrainfatherDataUpdateCoordinator:
    coordinators: dict[str, GrainfatherDataUpdateCoordinator] = hass.data.get(
        DOMAIN, {}
    )
    if not coordinators:
        raise HomeAssistantError("No Grainfather entries are loaded")

    if entry_id:
        coordinator = coordinators.get(entry_id)
        if coordinator is None:
            raise HomeAssistantError(f"Unknown Grainfather entry_id: {entry_id}")
        return coordinator

    return next(iter(coordinators.values()))


def _resolve_fermentation_device(
    hass: HomeAssistant,
    entry_id: str | None,
    device_id: int,
) -> tuple[GrainfatherDataUpdateCoordinator, GrainfatherFermentationDevice]:
    """Find exactly one fermentation device; reject ambiguous account matches."""
    if entry_id:
        candidates = [_get_coordinator(hass, entry_id)]
    else:
        candidates = list(hass.data.get(DOMAIN, {}).values())
        if not candidates:
            raise HomeAssistantError("No Grainfather entries are loaded")

    matches = [
        (coordinator, device)
        for coordinator in candidates
        for device in coordinator.data.fermentation_devices
        if device.device_id == device_id
    ]
    if not matches:
        raise HomeAssistantError(f"Fermentation device {device_id} not found")
    if len(matches) > 1:
        raise HomeAssistantError(
            f"Fermentation device {device_id} is ambiguous; specify entry_id"
        )
    return matches[0]


def _resolve_batch_target(
    coordinator: GrainfatherDataUpdateCoordinator,
    brew_session_id: int | None,
    recipe_id: int | None,
) -> tuple[int, int]:
    sessions = coordinator.data.brew_sessions
    if not sessions:
        raise HomeAssistantError("No Grainfather brew sessions found")

    if brew_session_id is not None:
        if recipe_id is not None:
            return recipe_id, brew_session_id
        for session in sessions:
            if (
                session.batch_id is not None
                and int(session.batch_id) == brew_session_id
            ):
                if session.recipe_id is None:
                    raise HomeAssistantError(
                        f"Cannot resolve recipe_id for session {brew_session_id}"
                    )
                return session.recipe_id, brew_session_id
        raise HomeAssistantError(f"Brew session {brew_session_id} not found")

    # Default to first fermenting session, then first session in list
    for session in sessions:
        if (
            session.status == 20
            and session.recipe_id is not None
            and session.batch_id is not None
        ):
            return session.recipe_id, int(session.batch_id)

    first = sessions[0]
    if first.recipe_id is None or first.batch_id is None:
        raise HomeAssistantError(
            "Cannot resolve target brew session: missing recipe_id or batch_id"
        )
    return first.recipe_id, int(first.batch_id)


def _validate_step_field_update_request(value: dict) -> dict:
    if any(
        key in value
        for key in (
            CONF_DURATION_MINUTES,
            CONF_TEMPERATURE,
            CONF_IS_RAMP_STEP,
            CONF_FINISH_TEMPERATURE,
        )
    ):
        return value

    raise vol.Invalid(
        "At least one field must be provided: duration_minutes, temperature, "
        "is_ramp_step, or finish_temperature"
    )


def _find_session_by_batch_id(
    coordinator: GrainfatherDataUpdateCoordinator,
    brew_session_id: int,
):
    for session in coordinator.data.brew_sessions:
        if session.batch_id is not None and int(session.batch_id) == int(
            brew_session_id
        ):
            return session
    return None


def _resolve_current_fermentation_step(session):
    steps = tuple(session.fermentation_steps or tuple())
    if not steps:
        raise HomeAssistantError("Brew session has no fermentation steps")

    fermentation_start = _parse_datetime_utc(session.fermentation_start_date)
    if fermentation_start is None:
        # If no start date is known, default to first step.
        return 0, steps[0], 0.0, float(steps[0].duration or 0)

    now = datetime.now(UTC)
    elapsed_total = max(0.0, (now - fermentation_start).total_seconds() / 60.0)

    cursor = 0.0
    for idx, step in enumerate(steps):
        duration = max(0.0, float(step.duration or 0))
        next_cursor = cursor + duration

        if idx == len(steps) - 1 or elapsed_total < next_cursor:
            elapsed_in_step = max(0.0, elapsed_total - cursor)
            remaining_in_step = max(0.0, next_cursor - elapsed_total)
            return idx, step, elapsed_in_step, remaining_in_step

        cursor = next_cursor

    return len(steps) - 1, steps[-1], 0.0, 0.0


def _parse_datetime_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
