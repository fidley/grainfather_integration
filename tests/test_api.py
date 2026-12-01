import asyncio
from typing import Any

from custom_components.grainfather.api import (
    GrainfatherApiClient,
    GrainfatherApiError,
    _select_active_brew_session,
    brew_session_device_identifier,
    brew_session_display_name,
    brew_session_unique_fragment,
    build_brew_session_update_payload,
    parse_accessory_devices_payload,
    parse_account_payload,
    parse_batch_payload,
    parse_brewing_equipment_payload,
    parse_fermentation_device_history_payload,
    parse_fermentation_device_history_points,
    parse_fermentation_devices_payload,
    parse_recipe_payload,
    parse_system_equipment_profiles_payload,
    serialize_recipe_ingredients,
)
from custom_components.grainfather.const import (
    brew_session_status_name,
    normalize_brew_session_status,
)


def test_parse_account_payload() -> None:
    payload = {
        "userId": "user-123",
        "email": "brewer@example.com",
        "firstName": "Brew",
        "lastName": "Master",
    }

    account = parse_account_payload(payload)

    assert account.user_id == "user-123"
    assert account.email == "brewer@example.com"
    assert account.first_name == "Brew"
    assert account.last_name == "Master"


def test_parse_batch_payload() -> None:
    payload = {
        "id": 1378631,
        "session_name": "Orange IPA #271",
        "name": "Orange IPA",
        "condition_date": "2026-04-15T12:00:00.000000Z",
        "fermentation_start_date": "2026-04-08T08:00:00.000000Z",
        "created_at": "2026-04-01T08:15:00.000000Z",
        "batch_number": 271,
        "batch_variant_name": "Fermenter 1",
        "status": 20,
        "original_gravity": 1.0484,
        "final_gravity": 1.0122,
        "fermentation_devices": [80971, 69883],
        "recipe": {
            "name": "Orange IPA",
            "image": {"url": "https://example.com/ipa.jpg"},
        },
        "equipment_profile": {"name": "Grainfather-G40"},
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    assert batch.batch_id == 1378631
    assert batch.recipe_id is None
    assert batch.session_name == "Orange IPA #271"
    assert batch.recipe_name == "Orange IPA"
    assert batch.condition_date == "2026-04-15T12:00:00.000000Z"
    assert batch.fermentation_start_date == "2026-04-08T08:00:00.000000Z"
    assert batch.created_at == "2026-04-01T08:15:00.000000Z"
    assert batch.recipe_image_url == "https://example.com/ipa.jpg"
    assert batch.batch_variant_name == "Fermenter 1"
    assert batch.status == 20
    assert batch.batch_number == 271
    assert batch.original_gravity == 1.0484
    assert batch.final_gravity == 1.0122
    assert batch.fermentation_device_ids == (80971, 69883)
    assert batch.fermentation_device_count == 2
    assert batch.equipment_name == "Grainfather-G40"


def test_parse_batch_payload_reads_style_from_recipe_style_sub_category_name() -> None:
    payload = {
        "id": 1378631,
        "session_name": "Orange IPA #271",
        "recipe": {
            "name": "Orange IPA",
            "recipe_style": {
                "sub_category_name": "American IPA",
            },
        },
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    assert batch.style_name == "American IPA"


def test_parse_batch_payload_reads_style_from_top_level_recipe_style() -> None:
    payload = {
        "id": 1378631,
        "session_name": "Orange IPA #271",
        "recipe_style": {
            "sub_category_name": "American IPA",
        },
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    assert batch.style_name == "American IPA"


def test_parse_batch_payload_reads_recipe_image_url_fallback() -> None:
    payload = {
        "id": 1,
        "session_name": "Session",
        "recipe": {
            "name": "Recipe",
            "image_url": "https://example.com/fallback.jpg",
        },
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    assert batch.recipe_image_url == "https://example.com/fallback.jpg"


def test_parse_batch_payload_reads_date_fields_from_camel_case() -> None:
    payload = {
        "id": 1,
        "sessionName": "Session",
        "conditionDate": "2026-04-20T10:00:00Z",
        "fermentationStartDate": "2026-04-10T08:00:00Z",
        "createdAt": "2026-04-05T07:30:00Z",
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    assert batch.condition_date == "2026-04-20T10:00:00Z"
    assert batch.fermentation_start_date == "2026-04-10T08:00:00Z"
    assert batch.created_at == "2026-04-05T07:30:00Z"


def test_parse_batch_payload_reads_batch_variant_from_object() -> None:
    payload = {
        "id": 1,
        "session_name": "Session",
        "batch_variant": {
            "name": "Fermenter 3",
        },
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    assert batch.batch_variant_name == "Fermenter 3"


def test_parse_recipe_payload_extracts_metrics_and_ingredients() -> None:
    payload = {
        "id": 1104689,
        "name": "Orange IPA",
        "abv": "6.5",
        "ibu": "45.2",
        "srm": "8.1",
        "calories": "210",
        "batch_size": "23",
        "boil_time": "60",
        "og": "1.0484",
        "fg": "1.0122",
        "unit_type_id": 10,
        "fermentables": [
            {
                "name": "Pale Ale Malt",
                "amount": "5.0",
                "ppg": "37",
                "lovibond": "2.5",
                "supplier": "X",
            },
        ],
        "hops": [
            {
                "name": "Citra",
                "amount": "50",
                "aa": "12.0",
                "time": 15,
                "ibu": "20.1",
                "order": 1,
            },
        ],
        "yeasts": [
            {
                "name": "US-05",
                "attenuation": "81",
                "amount": "1",
                "unit": "pkg",
                "product_code": "US05",
            },
        ],
        "mash_steps": [
            {"name": "Mash", "temperature": "66", "time": 60, "order": 0},
        ],
    }

    recipe = parse_recipe_payload(payload)

    assert recipe is not None
    assert recipe.recipe_id == 1104689
    assert recipe.name == "Orange IPA"
    assert recipe.abv == 6.5
    assert recipe.ibu == 45.2
    assert recipe.srm == 8.1
    assert recipe.calories == 210
    assert recipe.batch_size == 23
    assert recipe.boil_time == 60
    assert recipe.og == 1.0484
    assert recipe.fg == 1.0122
    assert recipe.fermentables[0]["name"] == "Pale Ale Malt"
    assert recipe.fermentables[0]["unit"] == "kg"
    assert recipe.fermentables[0]["ppg"] == 37
    assert recipe.hops[0]["name"] == "Citra"
    assert recipe.hops[0]["unit"] == "g"
    assert recipe.hops[0]["aa"] == 12.0
    assert recipe.yeasts[0]["attenuation"] == 81
    assert recipe.mash_steps[0]["temperature"] == 66


def test_parse_recipe_payload_returns_none_for_empty() -> None:
    assert parse_recipe_payload(None) is None
    assert parse_recipe_payload({}) is None


def test_parse_batch_payload_attaches_embedded_recipe() -> None:
    payload = {
        "id": 1378631,
        "session_name": "Orange IPA #271",
        "recipe": {
            "id": 12,
            "name": "Orange IPA",
            "abv": 6.5,
            "ibu": 45.0,
        },
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    assert batch.recipe is not None
    assert batch.recipe.abv == 6.5
    assert batch.recipe.ibu == 45.0


def test_parse_batch_payload_recipe_is_none_without_recipe_object() -> None:
    batch = parse_batch_payload({"id": 1, "session_name": "Session"})

    assert batch is not None
    assert batch.recipe is None


def test_async_get_snapshot_fetches_recipe_only_when_embedded_is_insufficient() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}
            self.recipe_fetch_ids: list[int] = []

        async def async_get_brew_sessions(self) -> list[dict[str, Any]]:
            # Two sessions share recipe 12 (needs fetch); one has a complete recipe 99.
            return [
                {"id": 1, "status": 10, "recipe": {"id": 12, "name": "IPA"}},
                {"id": 2, "status": 10, "recipe": {"id": 12, "name": "IPA"}},
                {
                    "id": 3,
                    "status": 10,
                    "recipe": {
                        "id": 99,
                        "name": "Stout",
                        "abv": 5.0,
                        "ibu": 30.0,
                        "srm": 40.0,
                        "calories": 180.0,
                        "batch_size": 20.0,
                        "boil_time": 60,
                        "hops": [{"name": "Fuggle"}],
                    },
                },
            ]

        async def async_get_recipe(self, recipe_id: int) -> dict[str, Any]:
            self.recipe_fetch_ids.append(recipe_id)
            return {
                "id": recipe_id,
                "name": "IPA",
                "abv": 6.5,
                "ibu": 45.0,
                "srm": 8.0,
                "calories": 210.0,
                "batch_size": 23.0,
                "boil_time": 60,
                "hops": [{"name": "Citra"}],
            }

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del method, path, json_payload, query_params, retry_on_auth_error
            return []

        async def async_get_fermentation_device_history(
            self,
            device_id: int,
            *,
            from_date: str = "2001-01-07",
            data_format: str = "raw",
            metric: bool = True,
        ) -> list[dict[str, Any]]:
            del device_id, from_date, data_format, metric
            return []

    client = FakeGrainfatherApiClient()

    snapshot = asyncio.run(client.async_get_snapshot())

    # Recipe 12 is cached for its second session; recipe 99 is never fetched.
    assert client.recipe_fetch_ids == [12]
    sessions = {s.batch_id: s for s in snapshot.brew_sessions}
    assert sessions[1].recipe is not None and sessions[1].recipe.abv == 6.5
    assert sessions[2].recipe is not None and sessions[2].recipe.abv == 6.5
    assert sessions[3].recipe is not None and sessions[3].recipe.abv == 5.0


def test_async_get_snapshot_recipe_fetch_failure_degrades_gracefully() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}

        async def async_get_brew_sessions(self) -> list[dict[str, Any]]:
            return [{"id": 1, "status": 10, "recipe": {"id": 12, "name": "IPA"}}]

        async def async_get_recipe(self, recipe_id: int) -> dict[str, Any]:
            raise GrainfatherApiError("boom")

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del method, path, json_payload, query_params, retry_on_auth_error
            return []

        async def async_get_fermentation_device_history(
            self,
            device_id: int,
            *,
            from_date: str = "2001-01-07",
            data_format: str = "raw",
            metric: bool = True,
        ) -> list[dict[str, Any]]:
            del device_id, from_date, data_format, metric
            return []

    client = FakeGrainfatherApiClient()

    snapshot = asyncio.run(client.async_get_snapshot())

    assert len(snapshot.brew_sessions) == 1
    # Embedded (limited) recipe is kept; metrics stay None without raising.
    assert snapshot.brew_sessions[0].recipe is not None
    assert snapshot.brew_sessions[0].recipe.abv is None


def test_serialize_recipe_ingredients_caps_and_handles_none() -> None:
    payload = {
        "id": 1,
        "name": "IPA",
        "unit_type_id": 20,
        "fermentables": [{"name": f"F{i}"} for i in range(50)],
        "hops": [{"name": "Citra", "amount": "1.5"}],
        "yeasts": [],
        "mash_steps": [{"name": "Mash", "temperature": 66}],
    }
    recipe = parse_recipe_payload(payload)

    serialized = serialize_recipe_ingredients(recipe, 30)

    assert len(serialized["fermentables"]) == 30
    assert serialized["fermentables"][0]["name"] == "F0"
    assert serialized["hops"] == [
        {
            "name": "Citra",
            "amount": 1.5,
            "unit": "oz",
            "aa": None,
            "time": None,
            "ibu": None,
            "order": None,
        }
    ]
    assert serialized["yeasts"] == []
    assert serialized["mash_steps"][0]["temperature"] == 66

    # None recipe yields empty lists (empty-list handling).
    empty = serialize_recipe_ingredients(None, 30)
    assert empty == {"fermentables": [], "hops": [], "yeasts": [], "mash_steps": []}


def test_parse_batch_payload_retains_raw_conditioning_and_priming_fields() -> None:
    payload = {
        "id": 1378631,
        "session_name": "Orange IPA #271",
        "pre_boil_gravity": 1.041,
        "conditioning_temperature": 4.0,
        "conditioning_duration": 14,
        "ferment_volume_actual": 22.5,
        "priming_sugar_type": "Dextrose",
        "priming_sugar_amount": 120.0,
    }

    batch = parse_batch_payload(payload)

    assert batch is not None
    # Raw fields the sensor readers consume must survive in raw_payload.
    assert batch.raw_payload["pre_boil_gravity"] == 1.041
    assert batch.raw_payload["conditioning_temperature"] == 4.0
    assert batch.raw_payload["conditioning_duration"] == 14
    assert batch.raw_payload["ferment_volume_actual"] == 22.5
    assert batch.raw_payload["priming_sugar_type"] == "Dextrose"
    assert batch.raw_payload["priming_sugar_amount"] == 120.0
    # Missing keys are simply absent, so readers fall back to None.
    assert "ferment_volume_est" not in batch.raw_payload


def test_parse_fermentation_devices_payload() -> None:
    payload = [
        {
            "id": 80971,
            "name": "Yellow Rapt Pill 29-84",
            "fermentation_device_type_id": 72,
            "brew_session_id": 1378631,
            "last_heard": "2026-04-07T10:47:55.000000Z",
            "last_sg": "1.0122",
            "last_temperature": "5.81",
            "is_controller_linked": None,
            "brew_session": {"session_name": "Orange IPA #271"},
        }
    ]

    devices = parse_fermentation_devices_payload(payload)

    assert len(devices) == 1
    assert devices[0].device_id == 80971
    assert devices[0].linked_brew_session_name == "Orange IPA #271"
    assert devices[0].last_specific_gravity == 1.0122
    assert devices[0].last_temperature == 5.81


def test_build_brew_session_update_payload_updates_status_and_steps() -> None:
    payload = {
        "id": 1378631,
        "status": 20,
        "user": {"id": 1, "api_token": "secret-token"},
        "fermentation_steps": [
            {
                "id": 1,
                "name": "Old step",
                "temperature": 20,
                "time": 1440,
                "order": 0,
                "time_unit_id": 30,
                "is_ramp_step": False,
            }
        ],
    }

    updated = build_brew_session_update_payload(
        payload,
        status=30,
        fermentation_steps=[
            {"name": "New step", "temperature": 18, "time": 2880},
        ],
    )

    assert updated["status"] == 30
    assert updated["user"] == {"id": 1}
    assert updated["fermentation_steps"][0]["name"] == "New step"
    assert updated["fermentation_steps"][0]["brew_session_id"] == 1378631
    assert updated["fermentation_steps"][0]["time_unit_id"] == 30


def test_select_active_brew_session_prefers_latest_active() -> None:
    payload = {
        "data": [
            {
                "id": 1,
                "is_active": True,
                "updated_at": "2026-04-03T16:15:07.000000Z",
            },
            {
                "id": 2,
                "is_active": True,
                "updated_at": "2026-04-07T10:47:55.000000Z",
            },
            {
                "id": 3,
                "is_active": False,
                "updated_at": "2026-04-08T10:47:55.000000Z",
            },
        ]
    }

    selected = _select_active_brew_session(payload)

    assert selected is not None
    assert selected["id"] == 2


def test_normalize_brew_session_status() -> None:
    assert normalize_brew_session_status(30) == 30
    assert normalize_brew_session_status("20") == 20
    assert normalize_brew_session_status("planning") == 5
    assert normalize_brew_session_status("Fermenting") == 20
    assert brew_session_status_name(5) == "planning"
    assert brew_session_status_name(30) == "conditioning"


def test_brew_session_identity_helpers_include_batch_id_and_number() -> None:
    session = parse_batch_payload(
        {
            "id": 1378631,
            "session_name": "Orange IPA #271",
            "batch_number": 271,
        }
    )

    assert session is not None
    assert brew_session_unique_fragment(session) == "id_1378631_no_271"
    assert brew_session_device_identifier(session) == "batch_id_1378631_no_271"
    assert brew_session_display_name(session) == "271 1378631 Orange IPA #271"


def test_async_get_brew_sessions_follows_pagination_and_sets_deleted_flag() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}
            self.calls: list[dict[str, int]] = []

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del method, path, json_payload, retry_on_auth_error
            assert query_params is not None
            self.calls.append(query_params)

            page = query_params["page"]
            if page == 1:
                return {
                    "data": [{"id": 1}, {"id": 2}],
                    "next_page_url": "https://community.grainfather.com/api/2/brew-sessions?page=2",
                }

            return {
                "data": [{"id": 3}],
                "next_page_url": None,
            }

    client = FakeGrainfatherApiClient()

    sessions = asyncio.run(client.async_get_brew_sessions())

    assert sessions == [{"id": 1}, {"id": 2}, {"id": 3}]
    assert client.calls == [
        {"deleted": 0, "page": 1},
        {"deleted": 0, "page": 2},
    ]


def test_parse_esp_controller_identifiers_preserve_case() -> None:
    devices = parse_fermentation_devices_payload(
        [
            {"id": 1, "esp_chip_id": "prd-WFC-B12-AbC"},
            {"id": 2, "particleDeviceId": 12345},
        ]
    )
    assert devices[0].esp_chip_id == "prd-WFC-B12-AbC"
    assert devices[0].particle_device_id is None
    assert devices[1].esp_chip_id is None
    assert devices[1].particle_device_id == "12345"

    accessories = parse_accessory_devices_payload(
        {
            "data": [
                {"id": 9, "chipId": "prd-WFC-B12-AbC", "deviceTypeId": 3},
                "ignored",
            ]
        }
    )
    assert len(accessories) == 1
    assert accessories[0].accessory_id == 9
    assert accessories[0].chip_id == "prd-WFC-B12-AbC"
    assert accessories[0].device_type_id == 3
    assert parse_accessory_devices_payload(None) == ()


def test_parse_fermentation_device_history_payload() -> None:
    list_payload = [{"temperature": 20.1}, {"temperature": 20.2}]
    dict_payload = {"data": [{"temperature": 21.0}]}

    assert parse_fermentation_device_history_payload(list_payload) == list_payload
    assert parse_fermentation_device_history_payload(dict_payload) == [
        {"temperature": 21.0}
    ]
    assert parse_fermentation_device_history_payload({"data": "invalid"}) == []
    assert parse_fermentation_device_history_payload("invalid") == []


def test_parse_fermentation_device_history_points() -> None:
    payload = [
        {
            "timestamp": "2026-04-09T10:00:00Z",
            "temperature": "20.1",
            "last_sg": "1.011",
            "brew_session_id": 1378631,
        },
        {
            "timestamp": "2026-04-09T11:00:00Z",
            "temperature": None,
            "last_sg": "1.010",
            "brew_session_id": 1378631,
        },
    ]

    points = parse_fermentation_device_history_points(payload, 69884)

    assert len(points) == 2
    assert points[0].device_id == 69884
    assert points[0].brew_session_id == 1378631
    assert points[0].temperature == 20.1
    assert points[0].specific_gravity == 1.011


def test_parse_fermentation_device_history_points_reads_target_temperature() -> None:
    payload = [
        {
            "timestamp": "2026-04-09T10:00:00Z",
            "temperature": "18.0",
            "target_temperature": "19.0",
            "brew_session_id": 1378631,
        },
        {
            # Controller reading with only a target temperature must be kept.
            "timestamp": "2026-04-09T11:00:00Z",
            "target_temperature": "19.5",
            "brew_session_id": 1378631,
        },
    ]

    points = parse_fermentation_device_history_points(payload, 42)

    assert len(points) == 2
    assert points[0].temperature == 18.0
    assert points[0].target_temperature == 19.0
    assert points[1].temperature is None
    assert points[1].specific_gravity is None
    assert points[1].target_temperature == 19.5


def test_async_get_fermentation_device_history_uses_expected_query_params() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}
            self.calls: list[dict[str, Any]] = []

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del json_payload, retry_on_auth_error
            self.calls.append(
                {
                    "method": method,
                    "path": path,
                    "query_params": query_params,
                }
            )
            return [{"temperature": 19.8, "gravity": 1.012}]

    client = FakeGrainfatherApiClient()

    history = asyncio.run(
        client.async_get_fermentation_device_history(
            69884,
            from_date="2001-01-07",
            data_format="raw",
            metric=True,
        )
    )

    assert history == [{"temperature": 19.8, "gravity": 1.012}]
    assert client.calls == [
        {
            "method": "GET",
            "path": "/equipment/fermentation-devices/69884/history",
            "query_params": {
                "from": "2001-01-07",
                "format": "raw",
                "metric": "true",
            },
        }
    ]


def test_async_get_snapshot_indexes_history_by_device_and_brew_session() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}

        async def async_get_brew_sessions(self) -> list[dict[str, Any]]:
            return [
                {
                    "id": 1378631,
                    "session_name": "Orange IPA #271",
                    "batch_number": 271,
                    "status": 10,
                    "fermentation_devices": [69884],
                    "recipe": {"id": 12, "name": "Orange IPA"},
                }
            ]

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del method, json_payload, query_params, retry_on_auth_error
            if path == "/accessory-devices":
                raise GrainfatherApiError("accessory endpoint disabled")
            if path == "/equipment/fermentation-devices":
                return [
                    {
                        "id": 69884,
                        "name": "RAPT Pill",
                        "brew_session_id": 1378631,
                        "last_temperature": "19.8",
                        "last_sg": "1.012",
                    }
                ]
            return []

        async def async_get_fermentation_device_history(
            self,
            device_id: int,
            *,
            from_date: str = "2001-01-07",
            data_format: str = "raw",
            metric: bool = True,
        ) -> list[dict[str, Any]]:
            del from_date, data_format, metric
            assert device_id == 69884
            return [
                {
                    "timestamp": "2026-04-09T10:00:00Z",
                    "temperature": "20.1",
                    "last_sg": "1.011",
                    "brew_session_id": 1378631,
                }
            ]

    client = FakeGrainfatherApiClient()

    snapshot = asyncio.run(client.async_get_snapshot())

    assert snapshot.accessory_devices == ()
    assert 69884 in snapshot.fermentation_history_by_device_id
    assert len(snapshot.fermentation_history_by_device_id[69884]) == 1
    assert 1378631 in snapshot.brew_session_history_by_batch_id
    assert len(snapshot.brew_session_history_by_batch_id[1378631]) == 1


def test_async_get_snapshot_preserves_style_from_summary_when_detail_omits_it() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}

        async def async_get_brew_sessions(self) -> list[dict[str, Any]]:
            return [
                {
                    "id": 1378631,
                    "session_name": "Orange IPA #271",
                    "batch_number": 271,
                    "status": 20,
                    "recipe": {
                        "id": 12,
                        "name": "Orange IPA",
                        "recipe_style": {
                            "sub_category_name": "American IPA",
                        },
                    },
                }
            ]

        async def async_get_brew_session_detail(
            self,
            recipe_id: int,
            brew_session_id: int,
        ) -> dict[str, Any]:
            del recipe_id, brew_session_id
            return {
                "id": 1378631,
                "status": 20,
                "session_name": "Orange IPA #271",
                "recipe": {
                    "id": 12,
                    "name": "Orange IPA",
                },
            }

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del method, json_payload, query_params, retry_on_auth_error
            if path == "/equipment/fermentation-devices":
                return []
            return []

    client = FakeGrainfatherApiClient()

    snapshot = asyncio.run(client.async_get_snapshot())

    assert len(snapshot.brew_sessions) == 1
    assert snapshot.brew_sessions[0].style_name == "American IPA"


def test_async_set_fermentation_step_duration_updates_temperature_and_ramp_fields() -> (
    None
):
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}

        async def async_get_brew_session_detail(
            self, recipe_id: int, brew_session_id: int
        ) -> dict[str, Any]:
            del recipe_id, brew_session_id
            return {
                "id": 1378631,
                "status": 20,
                "fermentation_steps": [
                    {
                        "id": 1,
                        "name": "Primary",
                        "temperature": 20,
                        "time": 1440,
                        "is_ramp_step": False,
                        "finish_temperature": None,
                    }
                ],
            }

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del method, path, query_params, retry_on_auth_error
            assert json_payload is not None
            step = json_payload["fermentation_steps"][0]
            assert step["time"] == 2880
            assert step["temperature"] == 18.5
            assert step["is_ramp_step"] is True
            assert step["finish_temperature"] == 16.0
            return json_payload

    client = FakeGrainfatherApiClient()

    updated = asyncio.run(
        client.async_set_fermentation_step_duration(
            12,
            1378631,
            0,
            2880,
            temperature=18.5,
            is_ramp_step=True,
            finish_temperature=16.0,
            set_finish_temperature=True,
        )
    )

    assert updated is not None
    assert updated.fermentation_steps[0].duration == 2880
    assert updated.fermentation_steps[0].temperature == 18.5
    assert updated.fermentation_steps[0].is_ramp_step is True
    assert updated.fermentation_steps[0].finish_temperature == 16.0


