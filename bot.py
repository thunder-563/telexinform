import os
import asyncio
import logging
from contextlib import suppress

from aiohttp import web
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
PORT = int(os.getenv("PORT", "10000"))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "Hello! Bot is online. Use /help to see commands."
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "Available commands:\\n"
            "/start - Start the bot\\n"
            "/help - Show this help\\n"
            "/ping - Check whether the bot is responding"
        )


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text("Pong! Bot is running.")


async def health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "telegram-bot"})


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN environment variable is missing. Add it in Render "
            "Dashboard > your service > Environment."
        )

    # Render Web Services require an HTTP listener on 0.0.0.0:$PORT.
    web_app = web.Application()
    web_app.router.add_get("/", health)
    web_app.router.add_get("/health", health)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(web_app_runner := runner, host="0.0.0.0", port=PORT)
    await site.start()
    logger.info("Health server listening on 0.0.0.0:%s", PORT)

    telegram_app = Application.builder().token(BOT_TOKEN).build()
    telegram_app.add_handler(CommandHandler("start", start))
    telegram_app.add_handler(CommandHandler("help", help_command))
    telegram_app.add_handler(CommandHandler("ping", ping))

    try:
        await telegram_app.initialize()
        await telegram_app.start()
        if telegram_app.updater is None:
            raise RuntimeError("Telegram updater could not be initialized.")
        await telegram_app.updater.start_polling(drop_pending_updates=False)
        logger.info("Telegram polling started.")
        await asyncio.Event().wait()
    finally:
        logger.info("Shutting down bot...")
        with suppress(Exception):
            if telegram_app.updater and telegram_app.updater.running:
                await telegram_app.updater.stop()
        with suppress(Exception):
            if telegram_app.running:
                await telegram_app.stop()
        with suppress(Exception):
            await telegram_app.shutdown()
        with suppress(Exception):
            await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
