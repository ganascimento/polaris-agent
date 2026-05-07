from unittest.mock import MagicMock

import pytest
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError

from polaris.infra.db.models.authorized_user import AuthorizedUserModel
from polaris.users import AuthorizedUser, AuthorizedUserRepository


def test_list_all_empty(integration_db_session):
    assert AuthorizedUserRepository(integration_db_session).list_all() == []


def test_add_creates_row(integration_db_session):
    repo = AuthorizedUserRepository(integration_db_session)
    repo.add(123, label="phone")
    integration_db_session.flush()

    rows = repo.list_all()
    assert len(rows) == 1
    assert rows[0].telegram_user_id == 123
    assert rows[0].label == "phone"


def test_add_idempotent_updates_label(integration_db_session):
    repo = AuthorizedUserRepository(integration_db_session)
    repo.add(123)
    integration_db_session.flush()
    repo.add(123, label="updated")
    integration_db_session.flush()

    rows = repo.list_all()
    assert len(rows) == 1
    assert rows[0].label == "updated"


def test_remove_existing_returns_true(integration_db_session):
    repo = AuthorizedUserRepository(integration_db_session)
    repo.add(123)
    integration_db_session.flush()
    assert repo.remove(123) is True
    integration_db_session.flush()
    assert repo.list_all() == []


def test_remove_nonexistent_returns_false(integration_db_session):
    repo = AuthorizedUserRepository(integration_db_session)
    assert repo.remove(999) is False


def test_list_ids_returns_telegram_ids_in_order(integration_db_session):
    repo = AuthorizedUserRepository(integration_db_session)
    repo.add(111)
    integration_db_session.flush()
    repo.add(222)
    integration_db_session.flush()
    repo.add(333)
    integration_db_session.flush()
    assert repo.list_ids() == [111, 222, 333]


def test_find_by_telegram_id_existing(integration_db_session):
    repo = AuthorizedUserRepository(integration_db_session)
    repo.add(42, label="dev")
    integration_db_session.flush()
    found = repo.find_by_telegram_id(42)
    assert found is not None
    assert found.label == "dev"


def test_find_by_telegram_id_missing_returns_none(integration_db_session):
    assert AuthorizedUserRepository(integration_db_session).find_by_telegram_id(999) is None


def test_repository_does_not_commit(integration_db_session, monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr(integration_db_session, "commit", spy)
    repo = AuthorizedUserRepository(integration_db_session)
    repo.add(1)
    integration_db_session.flush()
    repo.remove(1)
    assert spy.call_count == 0


def test_repository_returns_entity_not_model(integration_db_session):
    repo = AuthorizedUserRepository(integration_db_session)
    repo.add(7)
    integration_db_session.flush()
    rows = repo.list_all()
    assert isinstance(rows[0], AuthorizedUser)
    assert not isinstance(rows[0], AuthorizedUserModel)


def test_unique_constraint_on_telegram_user_id(integration_db_session):
    integration_db_session.execute(insert(AuthorizedUserModel).values(telegram_user_id=42))
    integration_db_session.flush()
    with pytest.raises(IntegrityError):
        integration_db_session.execute(insert(AuthorizedUserModel).values(telegram_user_id=42))
        integration_db_session.flush()
