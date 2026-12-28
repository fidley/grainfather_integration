from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, call, patch

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.grainfather.api import (
    GrainfatherAccount,
    GrainfatherSnapshot,
    brew_session_device_identifier,
    brew_session_unique_fragment,
    parse_batch_payload,
    parse_fermentation_device_payload,
)
from custom_components.grainfather.const import (
    CONF_BREW_SESSION_ID,
    CONF_CONFIRM,
    CONF_DEVICE_ID,
    CONF_DURATION_MINUTES,
    CONF_EMAIL,
    CONF_ENTRY_ID,
    CONF_FERMENTATION_STEPS,
    CONF_FINISH_TEMPERATURE,
    CONF_IS_RAMP_STEP,
    CONF_PASSWORD,
    CONF_STATUS,
    CONF_STEP_INDEX,
    CONF_TEMPERATURE,
    DOMAIN,
    SERVICE_ADJUST_CURRENT_STEP_DURATION,
    SERVICE_ADJUST_CURRENT_STEP_TEMPERATURE,
    SERVICE_ADVANCE_TO_NEXT_FERMENTATION_STEP,
    SERVICE_CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE,
    SERVICE_SET_BREW_SESSION_STATUS,
    SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE,
    SERVICE_SET_FERMENTATION_STEP_DURATION,
    SERVICE_SET_FERMENTATION_STEPS,
)

_ALL_SERVICES = (
    SERVICE_ADJUST_CURRENT_STEP_TEMPERATURE,
    SERVICE_ADJUST_CURRENT_STEP_DURATION,
    SERVICE_ADVANCE_TO_NEXT_FERMENTATION_STEP,
    SERVICE_SET_BREW_SESSION_STATUS,
    SERVICE_SET_FERMENTATION_STEPS,
    SERVICE_SET_FERMENTATION_STEP_DURATION,
    SERVICE_CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE,
)


def _snapshot(
    *,
    status: int = 20,
    controller_temperature: float = 20.4,
    hydrometer=False,
    second_step=False,
):
    fermentation_steps = [
        {
            "id": 11,
            "name": "Primary",
            "temperature": 20.0,
            "time": 120,
            "order": 1,
            "time_unit_id": 2,
            "is_ramp_step": False,
            "finish_temperature": 21.0,
        }
    ]
    if second_step:
        fermentation_steps[0]["time"] = 999999
        fermentation_steps.append(
            {
                "id": 12,
                "name": "Conditioning",
                "temperature": 18.0,
                "time": 60,
                "order": 2,
                "time_unit_id": 2,
                "is_ramp_step": False,
                "finish_temperature": None,
            }
        )

    session = parse_batch_payload(
        {
            "id": 1001,
            "recipe_id": 700,
            "batch_number": 42,
            "name": "Runtime Test Recipe",
            "session_name": "Runtime Test Batch",
            "status": status,
            "fermentation_start_date": "2026-08-06T14:00:00Z",
            "fermentation_devices": [30],
            "fermentation_steps": fermentation_steps,
        }
    )
    assert session is not None
    devices = [
        parse_fermentation_device_payload(
            {
                "id": 30,
                "name": "Runtime Controller",
                "fermentation_device_type_id": 30,
                "brew_session_id": 1001,
                "last_temperature": controller_temperature,
            }
        )
    ]
    if hydrometer:
        devices.append(
            parse_fermentation_device_payload(
                {
                    "id": 10,
                    "name": "Runtime Hydrometer",
                    "fermentation_device_type_id": 10,
                    "brew_session_id": 1001,
                    "last_temperature": 19.1,
                    "last_sg": 1.012,
                }
            )
        )
    return GrainfatherSnapshot(
        account=GrainfatherAccount(None, None, None, None),
        brew_sessions=(session,),
        fermentation_devices=tuple(devices),
        fermentation_history_by_device_id={},
    )


def _entity_id(hass, platform: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


def _config_entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="brewer@example.com",
        data={CONF_EMAIL: "Brewer@Example.com", CONF_PASSWORD: "test-password"},
    )
    entry.add_to_hass(hass)
    return entry


