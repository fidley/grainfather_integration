from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

from aiohttp import ClientResponseError, ClientSession


class GrainfatherApiError(Exception):
    """Base API exception."""


class GrainfatherAuthenticationError(GrainfatherApiError):
    """Raised when authentication fails."""


@dataclass(slots=True)
class GrainfatherAccount:
    user_id: str | None
    email: str | None
    first_name: str | None
    last_name: str | None


@dataclass(slots=True)
class GrainfatherRecipe:
    recipe_id: int | None
    name: str | None
    abv: float | None
    ibu: float | None
    srm: float | None
    calories: float | None
    batch_size: float | None
    boil_time: int | None
    og: float | None
    fg: float | None
    fermentables: tuple[dict[str, Any], ...]
    hops: tuple[dict[str, Any], ...]
    yeasts: tuple[dict[str, Any], ...]
    mash_steps: tuple[dict[str, Any], ...]
    raw_payload: dict[str, Any]


@dataclass(slots=True)
class GrainfatherBrewSession:
    batch_id: int | str | None
    recipe_id: int | None
    session_name: str | None
    recipe_name: str | None
    condition_date: str | None
    fermentation_start_date: str | None
    created_at: str | None
    recipe_image_url: str | None
    notes: str | None
    style_name: str | None
    batch_variant_name: str | None
    status: int | None
    batch_number: int | None
    original_gravity: float | None
    final_gravity: float | None
    fermentation_device_ids: tuple[int, ...]
    fermentation_device_count: int
    equipment_name: str | None
    fermentation_steps: tuple[GrainfatherFermentationStep, ...]
    equipment_profile: GrainfatherEquipmentProfile | None
    raw_payload: dict[str, Any]
    recipe: GrainfatherRecipe | None = None


@dataclass(slots=True)
class GrainfatherFermentationStep:
    step_id: int | None
    name: str | None
    temperature: float | None
    duration: int | None
    order: int | None
    time_unit_id: int | None
    is_ramp_step: bool
    finish_temperature: float | None


@dataclass(slots=True)
class GrainfatherEquipmentProfile:
    profile_id: int | None
    name: str | None
    brand: str | None
    batch_size: float | None
    mash_volume: float | None
    boil_volume: float | None
    unit_type_id: int | None
    raw_payload: dict[str, Any]


@dataclass(slots=True)
class GrainfatherFermentationDevice:
    device_id: int | None
    name: str | None
    fermentation_device_type_id: int | None
    linked_brew_session_id: int | None
    linked_brew_session_name: str | None
    last_heard: str | None
    last_specific_gravity: float | None
    last_temperature: float | None
    is_controller_linked: bool | None
    raw_payload: dict[str, Any]
    esp_chip_id: str | None = None
    particle_device_id: str | None = None


@dataclass(slots=True)
class GrainfatherAccessoryDevice:
    """Controller/accessory metadata discovered through the Grainfather REST API."""

    accessory_id: int | None
    chip_id: str | None
    name: str | None
    device_type_id: int | None
    is_particle_chip: bool | None
    raw_payload: dict[str, Any]


@dataclass(slots=True)
class GrainfatherSystemEquipmentProfile:
    """Catalog entry from /system-equipment-profiles (e.g. 60 = Grainfather G40)."""

    system_profile_id: int | None
    name: str | None
    brand: str | None
    controller_type_id: int | None
    raw_payload: dict[str, Any]


@dataclass(slots=True)
class GrainfatherBrewingEquipment:
    """Brewing equipment profile from /2/equipment (e.g. a G40 brewing system)."""

    equipment_id: int | None
    name: str | None
    brand: str | None
    controller_type_id: int | None
    equipment_profile_type_id: int | None
    system_equipment_profile_id: int | None
    esp_chip_id: str | None
    particle_device_id: str | None
    batch_size: float | None
    raw_payload: dict[str, Any]


@dataclass(slots=True)
class GrainfatherHistoryPoint:
    device_id: int
    brew_session_id: int | None
    timestamp: str | None
    temperature: float | None
    specific_gravity: float | None
    raw_payload: dict[str, Any]
    target_temperature: float | None = None


@dataclass(slots=True)
class GrainfatherSnapshot:
    account: GrainfatherAccount
    brew_sessions: tuple[GrainfatherBrewSession, ...]
    fermentation_devices: tuple[GrainfatherFermentationDevice, ...]
    accessory_devices: tuple[GrainfatherAccessoryDevice, ...] = field(
        default_factory=tuple
    )
    brewing_equipment: tuple[GrainfatherBrewingEquipment, ...] = field(
        default_factory=tuple
    )
    system_equipment_profiles: dict[int, GrainfatherSystemEquipmentProfile] = field(
        default_factory=dict
    )
    fermentation_history_by_device_id: dict[
        int, tuple[GrainfatherHistoryPoint, ...]
    ] = field(default_factory=dict)
    brew_session_history_by_batch_id: dict[int, tuple[GrainfatherHistoryPoint, ...]] = (
        field(default_factory=dict)
    )


