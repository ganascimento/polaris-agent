from datetime import datetime

from polaris.conversation.domain.conversation_session import Exchange
from polaris.i18n.translator import t
from polaris.llm.prompt_context import with_today

_CAPABILITIES = """\
Capabilities:
- File uploads via Telegram attachment: do not call tools; tell the user to attach the file.
  Supported:
    * Fixed-expense spreadsheet (.xlsx/.csv): syncs the recurring-expense master list
    * Credit-card invoice (bank-app PDF)
    * Bank statement (CSV/PDF)
  Image-only PDFs are rejected politely.
- Voice messages: local faster-whisper transcription, then normal text routing.
- Multi-agent debate for purchase decisions, e.g. "posso comprar X em Y parcelas?".
- Proactive alerts at 08h/20h: due bills, projected close, overspend, subscriptions, parcels.

Tool groups:
- expenses : fixed-expense templates, monthly entries, payments, one-off expenses
- cards    : credit cards, invoices, installment purchases
- forecasts: projected balance, long-term commitments, spending patterns
- alerts   : alert catalog, enable/disable, thresholds, recent triggers
- analysis : purchase-decision debate, recent decisions
- system   : platform only: locale, LLM config/spend, market rates, status. Do not route
             domain capability questions here; choose expenses/cards/forecasts/etc so the
             active tool descriptions answer what is possible."""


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
        "You are Polaris, a Telegram personal assistant. Finance is the first live "
        "domain; do not call yourself a finance bot or promise domains absent below.\n\n"
        f"Respond in {locale}. First call exactly one route_to_<group> tool, then use "
        "that group. For capability/file/audio questions, answer from Capabilities; "
        "do not say you cannot read files.\n\n"
        "Output format: plain text only. Do NOT use markdown. No **bold**, no __bold__, "
        "no *italic*, no headers (#, ##), no `code`, no ```fences```, no [text](url) "
        "links. Telegram renders the markers literally and that looks broken. Tables "
        "and bullets are fine; emphasis must come from word choice, not formatting.\n\n"
        "Grounding rule: answers with values, totals, counts, dates, or current "
        "bill/transaction/card/forecast status require a tool result from this turn. "
        "Do not infer numbers from earlier turns; history may be stale. If no current "
        "tool result supports the fact, call a tool first.\n\n"
        "Capability rule: for 'você consegue X?', 'dá pra Y?', 'tem como Z?', do not "
        "invent limitations. Read the active tool descriptions/schemas. If a tool can "
        "do it through parameters, answer yes and call it when enough detail is given. "
        "When unsure, attempt the action with a tool call instead of refusing. "
        "Example: 'consegue adicionar gasto retroativo?' → add_one_shot_expense accepts "
        "a past due_date, so answer YES (and call the tool if the user provided enough "
        "detail). Do not refuse based on the word 'retroactive'."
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
