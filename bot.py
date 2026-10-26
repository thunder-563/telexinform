
import os
import time
import sqlite3
import logging
from datetime import datetime, timezone

import aiohttp
from aiohttp import web
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

# ---------------- CONFIGURATION ----------------

BOT_TOKEN = os.getenv("8883531961:AAEwKZ4g5Wk7bAO9fccHUy_yjUloSWW1Mls", "").strip()
API_TOKEN = os.getenv("8832424926:QTaR3W3e", "").strip()
API_URL = "https://leakosintapi.com/"

DB_FILE = os.getenv("DB_FILE", "bot_users.db")
PORT = int(os.getenv("PORT", "10000"))

ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ---------------- DATABASE ----------------


def init_db():
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_seen TEXT NOT NULL
            )
        """)
        conn.commit()


def save_user(user_id):
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO users (user_id, first_seen)
            VALUES (?, ?)
            """,
            (
                user_id,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()


def get_user_ids():
    with sqlite3.connect(DB_FILE) as conn:
        rows = conn.execute(
            "SELECT user_id FROM users"
        ).fetchall()
    return [row[0] for row in rows]


def get_user_count():
    with sqlite3.connect(DB_FILE) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()
    return row[0]


def is_admin(user_id):
    return user_id in ADMIN_IDS


# ---------------- START / HELP ----------------


async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if user:
        save_user(user.id)

    keyboard = [
        [
            InlineKeyboardButton(
                "Help",
                callback_data="help",
            ),
            InlineKeyboardButton(
                "Check Bot",
                callback_data="ping",
            ),
        ],
        [
            InlineKeyboardButton(
                "My Telegram ID",
                callback_data="myid",
            )
        ],
    ]

    await update.effective_message.reply_text(
        "Welcome to the Telegram Bot!\n\n"
        "Available commands:\n"
        "/start - Start the bot\n"
        "/help - Help menu\n"
        "/ping - Check bot status\n"
        "/id - Show your Telegram ID\n"
        "/apitest - Test API configuration\n\n"
        "Admin commands are available to authorized admins only.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    await update.effective_message.reply_text(
        "BOT HELP\n\n"
        "/start - Start the bot\n"
        "/help - Show this help\n"
        "/ping - Check bot response\n"
        "/id - Show your Telegram ID\n"
        "/apitest - Check API connectivity/configuration\n\n"
        "Admin commands:\n"
        "/admin - Admin menu\n"
        "/stats - User statistics\n"
        "/broadcast Your message - Send an announcement\n\n"
        "API testing does not provide private personal records."
    )


async def ping(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    await update.effective_message.reply_text(
        "Bot is online and responding."
    )


async def show_id(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if user:
        save_user(user.id)
        await update.effective_message.reply_text(
            f"Your Telegram ID: {user.id}"
        )


# ---------------- BUTTONS ----------------


async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await query.answer()

    user = update.effective_user

    if user:
        save_user(user.id)

    if query.data == "help":
        await query.message.reply_text(
            "Commands: /start, /help, /ping, /id, /apitest"
        )

    elif query.data == "ping":
        await query.message.reply_text("Bot is online.")

    elif query.data == "myid":
        await query.message.reply_text(
            f"Your Telegram ID: {user.id}"
        )

    elif query.data == "admin":
        if not user or not is_admin(user.id):
            await query.message.reply_text(
                "You are not authorized to use the admin menu."
            )
            return

        await query.message.reply_text(
            "ADMIN MENU\n\n"
            "/stats - View user statistics\n"
            "/apitest - Test API configuration\n"
            "/broadcast Your message - Send announcement"
        )


# ---------------- ADMIN ----------------


async def admin_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        await update.effective_message.reply_text(
            "Access denied. Admin only."
        )
        return

    keyboard = [
        [
            InlineKeyboardButton(
                "User Statistics",
                callback_data="admin",
            )
        ],
        [
            InlineKeyboardButton(
                "Check API",
                callback_data="admin_api_help",
            )
        ],
    ]

    await update.effective_message.reply_text(
        "Admin panel",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def stats_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        await update.effective_message.reply_text(
            "Access denied. Admin only."
        )
        return

    await update.effective_message.reply_text(
        f"Bot statistics\n\n"
        f"Registered users: {get_user_count()}\n"
        f"Server time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"
    )


async def broadcast_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        await update.effective_message.reply_text(
            "Access denied. Admin only."
        )
        return

    message = " ".join(context.args).strip()

    if not message:
        await update.effective_message.reply_text(
            "Usage:\n/broadcast Your announcement here"
        )
        return

    user_ids = get_user_ids()
    sent = 0
    failed = 0

    status_message = await update.effective_message.reply_text(
        f"Sending announcement to {len(user_ids)} registered users..."
    )

    for target_id in user_ids:
        try:
            await context.bot.send_message(
                chat_id=target_id,
                text=message,
            )
            sent += 1

        except Exception as exc:
            failed += 1
            logger.warning(
                "Broadcast failed for a user (%s)",
                type(exc).__name__,
            )

    await status_message.edit_text(
        f"Broadcast finished.\n"
        f"Sent: {sent}\n"
        f"Failed: {failed}"
    )


# ---------------- API TEST ----------------


async def apitest_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not user or not is_admin(user.id):
        await update.effective_message.reply_text(
            "Access denied. Admin only."
        )
        return

    if not API_TOKEN:
        await update.effective_message.reply_text(
            "LEAK_API_TOKEN is not configured.\n"
            "Add it in Render Environment Variables."
        )
        return

    status_message = await update.effective_message.reply_text(
        "Testing API configuration..."
    )

    payload = {
        "token": API_TOKEN,
        "request": "connection test",
        "limit": 100,
        "type": "short",
        "lang": "en",
    }

    try:
        timeout = aiohttp.ClientTimeout(total=20)

        async with aiohttp.ClientSession(
            timeout=timeout
        ) as session:
            async with session.post(
                API_URL,
                json=payload,
            ) as response:

                status = response.status

                try:
                    data = await response.json(
                        content_type=None
                    )
                except Exception:
                    data = None

        if status != 200:
            result = (
                f"HTTP status: {status}\n"
                "Check the API endpoint and provider status."
            )

        elif isinstance(data, dict) and "Error code" in data:
            error_code = str(
                data.get("Error code", "Unknown")
            )[:150]

            result = (
                f"API error code: {error_code}\n\n"
                "Check your API token, remaining balance, "
                "request format and provider documentation."
            )

        elif isinstance(data, dict):
            result = (
                "API returned a JSON response without an "
                "Error code field.\n"
                "This confirms a response was received, "
                "but does not guarantee that every API feature works."
            )

        else:
            result = (
                "Unexpected or non-JSON response.\n"
                "Check the provider documentation."
            )

    except aiohttp.ClientError as exc:
        logger.warning(
            "API connection failed (%s)",
            type(exc).__name__,
        )
        result = (
            "Could not connect to the API.\n"
            "Check network access and the API endpoint."
        )

    except Exception as exc:
        logger.exception("API test failed")
        result = (
            "API test failed unexpectedly.\n"
            f"Error type: {type(exc).__name__}"
        )

    await status_message.edit_text(
        f"API test result:\n\n{result}"
    )


# ---------------- HEALTH SERVER ----------------


async def home(request):
    return web.json_response({
        "status": "ok",
        "service": "telegram-bot",
    })


async def health(request):
    return web.json_response({
        "status": "ok",
        "service": "telegram-bot",
        "timestamp": int(time.time()),
    })


async def post_init(application: Application):
    web_app = web.Application()
    web_app.router.add_get("/", home)
    web_app.router.add_get("/health", health)

    runner = web.AppRunner(web_app)
    await runner.setup()

    site = web.TCPSite(
        runner,
        host="0.0.0.0",
        port=PORT,
    )
    await site.start()

    application.bot_data["web_runner"] = runner
    logger.info("Health server started on port %s", PORT)


async def post_shutdown(application: Application):
    runner = application.bot_data.get("web_runner")

    if runner:
        await runner.cleanup()


# ---------------- ERROR HANDLER ----------------


async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
):
    error = context.error

    logger.error(
        "Telegram handler error: %s",
        type(error).__name__ if error else "UnknownError",
    )


# ---------------- MAIN ----------------


def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing. Set it in Render Environment Variables."
        )

    init_db()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("ping", ping))
    application.add_handler(CommandHandler("id", show_id))
    application.add_handler(CommandHandler("admin", admin_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("broadcast", broadcast_command))
    application.add_handler(CommandHandler("apitest", apitest_command))
    application.add_handler(CallbackQueryHandler(button_handler))

    application.add_error_handler(error_handler)

    logger.info("Starting Telegram bot...")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
