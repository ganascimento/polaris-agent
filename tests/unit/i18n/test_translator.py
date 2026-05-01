"""Unit tests for the i18n translator (`t()` and `_load_catalog`).

Phase 1 (TDD red phase): these tests assert the eventual behavior described
in `.specs/features/42_i18n_locale/spec.md`. They are expected to fail
against the Phase 1 stub in `polaris/i18n/translator.py` until Group 2
ships the real implementation.
"""

from __future__ import annotations

import importlib.resources
import io
import json
from unittest.mock import patch

import pytest
from loguru import logger

from polaris.i18n import translator as translator_mod
from polaris.i18n.translator import SUPPORTED_LOCALES, _load_catalog, t


@pytest.fixture(autouse=True)
def _clear_catalog_cache():
    translator_mod._CATALOG_CACHE.clear()
    translator_mod.invalidate_current_locale()
    yield
    translator_mod._CATALOG_CACHE.clear()
    translator_mod.invalidate_current_locale()


@pytest.fixture()
def log_sink():
    buf = io.StringIO()
    sink_id = logger.add(buf, level="DEBUG", format="{level}|{message}")
    try:
        yield buf
    finally:
        logger.remove(sink_id)


# ---------------------------------------------------------------------------
# `t()` resolves catalogue values for both locales
# ---------------------------------------------------------------------------


def test_t_resolves_category_pt_br():
    assert t("category.housing", locale="pt-BR") == "Moradia"


def test_t_resolves_category_en_us():
    assert t("category.housing", locale="en-US") == "Housing"


# ---------------------------------------------------------------------------
# Placeholder substitution and graceful failures
# ---------------------------------------------------------------------------


def test_t_substitutes_named_placeholders():
    rendered = t(
        "bot.ingestion_summary",
        locale="pt-BR",
        count=3,
        total_value="1.500,00",
    )
    assert "3" in rendered
    assert "1.500,00" in rendered
    # Unsubstituted placeholders should not leak through.
    assert "{count}" not in rendered
    assert "{total_value}" not in rendered


def test_t_returns_key_when_missing(log_sink):
    result = t("does.not.exist", locale="pt-BR")
    assert result == "does.not.exist"
    output = log_sink.getvalue()
    assert "WARNING" in output
    assert "does.not.exist" in output


def test_t_returns_string_when_param_missing(log_sink):
    # Catalogue template references {count}/{total_value}; we omit both.
    rendered = t("bot.ingestion_summary", locale="pt-BR")
    # Graceful: returns the unformatted template (or the key); never raises.
    assert isinstance(rendered, str)
    assert rendered != ""
    output = log_sink.getvalue()
    assert "WARNING" in output


# ---------------------------------------------------------------------------
# `t()` falls back to LocaleConfigService.current_static() when locale=None
# ---------------------------------------------------------------------------


def test_t_uses_current_locale_when_locale_arg_omitted():
    with patch(
        "polaris.i18n.service.LocaleConfigService.current_static",
        return_value="pt-BR",
    ):
        assert t("category.housing") == "Moradia"


# ---------------------------------------------------------------------------
# Catalog cache: each locale's JSON is loaded from disk exactly once
# ---------------------------------------------------------------------------


def test_catalog_cache_loads_once_per_locale():
    # First call populates the cache; second should not re-read from resources.
    _load_catalog("pt-BR")
    cache_after_first = dict(translator_mod._CATALOG_CACHE)

    with patch.object(importlib.resources, "files") as files_mock:
        _load_catalog("pt-BR")
        # Real implementation must short-circuit on cache hit and skip files().
        assert files_mock.call_count == 0

    # Cache state did not regress.
    assert "pt-BR" in cache_after_first


# ---------------------------------------------------------------------------
# Catalogue invariants (locale parity, taxonomy coverage, orchestrator keys)
# ---------------------------------------------------------------------------


def _read_catalogue(locale: str) -> dict[str, str]:
    resource = importlib.resources.files("polaris.i18n.locales").joinpath(f"{locale}.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def test_pt_br_and_en_us_have_same_keys():
    pt_br = _read_catalogue("pt-BR")
    en_us = _read_catalogue("en-US")
    assert set(pt_br.keys()) == set(en_us.keys())


def test_pt_br_has_11_category_keys():
    pt_br = _read_catalogue("pt-BR")
    category_keys = [k for k in pt_br if k.startswith("category.")]
    assert len(category_keys) == 11


def test_pt_br_has_6_subscription_subcategory_keys():
    pt_br = _read_catalogue("pt-BR")
    subcategory_keys = [k for k in pt_br if k.startswith("subscription_subcategory.")]
    assert len(subcategory_keys) == 6


def test_pt_br_has_orchestrator_messages():
    pt_br = _read_catalogue("pt-BR")
    en_us = _read_catalogue("en-US")
    required = {
        "bot.tool_failed",
        "bot.confirm_tool",
        "bot.confirm_yes_or_no",
        "bot.tool_cancelled",
        "bot.internal_error",
        "bot.group_not_implemented",
        "bot.budget_exceeded",
    }
    missing_pt = required - set(pt_br)
    missing_en = required - set(en_us)
    assert missing_pt == set(), f"pt-BR missing keys: {sorted(missing_pt)}"
    assert missing_en == set(), f"en-US missing keys: {sorted(missing_en)}"


# ---------------------------------------------------------------------------
# Sanity checks on module-level constants
# ---------------------------------------------------------------------------


def test_supported_locales_constant_is_frozen_set_with_two_entries():
    assert SUPPORTED_LOCALES == frozenset({"pt-BR", "en-US"})
