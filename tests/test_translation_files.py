"""Consistency checks for the Grainfather translation files."""

from __future__ import annotations

import json
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "grainfather"
TRANSLATIONS = COMPONENT / "translations"

COMPLETE_LANGUAGES = ("de", "pl")
# Home Assistant falls back to English for keys missing in these languages.
PARTIAL_LANGUAGES = ("sv",)


def _paths(obj: object, prefix: str = "") -> dict[str, str]:
    if isinstance(obj, dict):
        result: dict[str, str] = {}
        for key, value in obj.items():
            result.update(_paths(value, f"{prefix}.{key}" if prefix else key))
        return result
    assert isinstance(obj, str), prefix
    return {prefix: obj}


def _load(path: Path) -> dict[str, str]:
    return _paths(json.loads(path.read_text(encoding="utf-8")))


def test_strings_and_english_translation_match() -> None:
    assert _load(COMPONENT / "strings.json") == _load(TRANSLATIONS / "en.json")


def test_complete_languages_match_english_keys() -> None:
    expected = _load(TRANSLATIONS / "en.json").keys()
    for language in COMPLETE_LANGUAGES:
        translated = _load(TRANSLATIONS / f"{language}.json")
        assert translated.keys() == expected, language
        assert all(value.strip() for value in translated.values()), language


def test_partial_languages_only_use_english_keys() -> None:
    expected = _load(TRANSLATIONS / "en.json").keys()
    for language in PARTIAL_LANGUAGES:
        translated = _load(TRANSLATIONS / f"{language}.json")
        assert translated.keys() <= expected, language
        assert all(value.strip() for value in translated.values()), language


def test_gf30_card_strings_are_translated_everywhere() -> None:
    expected = {
        key
        for key in _load(TRANSLATIONS / "en.json")
        if key.startswith("selector.gf30_card.")
    }
    assert expected
    for language in (*COMPLETE_LANGUAGES, *PARTIAL_LANGUAGES):
        translated = _load(TRANSLATIONS / f"{language}.json")
        assert expected <= translated.keys(), language
