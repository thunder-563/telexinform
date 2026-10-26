
import os
import asyncio
import logging
from contextlib import suppress

from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
PORT = int(os.getenv("PORT", "10000"))


def main_menu():
    keyboard = [
        [
            InlineKeyboardButton("📚 Help", callback_data="help"),
            InlineKeyboardButton("ℹ️ About", callback_data="about"),
        ],
        [
            InlineKeyboardButton("📞 Contact", callback_data="contact"),
            InlineKeyboardButton("🔄 Ping", callback_data="ping"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "👋 Welcome!\n\n"
            "Your bot is online. Choose an option below:",
            reply_markup=main_menu(),
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "Available commands:\n"
            "/start - Open main menu\n"
            "/help - Show help\n"
            "/ping - Check bot status"
        )


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "Pong! Bot is running."
        )


async def button_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    if not query:
        return

    await query.answer()

    if query.data == "help":
        text = (
            "📚 Help\n\n"
            "/start - Main menu\n"
            "/help - Commands\n"
            "/ping - Bot status"
        )
    elif query.data == "about":
        text = (
            "ℹ️ About\n\n"
            "This Telegram bot is running on Render."
        )
    elif query.data == "contact":
        text = (
            "📞 Contact\n\n"
            "Contact the bot administrator for assistance."
        )
    elif query.data == "ping":
        text = "Pong! Bot is running."
    else:
        text = "Unknown option. Send /start to reopen the menu."

    await query.message.reply_text(text)


async def health(request: web.Request):
    return web.json_response({
        "status": "ok",
        "service": "telegram-bot",
    })


async def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing. Add it in Render Environment."
        )

    web_app = web.Application()
    web_app.router.add_get("/", health)
    web_app.router.add_get("/health", health)

    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info("Health server listening on port %s", PORT)

    telegram_app = Application.builder().token(BOT_TOKEN).build()
    telegram_app.add_handler(CommandHandler("start", start))
    telegram_app.add_handler(CommandHandler("help", help_command))
    telegram_app.add_handler(CommandHandler("ping", ping))
    telegram_app.add_handler(CallbackQueryHandler(button_handler))

    try:
        await telegram_app.initialize()
        await telegram_app.start()

        if telegram_app.updater is None:
            raise RuntimeError("Telegram updater unavailable.")

        await telegram_app.updater.start_polling()
        logger.info("Telegram polling started.")

        await asyncio.Event().wait()

    finally:
        logger.info("Shutting down...")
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