async def _setup_entry(hass, snapshot, entry=None):
    entry = entry or _config_entry(hass)
    with (
        patch(
            "custom_components.grainfather.api.GrainfatherApiClient.async_get_snapshot",
            new_callable=AsyncMock,
            return_value=snapshot,
        ),
        patch(
            "custom_components.grainfather."
            "GrainfatherHistoryImporter.async_import_full_history",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.grainfather._async_register_card_resources",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.grainfather._async_create_helpers",
            new_callable=AsyncMock,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_config_entry_runtime_registers_and_updates_entities(hass) -> None:
    """Real platform forwarding exposes state, topology, and dynamic devices."""
    first_snapshot = _snapshot()
    entry = await _setup_entry(hass, first_snapshot)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    fragment = brew_session_unique_fragment(first_snapshot.brew_sessions[0])

    assert entry.state.name == "LOADED"
    assert all(hass.services.has_service(DOMAIN, service) for service in _ALL_SERVICES)

    batch_number = _entity_id(
        hass, "sensor", f"{entry.entry_id}_session_{fragment}_batch_number"
    )
    controller_temperature = _entity_id(
        hass, "sensor", f"{entry.entry_id}_fermdevice_30_temperature"
    )
    active_charge = _entity_id(
        hass, "sensor", f"{entry.entry_id}_fermdevice_30_active_charge"
    )
    _entity_id(hass, "sensor", f"{entry.entry_id}_fermdevice_30_target_temperature")
    status = _entity_id(
        hass, "select", f"{entry.entry_id}_session_{fragment}_status_select"
    )
    ramp = _entity_id(
        hass, "select", f"{entry.entry_id}_session_{fragment}_step_0_ramp_select"
    )
    duration = _entity_id(
        hass, "number", f"{entry.entry_id}_session_{fragment}_step_0_duration"
    )
    temperature = _entity_id(
        hass, "number", f"{entry.entry_id}_session_{fragment}_step_0_temperature"
    )
    finish_temperature = _entity_id(
        hass, "number", f"{entry.entry_id}_session_{fragment}_step_0_finish_temperature"
    )

    batch_number_state = hass.states.get(batch_number)
    assert batch_number_state is not None
    assert batch_number_state.state == "42"
    assert batch_number_state.attributes["is_current_batch"] is True
    assert batch_number_state.attributes["temperature_statistic_id"].endswith(
        "batch_1001_temperature"
    )
    assert hass.states.get(controller_temperature).state == "20.4"
    assert hass.states.get(active_charge).state == "Runtime Test Batch"
    assert hass.states.get(status).state == "fermenting"
    assert hass.states.get(ramp).state == "off"
    assert hass.states.get(duration).state == "2.0"
    assert hass.states.get(temperature).state == "20.0"
    assert hass.states.get(finish_temperature).state == "21.0"

    device_registry = dr.async_get(hass)
    devices_by_identifier = {
        identifier: device
        for device in dr.async_entries_for_config_entry(
            device_registry, entry.entry_id
        )
        for identifier in device.identifiers
    }
    batch_device = devices_by_identifier.get(
        (DOMAIN, brew_session_device_identifier(first_snapshot.brew_sessions[0]))
    )
    controller_device = devices_by_identifier.get((DOMAIN, "fermdevice_30"))
    assert batch_device is not None
    assert controller_device is not None
    assert controller_device.via_device_id == batch_device.id

    coordinator.async_set_updated_data(
        _snapshot(status=30, controller_temperature=18.7, hydrometer=True)
    )
    await hass.async_block_till_done()

    assert hass.states.get(batch_number).attributes["is_current_batch"] is False
    assert hass.states.get(active_charge).state == STATE_UNKNOWN
    assert hass.states.get(controller_temperature).state == "18.7"
    assert (
        hass.states.get(
            _entity_id(hass, "sensor", f"{entry.entry_id}_fermdevice_10_temperature")
        ).state
        == "19.1"
    )
    assert (
        hass.states.get(
            _entity_id(hass, "sensor", f"{entry.entry_id}_fermdevice_10_gravity")
        ).state
        == "1.012"
    )
    assert (
        hass.states.get(
            _entity_id(hass, "sensor", f"{entry.entry_id}_fermdevice_10_gravity_plato")
        ).state
        == "3.1"
    )


async def test_setup_prunes_target_records_dispatches_service_and_unloads(hass) -> None:
    """Runtime lifecycle removes only stale target records and unregisters cleanly."""
    snapshot = _snapshot()
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="brewer@example.com",
        data={CONF_EMAIL: "Brewer@Example.com", CONF_PASSWORD: "test-password"},
    )
    other_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="other@example.com",
        disabled_by=ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)

    other_entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    stale_session = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_session_id_999_no_1_batch_number",
        config_entry=entry,
    )
    stale_device = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_fermdevice_999_temperature",
        config_entry=entry,
    )
    legacy_image = entity_registry.async_get_or_create(
        "image", DOMAIN, "legacy-image", config_entry=entry
    )
    other_entity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{other_entry.entry_id}_session_id_999_no_1_batch_number",
        config_entry=other_entry,
    )
    device_registry = dr.async_get(hass)
    stale_device_record = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "fermdevice_999")}
    )

    with (
        patch(
            "custom_components.grainfather.api.GrainfatherApiClient.async_get_snapshot",
            new_callable=AsyncMock,
            return_value=snapshot,
        ),
        patch(
            "custom_components.grainfather."
            "GrainfatherHistoryImporter.async_import_full_history",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.grainfather._async_register_card_resources",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.grainfather._async_create_helpers",
            new_callable=AsyncMock,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entity_registry.async_get(stale_session.entity_id) is None
    assert entity_registry.async_get(stale_device.entity_id) is None
    assert entity_registry.async_get(legacy_image.entity_id) is None
    assert entity_registry.async_get(other_entity.entity_id) is not None
    assert device_registry.async_get(stale_device_record.id) is None

    coordinator = hass.data[DOMAIN][entry.entry_id]
    with (
        patch.object(
            coordinator.api, "async_set_brew_session_status", new_callable=AsyncMock
        ) as set_status,
        patch("custom_components.grainfather.coordinator.async_call_later") as call_later,
    ):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_BREW_SESSION_STATUS,
            {
                CONF_ENTRY_ID: entry.entry_id,
                CONF_BREW_SESSION_ID: 1001,
                CONF_STATUS: "conditioning",
            },
            blocking=True,
        )
        await hass.async_block_till_done()
    set_status.assert_awaited_once_with(700, 1001, 30)
    # The new status is shown immediately; the confirming re-poll is delayed.
    call_later.assert_called_once()
    assert any(
        str(session.batch_id) == "1001" and session.status == 30
        for session in coordinator.data.brew_sessions
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert (
        hass.states.get(
            _entity_id(
                hass,
                "sensor",
                f"{entry.entry_id}_session_id_1001_no_42_batch_number",
            )
        ).state
        == STATE_UNAVAILABLE
    )
    assert entry.entry_id not in hass.data[DOMAIN]
    assert not any(
        hass.services.has_service(DOMAIN, service) for service in _ALL_SERVICES
    )


async def test_services_dispatch_all_fermentation_mutations(hass) -> None:
    """Services validate payloads and route every fermentation mutation to its API."""
    entry = await _setup_entry(hass, _snapshot(second_step=True))
    coordinator = hass.data[DOMAIN][entry.entry_id]
    target = {CONF_ENTRY_ID: entry.entry_id, CONF_BREW_SESSION_ID: 1001}
    steps = [{"name": "Updated", "temperature": 19.5, "time": 90}]

    with (
        patch.object(
            coordinator.api,
            "async_set_fermentation_step_duration",
            new_callable=AsyncMock,
        ) as update_step,
        patch.object(
            coordinator.api,
            "async_set_fermentation_steps",
            new_callable=AsyncMock,
        ) as update_steps,
        patch.object(coordinator, "note_user_action") as note_user_action,
    ):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_ADJUST_CURRENT_STEP_TEMPERATURE,
            {**target, CONF_TEMPERATURE: 20.126},
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_ADJUST_CURRENT_STEP_DURATION,
            {**target, CONF_DURATION_MINUTES: 0},
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_ADVANCE_TO_NEXT_FERMENTATION_STEP,
            target,
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_FERMENTATION_STEPS,
            {**target, CONF_FERMENTATION_STEPS: steps},
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_FERMENTATION_STEP_DURATION,
            {
                **target,
                CONF_STEP_INDEX: 1,
                CONF_DURATION_MINUTES: 55,
                CONF_TEMPERATURE: 17.6,
                CONF_IS_RAMP_STEP: True,
                CONF_FINISH_TEMPERATURE: 18.0,
            },
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_CLEAR_FERMENTATION_STEP_FINISH_TEMPERATURE,
            {**target, CONF_STEP_INDEX: 1},
            blocking=True,
        )

    assert update_step.await_args_list[:2] == [
        call(700, 1001, 0, temperature=20.13),
        call(700, 1001, 0, duration_minutes=1),
    ]
    advance_call = update_step.await_args_list[2]
    assert advance_call.args == (700, 1001, 0)
    assert advance_call.kwargs["duration_minutes"] > 0
    assert update_step.await_args_list[3:] == [
        call(
            700,
            1001,
            1,
            55,
            temperature=17.6,
            is_ramp_step=True,
            finish_temperature=18.0,
            set_finish_temperature=True,
        ),
        call(700, 1001, 1, finish_temperature=None, set_finish_temperature=True),
    ]
    update_steps.assert_awaited_once_with(700, 1001, steps)
    assert note_user_action.call_count == 6


class _FakeEspSubscriber:
    instances: list["_FakeEspSubscriber"] = []

    def __init__(self, *, user_id, chip_ids, runtime_store, on_update) -> None:
        self.user_id = user_id
        self.chip_ids = chip_ids
        self.running = False
        self.async_stop = AsyncMock(side_effect=self._stop)
        self.async_set_target_temperature = AsyncMock()
        _FakeEspSubscriber.instances.append(self)

    def start(self) -> None:
        self.running = True

    async def _stop(self) -> None:
        self.running = False


def _esp_snapshot(chip_id: str = "prd-WFC-B12-AbC") -> GrainfatherSnapshot:
    snapshot = _snapshot()
    device = snapshot.fermentation_devices[0]
    device.esp_chip_id = chip_id
    return replace(
        snapshot,
        account=GrainfatherAccount("4242", "brewer@example.com", None, None),
    )


async def test_esp_mqtt_subscriber_and_supervised_target_service(hass) -> None:
    _FakeEspSubscriber.instances = []
    with patch(
        "custom_components.grainfather.GrainfatherEspMqttSubscriber",
        _FakeEspSubscriber,
    ):
        entry = await _setup_entry(hass, _esp_snapshot())

    assert len(_FakeEspSubscriber.instances) == 1
    subscriber = _FakeEspSubscriber.instances[0]
    assert subscriber.user_id == "4242"
    # MQTT topics are case-sensitive: the API casing must be preserved.
    assert subscriber.chip_ids == ("prd-WFC-B12-AbC",)
    assert subscriber.running
    assert hass.services.has_service(DOMAIN, SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE)

    async def _call(**data):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE,
            {CONF_DEVICE_ID: 30, CONF_TEMPERATURE: 18.5, **data},
            blocking=True,
        )

    with pytest.raises(HomeAssistantError, match="confirm"):
        await _call(**{CONF_CONFIRM: False})
    with pytest.raises(HomeAssistantError, match="not found"):
        await _call(**{CONF_CONFIRM: True, CONF_DEVICE_ID: 999})
    subscriber.async_set_target_temperature.assert_not_awaited()

    subscriber.async_set_target_temperature.side_effect = TimeoutError("no readback")
    with pytest.raises(HomeAssistantError, match="no readback"):
        await _call(**{CONF_CONFIRM: True})

    subscriber.async_set_target_temperature.side_effect = None
    await _call(**{CONF_CONFIRM: True, CONF_ENTRY_ID: entry.entry_id})
    subscriber.async_set_target_temperature.assert_awaited_with(
        "prd-WFC-B12-AbC", 18.5
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    subscriber.async_stop.assert_awaited()
    assert not hass.services.has_service(
        DOMAIN, SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE
    )


async def test_target_service_rejects_device_without_esp_controller(hass) -> None:
    await _setup_entry(hass, _snapshot())

    with pytest.raises(HomeAssistantError, match="no ESP controller"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_CONTROLLER_TARGET_TEMPERATURE,
            {CONF_DEVICE_ID: 30, CONF_TEMPERATURE: 18.5, CONF_CONFIRM: True},
            blocking=True,
        )


async def test_entity_ids_stay_english_for_non_english_language(hass) -> None:
    """Cards rely on English entity ID suffixes; translations must not change them."""
    hass.config.language = "pl"
    snapshot = _snapshot()
    entry = _config_entry(hass)
    fragment = brew_session_unique_fragment(snapshot.brew_sessions[0])
    registry = er.async_get(hass)
    localized = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_session_{fragment}_batch_number",
        config_entry=entry,
        suggested_object_id="42_1001_runtime_test_batch_numer_warki",
        translation_key="session_batch_number",
    )
    user_renamed = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_session_{fragment}_ibu",
        config_entry=entry,
        suggested_object_id="my_ibu",
        translation_key="session_ibu",
    )
    assert localized.entity_id == "sensor.42_1001_runtime_test_batch_numer_warki"

    await _setup_entry(hass, snapshot, entry)

    assert registry.async_get(localized.entity_id) is None
    assert registry.async_get(
        "sensor.42_1001_runtime_test_batch_batch_number"
    ).unique_id == (f"{entry.entry_id}_session_{fragment}_batch_number")
    assert registry.async_get(user_renamed.entity_id) is not None
    assert _entity_id(
        hass, "sensor", f"{entry.entry_id}_fermdevice_30_temperature"
    ) == "sensor.runtime_controller_temperature"
    assert _entity_id(
        hass, "sensor", f"{entry.entry_id}_session_{fragment}_original_gravity"
    ) == "sensor.42_1001_runtime_test_batch_original_gravity"

    # Card editors filter devices by these exact, untranslated models.
    models = {
        device.model
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
    }
    assert models == {"Brew Session", "Fermentation Device"}


