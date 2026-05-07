from datetime import datetime

from polaris.conversation.domain.conversation_session import Exchange
from polaris.infra.i18n.translator import t
from polaris.infra.llm.prompt_context import today_preamble, with_today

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
             (OUTFLOWS only — never income/salary/renda)
- cards    : credit cards, invoices, installment purchases
- forecasts: projected balance, long-term commitments, spending patterns
- alerts   : alert catalog, enable/disable, thresholds, recent triggers
- analysis : purchase-decision debate, recent decisions, AND monthly income
             (salário/renda/ganho/faturamento) — set/list/delete income records,
             "quanto sobra no fim do mês"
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


def build_static_system_prompt(locale: str) -> str:
    """Static portion of the orchestrator system prompt — header + capabilities.
    Stable across turns for a given locale, so it is the natural unit to wrap
    in a prompt-cache breakpoint on Anthropic.
    """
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
    return f"{header}\n\n{_CAPABILITIES}"


def build_dynamic_system_suffix(
    recent_exchanges: list[Exchange],
    *,
    now: datetime | None = None,
) -> str:
    """Dynamic portion of the orchestrator system prompt — today's date and
    recent conversation history. Sits in an uncached block on Anthropic so
    the static prefix above remains cacheable across turns.
    """
    parts: list[str] = [today_preamble(now=now)]
    if recent_exchanges:
        history_lines: list[str] = []
        for ex in recent_exchanges[-10:]:
            history_lines.append(f"user: {ex.user}")
            history_lines.append(f"bot: {ex.bot}")
        parts.append("Recent conversation:\n" + "\n".join(history_lines))
    return "\n\n".join(parts)


def build_system_prompt(
    locale: str,
    recent_exchanges: list[Exchange],
    *,
    now: datetime | None = None,
) -> str:
    """Single-string flattening of the static + history parts. Used by tests
    and any non-cache-aware callers; the orchestrator's tool-loop path builds
    the SystemMessage directly from the two parts to enable Anthropic
    prompt caching."""
    body = build_static_system_prompt(locale)
    if recent_exchanges:
        history_lines: list[str] = []
        for ex in recent_exchanges[-10:]:
            history_lines.append(f"user: {ex.user}")
            history_lines.append(f"bot: {ex.bot}")
        body = f"{body}\n\nRecent conversation:\n" + "\n".join(history_lines)
    return with_today(body, now=now)


def render_tool_failed(tool_name: str, code: str, message: str, locale: str) -> str:
    return t("bot.tool_failed", locale=locale, tool=tool_name, code=code, message=message)


def render_budget_exceeded(spent: str, limit: str, locale: str) -> str:
    return t("bot.budget_exceeded", locale=locale, spent=spent, limit=limit)