class GrainfatherApiClient:
    """Small async client for the Grainfather cloud API."""

    def __init__(self, session: ClientSession, email: str, password: str) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._base_url = "https://community.grainfather.com/api"
        self._access_token: str | None = None
        self._account: GrainfatherAccount | None = None
        self._system_equipment_profiles: dict[
            int, GrainfatherSystemEquipmentProfile
        ] = {}

    async def authenticate(self) -> None:
        payload = {"email": self._email, "password": self._password}

        try:
            async with self._session.post(
                f"{self._base_url}/auth/login",
                json=payload,
            ) as response:
                if response.status in (401, 403):
                    raise GrainfatherAuthenticationError(
                        "Invalid Grainfather credentials"
                    )
                response.raise_for_status()
                data = await response.json()
        except ClientResponseError as err:
            raise GrainfatherApiError(f"Authentication failed: {err}") from err

        token = data.get("api_token") or data.get("accessToken") or data.get("token")
        if not token:
            raise GrainfatherAuthenticationError(
                "Authentication response did not include a token"
            )

        self._access_token = token
        self._account = parse_account_payload(data)

    async def async_validate_credentials(self) -> bool:
        await self.authenticate()
        return True

    async def async_get_snapshot(self) -> GrainfatherSnapshot:
        sessions_list = await self.async_get_brew_sessions()

        brew_sessions: list[GrainfatherBrewSession] = []
        recipe_cache: dict[int, GrainfatherRecipe | None] = {}
        for session_item in sessions_list:
            summary_batch = parse_batch_payload(session_item)
            recipe_id = _to_int(_first_value(session_item, "recipe_id")) or _to_int(
                _first_value(session_item.get("recipe") or {}, "id")
            )
            batch_id = _to_int(_first_value(session_item, "id", "batchId"))
            status = _to_int(_first_value(session_item, "status", "state"))

            # Fetch full detail for fermenting sessions to include fermentation steps
            if status == 20 and recipe_id is not None and batch_id is not None:
                try:
                    detail_payload = await self.async_get_brew_session_detail(
                        recipe_id, batch_id
                    )
                    batch = parse_batch_payload(detail_payload)
                    if (
                        batch is not None
                        and summary_batch is not None
                        and not batch.style_name
                        and summary_batch.style_name
                    ):
                        batch.style_name = summary_batch.style_name
                except GrainfatherApiError:
                    batch = summary_batch
            else:
                batch = summary_batch

            if batch is not None:
                await self._hydrate_recipe(batch, recipe_cache)
                brew_sessions.append(batch)

        fermentation_devices = parse_fermentation_devices_payload(
            await self._request_json("GET", "/equipment/fermentation-devices")
        )

        # Accessory discovery is optional: the REST/history snapshot must keep
        # working if Grainfather changes or disables this endpoint.
        try:
            accessory_devices = await self.async_get_accessory_devices()
        except GrainfatherApiError:
            accessory_devices = ()

        # Equipment discovery is optional as well; never break the snapshot.
        try:
            brewing_equipment = parse_brewing_equipment_payload(
                await self._request_json("GET", "/2/equipment")
            )
        except GrainfatherApiError:
            brewing_equipment = ()

        # The system catalog is static, so it is fetched once and cached.
        if not self._system_equipment_profiles:
            try:
                self._system_equipment_profiles = (
                    parse_system_equipment_profiles_payload(
                        await self._request_json("GET", "/system-equipment-profiles")
                    )
                )
            except GrainfatherApiError:
                pass

        history_from_date = (datetime.now(UTC) - timedelta(days=90)).strftime(
            "%Y-%m-%d"
        )
        history_by_device_id: dict[int, list[GrainfatherHistoryPoint]] = {}
        history_by_batch_id: dict[int, list[GrainfatherHistoryPoint]] = {}

        for device in fermentation_devices:
            if device.device_id is None:
                continue

            try:
                history_payload = await self.async_get_fermentation_device_history(
                    device.device_id,
                    from_date=history_from_date,
                    data_format="raw",
                    metric=True,
                )
            except GrainfatherApiError:
                continue

            points = list(
                parse_fermentation_device_history_points(
                    history_payload, device.device_id
                )
            )
            if not points:
                continue

            points.sort(
                key=lambda point: (
                    _parse_datetime(point.timestamp) or datetime.min.replace(tzinfo=UTC)
                )
            )
            history_by_device_id[device.device_id] = points

            for point in points:
                if point.brew_session_id is not None:
                    history_by_batch_id.setdefault(point.brew_session_id, []).append(
                        point
                    )

        frozen_history_by_device_id = {
            device_id: tuple(points)
            for device_id, points in history_by_device_id.items()
        }
        frozen_history_by_batch_id = {
            batch_id: tuple(points) for batch_id, points in history_by_batch_id.items()
        }

        return GrainfatherSnapshot(
            account=self._account or GrainfatherAccount(None, self._email, None, None),
            brew_sessions=tuple(brew_sessions),
            fermentation_devices=fermentation_devices,
            accessory_devices=accessory_devices,
            brewing_equipment=brewing_equipment,
            system_equipment_profiles=dict(self._system_equipment_profiles),
            fermentation_history_by_device_id=frozen_history_by_device_id,
            brew_session_history_by_batch_id=frozen_history_by_batch_id,
        )

    async def async_get_brew_sessions(self) -> list[dict[str, Any]]:
        sessions: list[dict[str, Any]] = []
        current_page = 1
        seen_pages: set[int] = set()

        while current_page not in seen_pages:
            seen_pages.add(current_page)
            payload = await self._request_json(
                "GET",
                "/2/brew-sessions",
                query_params={"deleted": 0, "page": current_page},
            )
            sessions.extend(payload.get("data") or [])

            next_page = _extract_next_page(payload)
            if next_page is None:
                break
            current_page = next_page

        return sessions

    async def async_get_brew_session_detail(
        self,
        recipe_id: int,
        brew_session_id: int,
    ) -> dict[str, Any]:
        return await self._request_json(
            "GET",
            f"/recipes/{recipe_id}/brew-sessions/{brew_session_id}",
        )

    async def async_get_recipe(self, recipe_id: int) -> dict[str, Any]:
        return await self._request_json("GET", f"/recipes/{recipe_id}")

    async def _hydrate_recipe(
        self,
        batch: GrainfatherBrewSession,
        recipe_cache: dict[int, GrainfatherRecipe | None],
    ) -> None:
        """Fill missing recipe metrics and ingredients from cached recipe requests."""
        recipe_id = batch.recipe_id
        if recipe_id is None or not _recipe_needs_fetch(batch.recipe):
            return

        if recipe_id in recipe_cache:
            fetched = recipe_cache[recipe_id]
        else:
            try:
                fetched = parse_recipe_payload(await self.async_get_recipe(recipe_id))
            except GrainfatherApiError:
                fetched = None
            recipe_cache[recipe_id] = fetched

        if fetched is not None:
            batch.recipe = _merge_recipe(batch.recipe, fetched)

    async def async_set_brew_session_status(
        self,
        recipe_id: int,
        brew_session_id: int,
        status: int,
    ) -> GrainfatherBrewSession | None:
        detail_payload = await self.async_get_brew_session_detail(
            recipe_id, brew_session_id
        )
        updated_payload = build_brew_session_update_payload(
            detail_payload, status=status
        )
        result = await self._request_json(
            "PUT",
            f"/recipes/{recipe_id}/brew-sessions/{brew_session_id}",
            json_payload=updated_payload,
        )
        return parse_batch_payload(result)

    async def async_set_fermentation_steps(
        self,
        recipe_id: int,
        brew_session_id: int,
        fermentation_steps: list[dict[str, Any]],
    ) -> GrainfatherBrewSession | None:
        detail_payload = await self.async_get_brew_session_detail(
            recipe_id, brew_session_id
        )
        _assert_fermentation_steps_editable(detail_payload)
        updated_payload = build_brew_session_update_payload(
            detail_payload,
            fermentation_steps=fermentation_steps,
        )
        result = await self._request_json(
            "PUT",
            f"/recipes/{recipe_id}/brew-sessions/{brew_session_id}",
            json_payload=updated_payload,
        )
        return parse_batch_payload(result)

    async def async_set_fermentation_step_duration(
        self,
        recipe_id: int,
        brew_session_id: int,
        step_index: int,
        duration_minutes: int | None = None,
        *,
        temperature: float | None = None,
        is_ramp_step: bool | None = None,
        finish_temperature: float | None = None,
        set_finish_temperature: bool = False,
    ) -> GrainfatherBrewSession | None:
        detail_payload = await self.async_get_brew_session_detail(
            recipe_id, brew_session_id
        )
        _assert_fermentation_steps_editable(detail_payload)
        steps = list(detail_payload.get("fermentation_steps") or [])
        if step_index >= len(steps):
            raise GrainfatherApiError(
                f"Step index {step_index} out of range (session has {len(steps)} steps)"
            )

        if (
            duration_minutes is None
            and temperature is None
            and is_ramp_step is None
            and not set_finish_temperature
        ):
            raise GrainfatherApiError(
                "No fermentation step fields were provided to update"
            )

        updated_steps = [dict(step) for step in steps]
        if duration_minutes is not None:
            updated_steps[step_index]["time"] = duration_minutes
        if temperature is not None:
            updated_steps[step_index]["temperature"] = temperature
        if is_ramp_step is not None:
            updated_steps[step_index]["is_ramp_step"] = is_ramp_step
        if set_finish_temperature:
            updated_steps[step_index]["finish_temperature"] = finish_temperature

        updated_payload = build_brew_session_update_payload(
            detail_payload, fermentation_steps=updated_steps
        )
        result = await self._request_json(
            "PUT",
            f"/recipes/{recipe_id}/brew-sessions/{brew_session_id}",
            json_payload=updated_payload,
        )
        return parse_batch_payload(result)

    async def async_get_fermentation_device_history(
        self,
        device_id: int,
        *,
        from_date: str = "2001-01-07",
        data_format: str = "raw",
        metric: bool = True,
    ) -> list[dict[str, Any]]:
        payload = await self._request_json(
            "GET",
            f"/equipment/fermentation-devices/{device_id}/history",
            query_params={
                "from": from_date,
                "format": data_format,
                "metric": str(metric).lower(),
            },
        )
        return parse_fermentation_device_history_payload(payload)

    async def async_get_accessory_devices(
        self,
    ) -> tuple[GrainfatherAccessoryDevice, ...]:
        """Return controller/accessory metadata used to discover ESP chip IDs."""
        if self._access_token is None:
            await self.authenticate()

        try:
            payload = await self._request_json(
                "GET",
                "/accessory-devices",
                query_params={"api_token": self._access_token},
                retry_on_auth_error=False,
            )
        except GrainfatherAuthenticationError:
            await self.authenticate()
            payload = await self._request_json(
                "GET",
                "/accessory-devices",
                query_params={"api_token": self._access_token},
                retry_on_auth_error=False,
            )

        return parse_accessory_devices_payload(payload)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_payload: dict[str, Any] | None = None,
        query_params: dict[str, Any] | None = None,
        retry_on_auth_error: bool = True,
    ) -> Any:
        if self._access_token is None:
            await self.authenticate()

        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Cache-Control": "no-cache, no-store, max-age=0",
            "Pragma": "no-cache",
        }
        params: dict[str, Any] | None = None
        if method.upper() == "GET":
            # Add a cache-buster to avoid stale intermediary responses.
            params = {
                "_ts": int(datetime.now(UTC).timestamp()),
                **(query_params or {}),
            }

        try:
            async with self._session.request(
                method,
                f"{self._base_url}{path}",
                headers=headers,
                json=json_payload,
                params=params,
            ) as response:
                if response.status in (401, 403) and retry_on_auth_error:
                    self._access_token = None
                    await self.authenticate()
                    return await self._request_json(
                        method,
                        path,
                        json_payload=json_payload,
                        query_params=query_params,
                        retry_on_auth_error=False,
                    )

                if response.status in (401, 403):
                    raise GrainfatherAuthenticationError("Grainfather session expired")

                response.raise_for_status()
                return await response.json()
        except ClientResponseError as err:
            if err.status in (401, 403):
                self._access_token = None
                raise GrainfatherAuthenticationError(
                    "Grainfather session expired"
                ) from err
            raise GrainfatherApiError(f"Grainfather request failed: {err}") from err


