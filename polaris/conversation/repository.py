from sqlalchemy.orm import Session

from polaris.conversation.domain.conversation_session import ConversationSession
from polaris.conversation.mapper import ConversationSessionMapper
from polaris.infra.db.models.conversation_session import ConversationSessionModel


class ConversationSessionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def find_by_user(self, telegram_user_id: int) -> ConversationSession | None:
        row = self._session.get(ConversationSessionModel, telegram_user_id)
        return ConversationSessionMapper.to_entity(row) if row is not None else None

    def save(self, entity: ConversationSession) -> ConversationSession:
        row = self._session.get(ConversationSessionModel, entity.telegram_user_id)
        if row is None:
            row = ConversationSessionMapper.to_model(entity)
            self._session.add(row)
        else:
            ConversationSessionMapper.to_model(entity, row=row)
        self._session.flush()
        return ConversationSessionMapper.to_entity(row)

    def delete_by_user(self, telegram_user_id: int) -> None:
        row = self._session.get(ConversationSessionModel, telegram_user_id)
        if row is not None:
            self._session.delete(row)
            self._session.flush()