async def test_polish_entity_ids_are_migrated_after_switch_to_english(hass) -> None:
    """IDs created under a Polish server must be fixed after switching to English."""
    hass.config.language = "en"
    snapshot = _snapshot()
    entry = _config_entry(hass)
    fragment = brew_session_unique_fragment(snapshot.brew_sessions[0])
    localized = er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_session_{fragment}_batch_number",
        config_entry=entry,
        suggested_object_id="42_1001_runtime_test_batch_numer_warki",
        translation_key="session_batch_number",
    )

    await _setup_entry(hass, snapshot, entry)

    assert er.async_get(hass).async_get(localized.entity_id) is None
    assert _entity_id(
        hass, "sensor", f"{entry.entry_id}_session_{fragment}_batch_number"
    ) == "sensor.42_1001_runtime_test_batch_batch_number"


class _FakeRawSubscriber:
    instances: list["_FakeRawSubscriber"] = []

    def __init__(self, *, user_id, chip_id, on_update, on_message=None) -> None:
        from custom_components.grainfather.equipment_mqtt import (
            GrainfatherRawMqttState,
        )

        self.user_id = user_id
        self.chip_id = chip_id
        self.on_update = on_update
        self.running = False
        self.state = GrainfatherRawMqttState(chip_id=chip_id)
        self.async_stop = AsyncMock(side_effect=self._stop)
        self.async_send_command = AsyncMock(return_value="P1")
        _FakeRawSubscriber.instances.append(self)

    def start(self) -> None:
        self.running = True
        self.state.connected = self.state.subscribed = True

    async def _stop(self) -> None:
        self.running = False