def parse_account_payload(payload: dict[str, Any]) -> GrainfatherAccount:
    return GrainfatherAccount(
        user_id=_first_value(payload, "id", "userId"),
        email=_first_value(payload, "email"),
        first_name=_first_value(payload, "firstName", "first_name"),
        last_name=_first_value(payload, "lastName", "last_name"),
    )


def parse_batch_payload(
    payload: dict[str, Any] | None,
) -> GrainfatherBrewSession | None:
    if not payload:
        return None

    recipe_payload = payload.get("recipe") or {}
    recipe_image_payload = recipe_payload.get("image") or {}
    recipe_style_payload = (
        recipe_payload.get("recipe_style")
        or recipe_payload.get("recipeStyle")
        or payload.get("recipe_style")
        or payload.get("recipeStyle")
        or {}
    )
    equipment_payload = payload.get("equipment_profile") or {}
    batch_variant_payload = (
        payload.get("batch_variant") or payload.get("batchVariant") or {}
    )
    fermentation_device_ids = tuple(
        _parse_int_list(payload.get("fermentation_devices") or [])
    )
    fermentation_steps = parse_fermentation_steps_payload(
        payload.get("fermentation_steps") or []
    )
    equipment_profile = (
        parse_equipment_profile_payload(equipment_payload)
        if equipment_payload
        else None
    )
    recipe = parse_recipe_payload(recipe_payload) if recipe_payload else None

    return GrainfatherBrewSession(
        batch_id=_first_value(payload, "id", "batchId"),
        recipe_id=_to_int(_first_value(payload, "recipe_id"))
        or _to_int(_first_value(recipe_payload, "id")),
        session_name=_first_value(payload, "session_name", "sessionName"),
        recipe_name=_first_value(recipe_payload, "name")
        or _first_value(payload, "name"),
        condition_date=_first_value(payload, "condition_date", "conditionDate"),
        fermentation_start_date=_first_value(
            payload,
            "fermentation_start_date",
            "fermentationStartDate",
        ),
        created_at=_first_value(payload, "created_at", "createdAt"),
        recipe_image_url=(
            _first_value(recipe_image_payload, "url")
            or _first_value(recipe_payload, "image_url", "imageUrl")
            or _first_value(payload, "image_url", "imageUrl")
        ),
        notes=_first_value(payload, "notes", "note", "brew_notes", "brewNotes"),
        style_name=(
            _first_value(recipe_style_payload, "sub_category_name", "subCategoryName")
            or _first_value(
                recipe_payload,
                "recipe_style-sub_category_name",
                "recipe_style_sub_category_name",
            )
            or _first_value(recipe_payload, "style_name")
            or _first_value(recipe_payload, "styleName")
            or _first_value(recipe_style_payload, "name")
            or _first_value(recipe_payload.get("style") or {}, "name")
        ),
        batch_variant_name=(
            _first_value(
                payload,
                "batch_variant_name",
                "batchVariantName",
            )
            or _first_value(payload.get("batchVariant") or {}, "name", "title")
            or _first_value(batch_variant_payload, "name", "title")
        ),
        status=_to_int(_first_value(payload, "status", "state")),
        batch_number=_to_int(_first_value(payload, "batch_number", "batchNumber")),
        original_gravity=_to_float(
            _first_value(payload, "original_gravity", "originalGravity")
        ),
        final_gravity=_to_float(_first_value(payload, "final_gravity", "finalGravity")),
        fermentation_device_ids=fermentation_device_ids,
        fermentation_device_count=len(fermentation_device_ids),
        equipment_name=_first_value(equipment_payload, "name"),
        fermentation_steps=fermentation_steps,
        equipment_profile=equipment_profile,
        raw_payload=deepcopy(payload),
        recipe=recipe,
    )


