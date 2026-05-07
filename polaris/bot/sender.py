from loguru import logger
from telegram import Bot, Message

# Telegram caps text messages at 4096 chars. We slice below that with a small
# cushion so any per-locale rendering or accidental whitespace doesn't push us
# over. Splits prefer paragraph then line boundaries to keep the output legible.
TELEGRAM_MAX_LEN = 4000


def split_for_telegram(text: str, max_len: int = TELEGRAM_MAX_LEN) -> list[str]:
    if not text:
        return [""]
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > max_len:
        slice_at = remaining.rfind("\n\n", 0, max_len)
        if slice_at == -1 or slice_at < max_len // 4:
            slice_at = remaining.rfind("\n", 0, max_len)
        if slice_at == -1 or slice_at < max_len // 4:
            slice_at = remaining.rfind(" ", 0, max_len)
        if slice_at == -1 or slice_at < max_len // 4:
            slice_at = max_len
        chunk = remaining[:slice_at].rstrip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[slice_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


async def send_message(bot: Bot, chat_id: int, text: str) -> None:
    for chunk in split_for_telegram(text):
        logger.info("telegram outbound: chat_id={} len={}", chat_id, len(chunk))
        await bot.send_message(chat_id=chat_id, text=chunk)


async def safe_reply(message: Message, text: str, **kwargs) -> None:
    """Reply to a Telegram message, transparently splitting long text into
    multiple sends so we never trip the 4096-char API limit. Use everywhere
    user-facing LLM output is sent — short fixed strings can keep using
    `message.reply_text` directly."""
    chunks = split_for_telegram(text)
    for chunk in chunks:
        logger.info("telegram outbound: chat_id={} len={}", message.chat_id, len(chunk))
        await message.reply_text(chunk, **kwargs)