async def test_brewing_equipment_is_discovered_and_mqtt_is_on_demand(hass) -> None:
    from custom_components.grainfather.api import (
        parse_brewing_equipment_payload,
        parse_system_equipment_profiles_payload,
    )

    _FakeRawSubscriber.instances = []
    snapshot = replace(
        _snapshot(),
        account=GrainfatherAccount("118197", "brewer@example.com", None, None),
        brewing_equipment=parse_brewing_equipment_payload(
            {
                "data": [
                    {
                        "id": 110537,
                        "name": "Grainfather-G40",
                        "controller_type_id": 15,
                        "system_equipment_profile_id": 60,
                        "batch_size": 40,
                        "esp_chip_id": "230036000f47313130333031",
                    },
                    {"id": 131122, "name": "No Sparge", "esp_chip_id": None},
                    {
                        "id": 777,
                        "name": "My G70",
                        "controller_type_id": 15,
                        "system_equipment_profile_id": 57,
                        "esp_chip_id": "g70chip",
                    },
                ]
            }
        ),
        system_equipment_profiles=parse_system_equipment_profiles_payload(
            [
                {"id": 60, "name": "Grainfather G40", "controller_type_id": 15},
                {"id": 57, "name": "Grainfather G70", "controller_type_id": 15},
            ]
        ),
    )
    with patch(
        "custom_components.grainfather.coordinator.GrainfatherRawMqttSubscriber",
        _FakeRawSubscriber,
    ):
        entry = await _setup_entry(hass, snapshot)
        prefix = f"{entry.entry_id}_equipment_110537"
        profile = hass.states.get(_entity_id(hass, "sensor", f"{prefix}_profile"))
        assert profile.state == "Grainfather-G40"
        assert profile.attributes["controller_type_id"] == 15
        assert profile.attributes["batch_size"] == 40
        chip = hass.states.get(_entity_id(hass, "sensor", f"{prefix}_chip_id"))
        assert chip.state == "230036000f47313130333031"
        status_id = _entity_id(hass, "sensor", f"{prefix}_mqtt_status")
        switch_id = _entity_id(hass, "switch", f"{prefix}_mqtt")
        assert hass.states.get(switch_id).state == "off"
        assert hass.states.get(status_id).state == "off"
        assert not _FakeRawSubscriber.instances
        system = hass.states.get(
            _entity_id(hass, "sensor", f"{prefix}_system_profile")
        )
        assert system.state == "Grainfather G40"
        assert profile.attributes["system_equipment_profile_name"] == (
            "Grainfather G40"
        )
        assert profile.attributes["live_mqtt_supported"] is True
        # Only a G40 with a chip ID gets live MQTT: not a profile without a
        # chip, and not a G70 even though it shares the controller type.
        for other_id in (131122, 777):
            for platform, key in (("switch", "mqtt"), ("sensor", "mqtt_status")):
                assert (
                    er.async_get(hass).async_get_entity_id(
                        platform, DOMAIN, f"{entry.entry_id}_equipment_{other_id}_{key}"
                    )
                    is None
                )
        g70 = hass.states.get(
            _entity_id(hass, "sensor", f"{entry.entry_id}_equipment_777_profile")
        )
        assert g70.attributes["live_mqtt_supported"] is False

        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": switch_id}, blocking=True
        )
        subscriber = _FakeRawSubscriber.instances[0]
        assert subscriber.user_id == "118197"
        assert subscriber.chip_id == "230036000f47313130333031"
        subscriber.state.messages["status"] = {"received_at": "t", "payload": 1}
        subscriber.on_update()
        await hass.async_block_till_done()
        assert hass.states.get(switch_id).state == "on"
        status = hass.states.get(status_id)
        assert status.state == "subscribed"
        assert status.attributes["messages"] == {
            "status": {"received_at": "t", "payload": 1}
        }

        temperature_id = _entity_id(hass, "sensor", f"{prefix}_g40_temperature")
        heating_id = _entity_id(hass, "binary_sensor", f"{prefix}_g40_heating")
        # Stays available (unknown) so the card can read its attributes.
        assert hass.states.get(temperature_id).state == "unknown"
        subscriber.state.last_event = {
            "data": {"t": 15.42, "tT": 26, "hS": 1, "cM": 2},
            "settings": {"u": 1},
        }
        subscriber.state.last_event_at = datetime.now(UTC)
        subscriber.state.last_command = "L2"
        subscriber.on_update()
        await hass.async_block_till_done()
        temperature = hass.states.get(temperature_id)
        assert temperature.state == "15.42"
        assert temperature.attributes["unit_of_measurement"] == "°C"
        assert hass.states.get(
            _entity_id(hass, "sensor", f"{prefix}_g40_target_temperature")
        ).state == "26.0"
        assert hass.states.get(
            _entity_id(hass, "sensor", f"{prefix}_g40_control_mode")
        ).state == "power"
        assert hass.states.get(heating_id).state == "on"
        command = hass.states.get(
            _entity_id(hass, "sensor", f"{prefix}_g40_last_command")
        )
        assert command.state == "L2"
        assert command.attributes["action"] == "set_control_mode"
        assert command.attributes["equipment_id"] == 110537

        control_id = _entity_id(hass, "switch", f"{prefix}_control")
        assert hass.states.get(control_id).state == "off"
        g40_command = {"equipment_id": 110537, "action": "pump_on"}
        with pytest.raises(HomeAssistantError, match="Remote control is off"):
            await hass.services.async_call(
                DOMAIN, "g40_command", g40_command, blocking=True
            )
        subscriber.async_send_command.assert_not_awaited()

        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": control_id}, blocking=True
        )
        assert hass.states.get(control_id).state == "on"
        await hass.services.async_call(
            DOMAIN, "g40_command", g40_command, blocking=True
        )
        subscriber.async_send_command.assert_awaited_once_with("pump_on", None)
        await hass.services.async_call(
            DOMAIN,
            "g40_command",
            {**g40_command, "action": "set_target_temperature", "value": "66.5"},
            blocking=True,
        )
        subscriber.async_send_command.assert_awaited_with(
            "set_target_temperature", 66.5
        )
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                "g40_command",
                {"equipment_id": 110537, "action": "start_recipe"},
                blocking=True,
            )
        # Commands are only accepted for a G40, not other equipment.
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                DOMAIN,
                "g40_command",
                {"equipment_id": 777, "action": "pump_on"},
                blocking=True,
            )

        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": switch_id}, blocking=True
        )
        subscriber.async_stop.assert_awaited()
        assert hass.states.get(status_id).state == "off"