def parse_recipe_payload(payload: dict[str, Any] | None) -> GrainfatherRecipe | None:
    if not payload:
        return None

    unit_type_id = _to_int(payload.get("unit_type_id"))
    fermentable_unit = (
        {10: "kg", 20: "lb"}.get(unit_type_id) if unit_type_id is not None else None
    )
    hop_unit = (
        {10: "g", 20: "oz"}.get(unit_type_id) if unit_type_id is not None else None
    )
    return GrainfatherRecipe(
        recipe_id=_to_int(_first_value(payload, "id", "recipe_id", "recipeId")),
        name=_first_value(payload, "name"),
        abv=_to_float(_first_value(payload, "abv")),
        ibu=_to_float(_first_value(payload, "ibu")),
        srm=_to_float(_first_value(payload, "srm", "color")),
        calories=_to_float(_first_value(payload, "calories")),
        batch_size=_to_float(_first_value(payload, "batch_size", "batchSize")),
        boil_time=_to_int(_first_value(payload, "boil_time", "boilTime")),
        og=_to_float(
            _first_value(payload, "og", "original_gravity", "originalGravity")
        ),
        fg=_to_float(_first_value(payload, "fg", "final_gravity", "finalGravity")),
        fermentables=_parse_recipe_fermentables(
            payload.get("fermentables") or [], fermentable_unit
        ),
        hops=_parse_recipe_hops(payload.get("hops") or [], hop_unit),
        yeasts=_parse_recipe_yeasts(payload.get("yeasts") or []),
        mash_steps=_parse_recipe_mash_steps(
            payload.get("mash_steps") or payload.get("mashSteps") or []
        ),
        raw_payload=deepcopy(payload),
    )


