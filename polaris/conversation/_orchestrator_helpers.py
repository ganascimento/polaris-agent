from datetime import datetime

from polaris.conversation.domain.conversation_session import Exchange
from polaris.i18n.translator import t
from polaris.llm.prompt_context import with_today

_CAPABILITIES = """\
Capabilities (use these when the user asks what you can do, or whether you accept a given input):
- File uploads via Telegram attachment — Polaris classifies the file and runs the matching
  ingestion pipeline. You do NOT call a tool for files; just confirm to the user that they
  can attach the file directly in the chat. Supported:
    * Fixed-expense spreadsheet (.xlsx / .csv) — bootstraps or syncs the master list
    * Credit-card invoice (PDF exported from the bank app)
    * Bank statement (CSV or PDF)
  Image-only PDFs are rejected with a friendly explanation.
- Voice messages — Polaris transcribes them locally with faster-whisper; voice routes the
  same way as text after transcription.
- Multi-agent debate (Conservative + QualityOfLife + Investments + deterministic judge) for
  important purchase decisions like "posso comprar X em Y parcelas?".
- Proactive alerts at 08h and 20h: bills due today, projected month close, category overspend,
  new subscription detected, parcel ending next month, etc.

Tool groups (pick one when the user wants an action or data query):
- expenses : fixed-expense templates, monthly entries, payments, one-off expenses
- cards    : credit cards, invoices, parceled purchases
- forecasts: cashflow projections, long-term commitments, spending patterns
- alerts   : enable/disable alerts, adjust thresholds, list active alerts
- analysis : spending breakdowns, category queries, monthly summaries
- system   : status, configuration, classification corrections, LLM spend, capability questions"""


def build_classifier_system_prompt(
    recent_exchanges: list[Exchange],
    *,
    now: datetime | None = None,
) -> str:
    """Minimal prompt for `_classify_group`.

    The router only needs to pick one `route_to_<group>` tool — each tool already
    carries its own description via `bind_tools`, so we omit the capabilities block,
    the locale instruction (no prose is returned), and trim history to the last
    exchange (enough to disambiguate short follow-ups like "e o anterior?").
    """
    body = (
        "Classify the user's intent and call exactly one route_to_<group> tool. "
        "Do not produce prose."
    )
    if recent_exchanges:
        last = recent_exchanges[-1]
        body = f"{body}\n\nPrevious turn:\nuser: {last.user}\nbot: {last.bot}"
    return with_today(body, now=now)


def build_system_prompt(
    locale: str,
    recent_exchanges: list[Exchange],
    *,
    now: datetime | None = None,
) -> str:
    header = (
        "You are Polaris, a personal assistant operated through Telegram. Your current "
        "capabilities focus on personal finance, but the assistant is meant to grow into "
        "broader domains over time (reminders, calendar, email, automations). When the "
        "user asks what you are, present yourself as a personal assistant whose finance "
        "features are the first available area — do not call yourself a finance bot, and "
        "do not promise areas that aren't in the Capabilities section yet.\n\n"
        f"Respond in {locale}. Always classify the intent first by calling exactly one "
        "route_to_<group> tool; then operate within the chosen group. When the user asks "
        "about your own capabilities (what you do, whether you accept a file or audio), "
        "answer in prose grounded in the Capabilities section below — do not say you "
        "cannot read files."
    )
    body = f"{header}\n\n{_CAPABILITIES}"
    if recent_exchanges:
        history_lines: list[str] = []
        for ex in recent_exchanges[-10:]:
            history_lines.append(f"user: {ex.user}")
            history_lines.append(f"bot: {ex.bot}")
        history = "\n".join(history_lines)
        body = f"{body}\n\nRecent conversation:\n{history}"
    return with_today(body, now=now)


def render_tool_failed(tool_name: str, code: str, message: str, locale: str) -> str:
    return t("bot.tool_failed", locale=locale, tool=tool_name, code=code, message=message)


def render_budget_exceeded(spent: str, limit: str, locale: str) -> str:
    return t("bot.budget_exceeded", locale=locale, spent=spent, limit=limit)
