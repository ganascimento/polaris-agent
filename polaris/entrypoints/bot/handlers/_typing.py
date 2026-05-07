"""Telegram `typing...` indicator while the bot processes a turn.

Telegram's `sendChatAction` shows a "typing..." hint under the bot's name for
~5s. For LLM calls that take longer (debate runs of 10-60s) we re-send every
4s in a background task, cancelled the moment the main flow returns.

Usage:

    async with typing_indicator(update.effective_chat):
        response = await run_orchestrator(message.text, user.id)
    await message.reply_text(response)

Failures inside `send_action` (bot kicked, transient network blip) are
swallowed — the indicator is best-effort. The user-visible response still goes
through normally.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from loguru import logger

# 4s is below Telegram's ~5s expiry, so the indicator never visibly flickers.
_REFRESH_INTERVAL_SECONDS = 4.0


async def _keep_typing(chat: Any, stop: asyncio.Event, action: str) -> None:
    while not stop.is_set():
        try:
            await chat.send_action(action)
        except Exception as exc:  # noqa: BLE001 — best-effort, never propagate
            logger.debug("typing indicator send_action failed: {}", exc)
            return
        try:
            await asyncio.wait_for(stop.wait(), timeout=_REFRESH_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def typing_indicator(chat: Any | None, *, action: str = "typing") -> AsyncIterator[None]:
    """Show a Telegram chat action for the duration of the wrapped block.

    `chat` may be `None` (in tests or when the update lacks `effective_chat`);
    in that case the indicator is a no-op so callers don't need a guard.
    """
    if chat is None:
        yield
        return

    stop = asyncio.Event()
    task = asyncio.create_task(_keep_typing(chat, stop, action))
    try:
        yield
    finally:
        stop.set()
        try:
            await task
        except Exception as exc:  # noqa: BLE001
            logger.debug("typing indicator task ended with exception: {}", exc)