def _parse_recipe_fermentables(
    payload: Any, unit: str | None
) -> tuple[dict[str, Any], ...]:
    if not isinstance(payload, list):
        return tuple()

    fermentables: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        fermentables.append(
            {
                "name": _first_value(item, "name"),
                "amount": _to_float(_first_value(item, "amount")),
                "unit": unit,
                "ppg": _to_float(_first_value(item, "ppg")),
                "lovibond": _to_float(_first_value(item, "lovibond")),
                "supplier": _first_value(item, "supplier"),
            }
        )
    return tuple(fermentables)


def _parse_recipe_hops(payload: Any, unit: str | None) -> tuple[dict[str, Any], ...]:
    if not isinstance(payload, list):
        return tuple()

    hops: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        hops.append(
            {
                "name": _first_value(item, "name"),
                "amount": _to_float(_first_value(item, "amount")),
                "unit": unit,
                "aa": _to_float(_first_value(item, "aa")),
                "time": _to_int(_first_value(item, "time")),
                "ibu": _to_float(_first_value(item, "ibu")),
                "order": _to_int(_first_value(item, "order")),
            }
        )
    return tuple(hops)


def _parse_recipe_yeasts(payload: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(payload, list):
        return tuple()

    yeasts: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        yeasts.append(
            {
                "name": _first_value(item, "name"),
                "attenuation": _to_float(_first_value(item, "attenuation")),
                "amount": _to_float(_first_value(item, "amount")),
                "unit": _first_value(item, "unit"),
                "product_code": _first_value(item, "product_code", "productCode"),
            }
        )
    return tuple(yeasts)


def _parse_recipe_mash_steps(payload: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(payload, list):
        return tuple()

    mash_steps: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        mash_steps.append(
            {
                "name": _first_value(item, "name"),
                "temperature": _to_float(_first_value(item, "temperature")),
                "time": _to_int(_first_value(item, "time")),
                "order": _to_int(_first_value(item, "order")),
            }
        )
    return tuple(mash_steps)


_REQUIRED_RECIPE_METRIC_FIELDS = (
    "abv",
    "ibu",
    "srm",
    "calories",
    "batch_size",
    "boil_time",
)


def _recipe_needs_fetch(recipe: GrainfatherRecipe | None) -> bool:
    """Return True when the embedded recipe lacks metrics or ingredients."""
    if recipe is None:
        return True
    if any(
        getattr(recipe, field_name) is None
        for field_name in _REQUIRED_RECIPE_METRIC_FIELDS
    ):
        return True
    if not (recipe.fermentables or recipe.hops or recipe.yeasts or recipe.mash_steps):
        return True
    return False


def _merge_recipe(
    existing: GrainfatherRecipe | None,
    fetched: GrainfatherRecipe,
) -> GrainfatherRecipe:
    """Combine an embedded recipe with a fetched one, preferring present values."""
    if existing is None:
        return fetched

    return GrainfatherRecipe(
        recipe_id=existing.recipe_id or fetched.recipe_id,
        name=existing.name or fetched.name,
        abv=existing.abv if existing.abv is not None else fetched.abv,
        ibu=existing.ibu if existing.ibu is not None else fetched.ibu,
        srm=existing.srm if existing.srm is not None else fetched.srm,
        calories=existing.calories
        if existing.calories is not None
        else fetched.calories,
        batch_size=existing.batch_size
        if existing.batch_size is not None
        else fetched.batch_size,
        boil_time=existing.boil_time
        if existing.boil_time is not None
        else fetched.boil_time,
        og=existing.og if existing.og is not None else fetched.og,
        fg=existing.fg if existing.fg is not None else fetched.fg,
        fermentables=existing.fermentables or fetched.fermentables,
        hops=existing.hops or fetched.hops,
        yeasts=existing.yeasts or fetched.yeasts,
        mash_steps=existing.mash_steps or fetched.mash_steps,
        raw_payload=fetched.raw_payload or existing.raw_payload,
    )


def serialize_recipe_ingredients(
    recipe: GrainfatherRecipe | None,
    max_items: int,
) -> dict[str, list[dict[str, Any]]]:
    """Return capped ingredient lists for exposure as entity attributes."""
    if recipe is None:
        return {
            "fermentables": [],
            "hops": [],
            "yeasts": [],
            "mash_steps": [],
        }

    return {
        "fermentables": [dict(item) for item in recipe.fermentables[:max_items]],
        "hops": [dict(item) for item in recipe.hops[:max_items]],
        "yeasts": [dict(item) for item in recipe.yeasts[:max_items]],
        "mash_steps": [dict(item) for item in recipe.mash_steps[:max_items]],
    }


def brew_session_device_identifier(session: GrainfatherBrewSession) -> str:
    return f"batch_{brew_session_unique_fragment(session)}"


def brew_session_unique_fragment(session: GrainfatherBrewSession) -> str:
    parts: list[str] = []

    batch_id = session.batch_id
    if batch_id is not None:
        parts.append(f"id_{batch_id}")

    if session.batch_number is not None:
        parts.append(f"no_{session.batch_number}")

    return "_".join(parts) or "unknown"


_GENERIC_SESSION_NAME = re.compile(r"^\s*batch\s*#?\s*\d+\s*$", re.IGNORECASE)


def brew_session_title(session: GrainfatherBrewSession) -> str | None:
    """Prefer a name the user chose, else the recipe name, over "Batch #N"."""
    recipe_name = (session.recipe.name if session.recipe else None) or (
        session.recipe_name
    )
    for candidate in (session.session_name, recipe_name):
        if candidate and not _GENERIC_SESSION_NAME.match(candidate):
            return candidate
    return session.session_name or recipe_name


def brew_session_display_name(session: GrainfatherBrewSession) -> str:
    batch_number = (
        str(session.batch_number) if session.batch_number is not None else "-"
    )
    batch_id = str(session.batch_id) if session.batch_id is not None else "-"
    name = brew_session_title(session) or "-"
    return f"{batch_number} {batch_id} {name}"


def parse_fermentation_steps_payload(
    payload: list[dict[str, Any]],
) -> tuple[GrainfatherFermentationStep, ...]:
    return tuple(parse_fermentation_step_payload(item) for item in payload if item)


def parse_fermentation_step_payload(
    payload: dict[str, Any],
) -> GrainfatherFermentationStep:
    return GrainfatherFermentationStep(
        step_id=_to_int(_first_value(payload, "id")),
        name=_first_value(payload, "name"),
        temperature=_to_float(_first_value(payload, "temperature")),
        duration=_to_int(_first_value(payload, "time")),
        order=_to_int(_first_value(payload, "order")),
        time_unit_id=_to_int(_first_value(payload, "time_unit_id")),
        is_ramp_step=bool(_first_value(payload, "is_ramp_step") or False),
        finish_temperature=_to_float(_first_value(payload, "finish_temperature")),
    )


def parse_equipment_profiles_payload(
    payload: Any,
) -> tuple[GrainfatherEquipmentProfile, ...]:
    if not isinstance(payload, list):
        return tuple()

    return tuple(parse_equipment_profile_payload(item) for item in payload if item)


def parse_equipment_profile_payload(
    payload: dict[str, Any],
) -> GrainfatherEquipmentProfile:
    return GrainfatherEquipmentProfile(
        profile_id=_to_int(_first_value(payload, "id")),
        name=_first_value(payload, "name"),
        brand=_first_value(payload, "brand")
        or _first_value(payload.get("profile_brand") or {}, "name"),
        batch_size=_to_float(_first_value(payload, "batch_size")),
        mash_volume=_to_float(_first_value(payload, "mash_volume")),
        boil_volume=_to_float(_first_value(payload, "boil_volume")),
        unit_type_id=_to_int(_first_value(payload, "unit_type_id")),
        raw_payload=deepcopy(payload),
    )


def parse_fermentation_devices_payload(
    payload: Any,
) -> tuple[GrainfatherFermentationDevice, ...]:
    if not isinstance(payload, list):
        return tuple()

    return tuple(parse_fermentation_device_payload(item) for item in payload if item)


def parse_fermentation_device_payload(
    payload: dict[str, Any],
) -> GrainfatherFermentationDevice:
    brew_session_payload = payload.get("brew_session") or {}

    return GrainfatherFermentationDevice(
        device_id=_to_int(_first_value(payload, "id")),
        name=_first_value(payload, "name"),
        fermentation_device_type_id=_to_int(
            _first_value(payload, "fermentation_device_type_id")
        ),
        linked_brew_session_id=_to_int(_first_value(payload, "brew_session_id")),
        linked_brew_session_name=_first_value(brew_session_payload, "session_name"),
        last_heard=_first_value(payload, "last_heard"),
        last_specific_gravity=_to_float(_first_value(payload, "last_sg")),
        last_temperature=_to_float(_first_value(payload, "last_temperature")),
        is_controller_linked=_to_bool(_first_value(payload, "is_controller_linked")),
        esp_chip_id=_to_str(_first_value(payload, "esp_chip_id", "espChipId")),
        particle_device_id=_to_str(
            _first_value(payload, "particle_device_id", "particleDeviceId")
        ),
        raw_payload=deepcopy(payload),
    )


def parse_accessory_devices_payload(
    payload: Any,
) -> tuple[GrainfatherAccessoryDevice, ...]:
    """Normalize the accessory-device index used to discover ESP chip IDs."""
    if isinstance(payload, dict):
        payload = payload.get("data") or payload.get("devices") or []

    if not isinstance(payload, list):
        return ()

    return tuple(
        GrainfatherAccessoryDevice(
            accessory_id=_to_int(_first_value(item, "id")),
            chip_id=_to_str(_first_value(item, "chip_id", "chipId")),
            name=_to_str(_first_value(item, "name")),
            device_type_id=_to_int(
                _first_value(item, "device_type_id", "deviceTypeId")
            ),
            is_particle_chip=_to_bool(
                _first_value(item, "is_particle_chip", "isParticleChip")
            ),
            raw_payload=deepcopy(item),
        )
        for item in payload
        if isinstance(item, dict)
    )


def parse_system_equipment_profiles_payload(
    payload: Any,
) -> dict[int, GrainfatherSystemEquipmentProfile]:
    """Index the /system-equipment-profiles catalog by its ID."""
    if isinstance(payload, dict):
        payload = payload.get("data") or []
    if not isinstance(payload, list):
        return {}

    profiles: dict[int, GrainfatherSystemEquipmentProfile] = {}
    for item in payload:
        if not isinstance(item, dict) or item.get("deleted_at") is not None:
            continue
        profile_id = _to_int(_first_value(item, "id"))
        if profile_id is None:
            continue
        profiles[profile_id] = GrainfatherSystemEquipmentProfile(
            system_profile_id=profile_id,
            name=_to_str(_first_value(item, "name")),
            brand=_to_str(_first_value(item, "brand")),
            controller_type_id=_to_int(_first_value(item, "controller_type_id")),
            raw_payload=deepcopy(item),
        )
    return profiles


def parse_brewing_equipment_payload(
    payload: Any,
) -> tuple[GrainfatherBrewingEquipment, ...]:
    """Normalize the /2/equipment response ({"rows": n, "data": [...]})."""
    if isinstance(payload, dict):
        payload = payload.get("data") or []
    if not isinstance(payload, list):
        return ()

    return tuple(
        GrainfatherBrewingEquipment(
            equipment_id=_to_int(_first_value(item, "id")),
            name=_to_str(_first_value(item, "name")),
            brand=_to_str(_first_value(item, "brand")),
            controller_type_id=_to_int(_first_value(item, "controller_type_id")),
            equipment_profile_type_id=_to_int(
                _first_value(item, "equipment_profile_type_id")
            ),
            system_equipment_profile_id=_to_int(
                _first_value(item, "system_equipment_profile_id")
            ),
            esp_chip_id=_to_str(_first_value(item, "esp_chip_id", "espChipId")),
            particle_device_id=_to_str(_first_value(item, "particle_device_id")),
            batch_size=_to_float(_first_value(item, "batch_size")),
            raw_payload=deepcopy(item),
        )
        for item in payload
        if isinstance(item, dict) and item.get("deleted_at") is None
    )


def parse_fermentation_device_history_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]

    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]

    return []


