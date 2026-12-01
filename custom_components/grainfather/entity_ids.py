"""Keep Grainfather entity IDs in English regardless of the HA language.

Home Assistant derives new entity IDs from the translated entity name. The
Lovelace cards and dashboards rely on stable English suffixes such as
``_batch_number`` and ``_temperature``, so object IDs always use English names
while friendly names stay translated.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

_COMPONENT_DIR = Path(__file__).parent


def _load_entity_names(path: Path) -> dict[str, dict[str, str]]:
    try:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {
        platform: {
            key: value["name"]
            for key, value in entities.items()
            if isinstance(value, dict) and isinstance(value.get("name"), str)
        }
        for platform, entities in data.get("entity", {}).items()
        if isinstance(entities, dict)
    }


ENGLISH_ENTITY_NAMES = _load_entity_names(_COMPONENT_DIR / "strings.json")


class EnglishEntityIdMixin:
    """Suggest the entity object ID from the English entity name."""

    @property
    def suggested_object_id(self) -> str | None:
        platform = getattr(self, "platform", None)
        domain = getattr(platform, "domain", None)
        english = ENGLISH_ENTITY_NAMES.get(domain or "", {}).get(
            self.translation_key  # type: ignore[attr-defined]
        )
        if english is not None:
            return english
        return super().suggested_object_id  # type: ignore[misc]


async def async_migrate_localized_entity_ids(
    hass: HomeAssistant, config_entry_id: str
) -> None:
    """Rename entity IDs that HA generated from a non-English entity name.

    Only IDs ending in the auto-generated localized suffix are renamed, so IDs
    the user changed manually are left untouched.
    """
    language = hass.config.language or "en"
    if language.split("-")[0].lower() == "en":
        return
    localized_names = await hass.async_add_executor_job(
        _load_entity_names, _COMPONENT_DIR / "translations" / f"{language}.json"
    )
    if not localized_names:
        return

    registry = er.async_get(hass)
    for entry in er.async_entries_for_config_entry(registry, config_entry_id):
        english = ENGLISH_ENTITY_NAMES.get(entry.domain, {}).get(
            entry.translation_key or ""
        )
        localized = localized_names.get(entry.domain, {}).get(
            entry.translation_key or ""
        )
        if not english or not localized:
            continue
        english_slug = slugify(english)
        localized_slug = slugify(localized)
        object_id = entry.entity_id.split(".", 1)[1]
        if english_slug == localized_slug or not object_id.endswith(
            f"_{localized_slug}"
        ):
            continue
        new_entity_id = (
            f"{entry.domain}.{object_id[: -len(localized_slug)]}{english_slug}"
        )
        if registry.async_is_registered(new_entity_id):
            continue
        registry.async_update_entity(entry.entity_id, new_entity_id=new_entity_id)
