from polaris.conversation.domain.conversation_session import Exchange
from polaris.i18n.translator import t


def build_system_prompt(locale: str, recent_exchanges: list[Exchange]) -> str:
    header = (
        "You are Polaris, a personal finance assistant. The user interacts via Telegram. "
        f"Respond in {locale}. Always classify the intent first by calling exactly one "
        "route_to_<group> tool; then operate within the chosen group."
    )
    if not recent_exchanges:
        return header
    history_lines: list[str] = []
    for ex in recent_exchanges[-10:]:
        history_lines.append(f"user: {ex.user}")
        history_lines.append(f"bot: {ex.bot}")
    history = "\n".join(history_lines)
    return f"{header}\n\nRecent conversation:\n{history}"


def render_tool_failed(tool_name: str, code: str, message: str, locale: str) -> str:
    return t("bot.tool_failed", locale=locale, tool=tool_name, code=code, message=message)


def render_budget_exceeded(spent: str, limit: str, locale: str) -> str:
    return t("bot.budget_exceeded", locale=locale, spent=spent, limit=limit)