def parse_fermentation_device_history_points(
    payload: list[dict[str, Any]],
    device_id: int,
) -> tuple[GrainfatherHistoryPoint, ...]:
    points: list[GrainfatherHistoryPoint] = []

    for item in payload:
        if not isinstance(item, dict):
            continue

        brew_session_id = _to_int(
            _first_value(
                item, "brew_session_id", "brewSessionId", "batch_id", "batchId"
            )
        )
        timestamp = _first_value(
            item,
            "timestamp",
            "recorded_at",
            "recordedAt",
            "created_at",
            "createdAt",
            "date",
            "datetime",
            "time",
            "last_heard",
        )
        temperature = _to_float(
            _first_value(item, "temperature", "temp", "last_temperature")
        )
        specific_gravity = _to_float(
            _first_value(
                item,
                "specific_gravity",
                "specificGravity",
                "gravity",
                "sg",
                "last_sg",
                "last_specific_gravity",
            )
        )
        target_temperature = _to_float(
            _first_value(
                item,
                "target_temperature",
                "targetTemperature",
                "target_temp",
                "targetTemp",
            )
        )

        if (
            temperature is None
            and specific_gravity is None
            and target_temperature is None
        ):
            continue

        points.append(
            GrainfatherHistoryPoint(
                device_id=device_id,
                brew_session_id=brew_session_id,
                timestamp=timestamp,
                temperature=temperature,
                specific_gravity=specific_gravity,
                raw_payload=deepcopy(item),
                target_temperature=target_temperature,
            )
        )

    return tuple(points)