def test_async_set_fermentation_step_duration_can_clear_finish_temperature() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}

        async def async_get_brew_session_detail(
            self, recipe_id: int, brew_session_id: int
        ) -> dict[str, Any]:
            del recipe_id, brew_session_id
            return {
                "id": 1378631,
                "status": 20,
                "fermentation_steps": [
                    {
                        "id": 1,
                        "name": "Primary",
                        "temperature": 20,
                        "time": 1440,
                        "is_ramp_step": True,
                        "finish_temperature": 18.0,
                    }
                ],
            }

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_payload=None,
            query_params=None,
            retry_on_auth_error: bool = True,
        ):
            del method, path, query_params, retry_on_auth_error
            assert json_payload is not None
            step = json_payload["fermentation_steps"][0]
            assert step["finish_temperature"] is None
            return json_payload

    client = FakeGrainfatherApiClient()

    updated = asyncio.run(
        client.async_set_fermentation_step_duration(
            12,
            1378631,
            0,
            finish_temperature=None,
            set_finish_temperature=True,
        )
    )

    assert updated is not None
    assert updated.fermentation_steps[0].finish_temperature is None


def test_async_set_fermentation_steps_rejects_conditioning_status() -> None:
    class FakeGrainfatherApiClient(GrainfatherApiClient):
        def __init__(self) -> None:
            self._session = None
            self._email = ""
            self._password = ""
            self._base_url = "https://community.grainfather.com/api"
            self._access_token = "token"
            self._account = None
            self._system_equipment_profiles = {}

        async def async_get_brew_session_detail(
            self, recipe_id: int, brew_session_id: int
        ) -> dict[str, Any]:
            del recipe_id, brew_session_id
            return {
                "id": 1378631,
                "status": 30,
                "fermentation_steps": [
                    {
                        "id": 1,
                        "name": "Primary",
                        "temperature": 20,
                        "time": 1440,
                    }
                ],
            }

    client = FakeGrainfatherApiClient()

    try:
        asyncio.run(
            client.async_set_fermentation_steps(
                12,
                1378631,
                [
                    {
                        "name": "Primary",
                        "temperature": 18,
                        "time": 2880,
                    }
                ],
            )
        )
        raise AssertionError("Expected GrainfatherApiError")
    except GrainfatherApiError as err:
        assert "below conditioning" in str(err)


