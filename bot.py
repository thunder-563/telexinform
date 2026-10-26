
import os
import asyncio
import logging
import sqlite3
from contextlib import suppress

from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    TypeHandler,
)

# ---------------- CONFIGURATION ----------------

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
PORT = int(os.getenv("PORT", "10000"))

# Tumhari ID default admin hai.
# Multiple admins ke liye ADMIN_IDS env variable use kar sakte ho.
ADMIN_IDS = {
    int(item.strip())
    for item in os.getenv("ADMIN_IDS", "1447169580").split(",")
    if item.strip().isdigit()
}

# Render par default database location.
# Persistent disk/database configure na ho to data reset ho sakta hai.
DB_PATH = os.getenv("DB_PATH", "bot_users.db")


# ---------------- DATABASE ----------------

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT,
                username TEXT,
                first_seen TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


def save_user(user):
    if not user:
        return

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT INTO users (user_id, first_name, username)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                first_name = excluded.first_name,
                username = excluded.username
        """, (user.id, user.first_name or "", user.username or ""))


def get_user_count():
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def get_all_user_ids():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("SELECT user_id FROM users").fetchall()
    return [row[0] for row in rows]


# ---------------- MENUS ----------------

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


def admin_menu():
    keyboard = [
        [
            InlineKeyboardButton("📊 User Stats", callback_data="admin_stats"),
            InlineKeyboardButton("📚 Commands", callback_data="admin_help"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def is_admin(user_id):
    return user_id in ADMIN_IDS


# ---------------- USER TRACKING ----------------

async def track_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user:
        try:
            save_user(user)
        except Exception:
            logger.exception("Could not save user")


# ---------------- USER COMMANDS ----------------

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
            "📚 Available commands:\n\n"
            "/start - Open main menu\n"
            "/help - Show help\n"
            "/ping - Check bot status\n"
            "/id - Show your Telegram ID"
        )


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text("Pong! Bot is running. ✅")


async def get_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user and update.effective_message:
        await update.effective_message.reply_text(
            f"Your Telegram ID: {update.effective_user.id}"
        )


# ---------------- ADMIN COMMANDS ----------------

async def admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.effective_message

    if not user or not message:
        return

    if not is_admin(user.id):
        await message.reply_text("⛔ You are not authorized to use the admin panel.")
        return

    await message.reply_text(
        "🔐 Admin Panel\n\n"
        "Choose an option or use the commands below:\n"
        "/stats - View registered users\n"
        "/broadcast Your message - Send an announcement\n"
        "/cancel - Cancel a broadcast command",
        reply_markup=admin_menu(),
    )


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.effective_message

    if not user or not message:
        return

    if not is_admin(user.id):
        await message.reply_text("⛔ Admin access required.")
        return

    await message.reply_text(
        f"📊 Bot Statistics\n\n"
        f"Registered users: {get_user_count()}"
    )


async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.effective_message

    if not user or not message:
        return

    if not is_admin(user.id):
        await message.reply_text("⛔ Admin access required.")
        return

    announcement = " ".join(context.args).strip()

    if not announcement:
        await message.reply_text(
            "Message missing.\n\n"
            "Use this format:\n"
            "/broadcast Your announcement here\n\n"
            "Example:\n"
            "/broadcast New updates are available!"
        )
        return

    user_ids = get_all_user_ids()
    if not user_ids:
        await message.reply_text(
            "No registered users found yet. Users must start/interact with the bot first."
        )
        return

    sent = 0
    failed = 0

    status = await message.reply_text(
        f"📢 Broadcast started for {len(user_ids)} registered users..."
    )

    for user_id in user_ids:
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=f"📢 Announcement\n\n{announcement}",
            )
            sent += 1
        except Exception as exc:
            failed += 1
            logger.warning("Broadcast failed for user %s: %s", user_id, exc)

        # Avoid sending too quickly.
        await asyncio.sleep(0.05)

    await status.edit_text(
        "✅ Broadcast finished.\n\n"
        f"Delivered: {sent}\n"
        f"Failed: {failed}\n\n"
        "Some users may have blocked the bot or not started it."
    )


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "There is no multi-step broadcast in progress. "
            "Use /broadcast Your message to send an announcement."
        )


# ---------------- BUTTON HANDLER ----------------

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return

    await query.answer()
    user = query.from_user

    if query.data == "help":
        text = (
            "📚 Help\n\n"
            "/start - Main menu\n"
            "/help - Commands\n"
            "/ping - Bot status\n"
            "/id - Your Telegram ID"
        )
    elif query.data == "about":
        text = "ℹ️ About\n\nThis Telegram bot is running on Render."
    elif query.data == "contact":
        text = "📞 Contact\n\nContact the bot administrator for assistance."
    elif query.data == "ping":
        text = "Pong! Bot is running. ✅"
    elif query.data == "admin_stats":
        if not is_admin(user.id):
            text = "⛔ Admin access required."
        else:
            text = f"📊 Registered users: {get_user_count()}"
    elif query.data == "admin_help":
        if not is_admin(user.id):
            text = "⛔ Admin access required."
        else:
            text = (
                "🔐 Admin Commands\n\n"
                "/admin - Open admin panel\n"
                "/stats - User count\n"
                "/broadcast Your message - Send announcement"
            )
    else:
        text = "Unknown option. Send /start to reopen the menu."

    if query.message:
        await query.message.reply_text(text)


# ---------------- HEALTH ENDPOINT ----------------

async def health(request: web.Request):
    return web.json_response({
        "status": "ok",
        "service": "telegram-bot",
    })


# ---------------- START BOT ----------------

async def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Add it in Render Environment.")

    init_db()

    web_app = web.Application()
    web_app.router.add_get("/", health)
    web_app.router.add_get("/health", health)

    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info("Health server listening on port %s", PORT)

    telegram_app = Application.builder().token(BOT_TOKEN).build()

    # Track users from all Telegram updates.
    telegram_app.add_handler(TypeHandler(Update, track_user), group=-1)

    telegram_app.add_handler(CommandHandler("start", start))
    telegram_app.add_handler(CommandHandler("help", help_command))
    telegram_app.add_handler(CommandHandler("ping", ping))
    telegram_app.add_handler(CommandHandler("id", get_id))
    telegram_app.add_handler(CommandHandler("admin", admin))
    telegram_app.add_handler(CommandHandler("stats", stats))
    telegram_app.add_handler(CommandHandler("broadcast", broadcast))
    telegram_app.add_handler(CommandHandler("cancel", cancel_command))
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