def build_brew_session_update_payload(
    payload: dict[str, Any],
    *,
    status: int | None = None,
    fermentation_steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    updated_payload = deepcopy(payload)
    brew_session_id = _to_int(updated_payload.get("id"))

    user_payload = updated_payload.get("user")
    if isinstance(user_payload, dict):
        user_payload.pop("api_token", None)

    if status is not None:
        updated_payload["status"] = status

    if fermentation_steps is not None:
        normalized_steps: list[dict[str, Any]] = []
        for index, step in enumerate(fermentation_steps):
            step_payload = dict(step)
            step_payload.setdefault("order", index)
            step_payload.setdefault("time_unit_id", 30)
            step_payload.setdefault("is_ramp_step", False)
            if brew_session_id is not None:
                step_payload.setdefault("brew_session_id", brew_session_id)
            normalized_steps.append(step_payload)
        updated_payload["fermentation_steps"] = normalized_steps

    return updated_payload


def _select_active_brew_session(payload: dict[str, Any]) -> dict[str, Any] | None:
    sessions = payload.get("data") or []
    if not sessions:
        return None

    active_sessions = [session for session in sessions if session.get("is_active")]
    candidates = active_sessions or sessions
    candidates.sort(
        key=lambda session: (
            _parse_datetime(session.get("updated_at"))
            or datetime.min.replace(tzinfo=UTC)
        ),
        reverse=True,
    )
    return candidates[0]


def _assert_fermentation_steps_editable(payload: dict[str, Any]) -> None:
    status = _to_int(_first_value(payload, "status", "state"))
    if status is None or status >= 30:
        raise GrainfatherApiError(
            "Fermentation steps can only be changed when brew session status "
            "is below conditioning"
        )


def _brew_session_reference(session: GrainfatherBrewSession) -> str:
    if session.batch_number is not None and session.batch_id is not None:
        return f"Batch #{session.batch_number}, ID {session.batch_id}"
    if session.batch_number is not None:
        return f"Batch #{session.batch_number}"
    if session.batch_id is not None:
        return f"Batch ID {session.batch_id}"
    return "Batch"


def _extract_next_page(payload: dict[str, Any]) -> int | None:
    next_page = _first_value(payload, "next_page", "nextPage")
    parsed_page = _page_number_from_value(next_page)
    if parsed_page is not None:
        return parsed_page

    next_page_url = _first_value(payload, "next_page_url", "nextPageUrl")
    return _page_number_from_value(next_page_url)


def _page_number_from_value(value: Any) -> int | None:
    parsed_value = _to_int(value)
    if parsed_value is not None:
        return parsed_value

    if not isinstance(value, str) or not value:
        return None

    parsed_url = urlparse(value)
    page_values = parse_qs(parsed_url.query).get("page")
    if not page_values:
        return None

    return _to_int(page_values[0])


def _first_value(payload: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = payload.get(key)
        if value is not None:
            return value
    return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _to_int(value: Any) -> int | None:
    if value is None:
        return None

    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return bool(value)


def _parse_int_list(values: list[Any]) -> list[int]:
    parsed_values: list[int] = []
    for value in values:
        parsed_value = _to_int(value)
        if parsed_value is not None:
            parsed_values.append(parsed_value)
    return parsed_values


def _parse_datetime(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
