from datetime import datetime, timezone

import pytest

from polaris.users.domain.authorized_user import AuthorizedUser


def _now() -> datetime:
    return datetime.now(timezone.utc)


def test_valid_construction():
    u = AuthorizedUser(telegram_user_id=123, created_at=_now())
    assert u.telegram_user_id == 123
    assert u.id is None
    assert u.label is None


def test_with_id_and_label():
    u = AuthorizedUser(telegram_user_id=123, created_at=_now(), id=1, label="phone")
    assert u.id == 1
    assert u.label == "phone"


def test_telegram_user_id_must_be_positive_zero():
    with pytest.raises(ValueError, match="positive"):
        AuthorizedUser(telegram_user_id=0, created_at=_now())


def test_telegram_user_id_must_be_positive_negative():
    with pytest.raises(ValueError, match="positive"):
        AuthorizedUser(telegram_user_id=-1, created_at=_now())
