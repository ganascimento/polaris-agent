from pathlib import Path

from polaris.users import AuthorizedUser, AuthorizedUserService


def test_service_delegates_list_all(integration_db_session):
    service = AuthorizedUserService(integration_db_session)
    service.add(123, label="x")
    integration_db_session.flush()
    rows = service.list_all()
    assert len(rows) == 1
    assert rows[0].telegram_user_id == 123


def test_service_delegates_list_ids(integration_db_session):
    service = AuthorizedUserService(integration_db_session)
    service.add(1)
    integration_db_session.flush()
    service.add(2)
    integration_db_session.flush()
    assert service.list_ids() == [1, 2]


def test_service_delegates_find(integration_db_session):
    service = AuthorizedUserService(integration_db_session)
    service.add(1)
    integration_db_session.flush()
    found = service.find_by_telegram_id(1)
    assert isinstance(found, AuthorizedUser)


def test_service_delegates_remove(integration_db_session):
    service = AuthorizedUserService(integration_db_session)
    service.add(7)
    integration_db_session.flush()
    assert service.remove(7) is True
    assert service.remove(7) is False


def test_service_does_not_import_model():
    content = Path("polaris/users/service.py").read_text()
    assert "AuthorizedUserModel" not in content
    assert "polaris.infra.db.models" not in content
