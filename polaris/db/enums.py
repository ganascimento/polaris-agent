from enum import StrEnum


class CreditCardBrand(StrEnum):
    visa = "visa"
    mastercard = "mastercard"
    amex = "amex"
    elo = "elo"
    other = "other"


class InvoiceStatus(StrEnum):
    draft = "draft"
    closed = "closed"


class ExpenseKind(StrEnum):
    recurring = "recurring"
    long_term = "long_term"


class SubscriptionSubcategory(StrEnum):
    streaming = "streaming"
    gym = "gym"
    saas = "saas"
    news = "news"
    app_subscription = "app_subscription"
    other = "other"


class LongTermCategory(StrEnum):
    financing = "financing"
    education = "education"
    installment = "installment"
    other = "other"


class IngestionStatus(StrEnum):
    ok = "ok"
    partial = "partial"
    failed = "failed"


class ConversationState(StrEnum):
    idle = "idle"
    awaiting_debate_answer = "awaiting_debate_answer"
    awaiting_confirmation = "awaiting_confirmation"
    awaiting_file_classification = "awaiting_file_classification"


class DebateStatus(StrEnum):
    running = "running"
    paused_awaiting_user = "paused_awaiting_user"
    completed = "completed"
    abandoned = "abandoned"


class LLMProvider(StrEnum):
    openai = "openai"
    anthropic = "anthropic"
    gemini = "gemini"


class CategoryCacheSource(StrEnum):
    llm = "llm"
    user_correction = "user_correction"


class TransactionCategory(StrEnum):
    housing = "housing"
    food = "food"
    transport = "transport"
    health = "health"
    education = "education"
    leisure_and_personal = "leisure_and_personal"
    subscriptions = "subscriptions"
    debt_and_interest = "debt_and_interest"
    income = "income"
    investments = "investments"
    other = "other"
