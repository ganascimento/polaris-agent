from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.authorized_user import AuthorizedUserModel
from polaris.users.domain.authorized_user import AuthorizedUser


class AuthorizedUserMapper(Mapper[AuthorizedUserModel, AuthorizedUser]):
    model = AuthorizedUserModel
    entity = AuthorizedUser