def test_parse_brewing_equipment_payload_keeps_all_fields() -> None:
    g40 = {
        "id": 110537,
        "name": "Grainfather-G40",
        "brand": "Grainfather",
        "controller_type_id": 15,
        "equipment_profile_type_id": 10,
        "system_equipment_profile_id": 60,
        "particle_device_id": None,
        "batch_size": 40,
        "boil_volume": 46,
        "deleted_at": None,
        "esp_chip_id": "230036000f47313130333031",
    }
    profiles = parse_brewing_equipment_payload(
        {
            "rows": 3,
            "data": [
                g40,
                {"id": 131122, "name": "No Sparge", "esp_chip_id": None},
                {"id": 1, "name": "Gone", "deleted_at": "2026-01-01T00:00:00Z"},
            ],
        }
    )

    assert [profile.equipment_id for profile in profiles] == [110537, 131122]
    assert profiles[0].esp_chip_id == "230036000f47313130333031"
    assert profiles[0].controller_type_id == 15
    assert profiles[0].batch_size == 40.0
    assert profiles[0].raw_payload == g40
    assert profiles[1].esp_chip_id is None
    assert parse_brewing_equipment_payload(None) == ()


def test_parse_system_equipment_profiles_indexes_catalog_by_id() -> None:
    profiles = parse_system_equipment_profiles_payload(
        [
            {
                "id": 60,
                "name": "Grainfather G40",
                "brand": "Grainfather",
                "controller_type_id": 15,
                "deleted_at": None,
            },
            {"id": 57, "name": "Grainfather G70", "controller_type_id": 15},
            {"id": 99, "name": "Removed", "deleted_at": "2026-01-01T00:00:00Z"},
            {"name": "No ID"},
        ]
    )

    assert set(profiles) == {60, 57}
    assert profiles[60].name == "Grainfather G40"
    assert profiles[60].controller_type_id == 15
    assert parse_system_equipment_profiles_payload({"oops": 1}) == {}
