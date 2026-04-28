from loguru import logger
from telegram import Bot


async def send_message(bot: Bot, chat_id: int, text: str) -> None:
    logger.info("telegram outbound: chat_id={} len={}", chat_id, len(text))
    await bot.send_message(chat_id=chat_id, text=text)
