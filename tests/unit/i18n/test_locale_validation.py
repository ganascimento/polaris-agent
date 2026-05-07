"""Unit tests for the LocaleConfig domain entity.

Phase 1 (TDD red phase): these tests assert validation behavior described
in `.specs/features/42_i18n_locale/spec.md`. They are expected to fail
until Group 2 implements the real `__post_init__`.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from polaris.infra.i18n.domain.locale_config import LocaleConfig


def test_locale_config_post_init_rejects_unsupported():
    with pytest.raises(ValueError) as excinfo:
        LocaleConfig(locale="fr-FR", updated_at=datetime.now(UTC))
    message = str(excinfo.value).lower()
    assert "unsupported locale" in message or "fr-FR" in str(excinfo.value)
    # Error must surface the supported set so callers can recover.
    assert "pt-BR" in str(excinfo.value)
    assert "en-US" in str(excinfo.value)


def test_locale_config_post_init_accepts_pt_br():
    cfg = LocaleConfig(locale="pt-BR", updated_at=datetime.now(UTC))
    assert cfg.locale == "pt-BR"


def test_locale_config_post_init_accepts_en_us():
    cfg = LocaleConfig(locale="en-US", updated_at=datetime.now(UTC))
    assert cfg.locale == "en-US"
