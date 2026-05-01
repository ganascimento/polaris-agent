class ConversationDomainError(Exception):
    """Base for conversation slice domain errors."""


class InvalidConversationStateError(ConversationDomainError):
    """state != idle requires non-null state_payload."""
