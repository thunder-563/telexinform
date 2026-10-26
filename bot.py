
import os
import json
import time
import sqlite3
import asyncio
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
    MessageHandler,
    filters,
)

# ================= CONFIGURATION =================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
API_TOKEN = os.getenv("LEAK_API_TOKEN", "")
API_URL = "https://leakosintapi.com/"

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "1447169580").split(",")
    if x.strip().isdigit()
}

DB_FILE = os.getenv("DB_FILE", "bot_users.db")
PORT = int(os.getenv("PORT", "10000"))

# =================================================


def init_db():
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT,
                username TEXT,
                first_seen TEXT
            )
        """)
        conn.commit()


def track_user(user):
    if not user or user.is_bot:
        return

    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("""
            INSERT INTO users
                (user_id, first_name, username, first_seen)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                first_name=excluded.first_name,
                username=excluded.username
        """, (
            user.id,
            user.first_name or "",
            user.username or "",
            datetime.now(timezone.utc).isoformat(),
        ))
        conn.commit()


def is_admin(user_id):
    return user_id in ADMIN_IDS


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    track_user(user)

    keyboard = [
        [
            InlineKeyboardButton("Help", callback_data="help"),
            InlineKeyboardButton("About", callback_data="about"),
        ],
        [InlineKeyboardButton("Ping", callback_data="ping")],
    ]

    await update.effective_message.reply_text(
        f"Welcome, {user.first_name}!\n\n"
        "TelexInform bot is running.\n"
        "Use /help to see available commands.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track_user(update.effective_user)

    await update.effective_message.reply_text(
        "Available commands:\n"
        "/start - Start the bot\n"
        "/help - Show help\n"
        "/ping - Check bot status\n"
        "/id - Show your Telegram ID\n"
        "/apitest - Admin-only API connectivity test\n\n"
        "Admin commands:\n"
        "/admin - Admin menu\n"
        "/stats - User count\n"
        "/broadcast Your message - Send a notice to users"
    )


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    track_user(update.effective_user)
    await update.effective_message.reply_text("Pong! Bot is running.")


async def show_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    track_user(user)

    await update.effective_message.reply_text(
        f"Your Telegram ID: {user.id}"
    )


async def about(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "TelexInform is an informational Telegram bot."
    )


async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await query.answer()

    if query.data == "help":
        await query.message.reply_text(
            "Use /help for the command list."
        )
    elif query.data == "about":
        await query.message.reply_text(
            "TelexInform bot is active."
        )
    elif query.data == "ping":
        await query.message.reply_text(
            "Pong! Bot is running."
        )


async def admin_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not is_admin(user.id):
        await update.effective_message.reply_text("Access denied.")
        return

    keyboard = [
        [InlineKeyboardButton("User Stats", callback_data="admin_stats")],
        [InlineKeyboardButton("API Test", callback_data="admin_api")],
    ]

    await update.effective_message.reply_text(
        "Admin panel",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def admin_button(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query
    await query.answer()

    if not is_admin(query.from_user.id):
        await query.message.reply_text("Access denied.")
        return

    if query.data == "admin_stats":
        await send_stats(query.message)
    elif query.data == "admin_api":
        await query.message.reply_text(
            "Send /apitest to test API connectivity."
        )


async def send_stats(message):
    with sqlite3.connect(DB_FILE) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]

    await message.reply_text(f"Tracked users: {count}")


async def stats_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not is_admin(update.effective_user.id):
        await update.effective_message.reply_text("Access denied.")
        return

    await send_stats(update.effective_message)


async def broadcast_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not is_admin(user.id):
        await update.effective_message.reply_text("Access denied.")
        return

    message_text = " ".join(context.args).strip()

    if not message_text:
        await update.effective_message.reply_text(
            "Usage: /broadcast Your announcement"
        )
        return

    with sqlite3.connect(DB_FILE) as conn:
        user_ids = [
            row[0] for row in
            conn.execute("SELECT user_id FROM users").fetchall()
        ]

    sent = 0
    failed = 0

    await update.effective_message.reply_text(
        f"Broadcast started for {len(user_ids)} users."
    )

    for user_id in user_ids:
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=message_text,
            )
            sent += 1
        except Exception:
            failed += 1

        await asyncio.sleep(0.05)

    await update.effective_message.reply_text(
        f"Broadcast finished.\nSent: {sent}\nFailed: {failed}"
    )


async def api_test(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = update.effective_user

    if not is_admin(user.id):
        await update.effective_message.reply_text("Access denied.")
        return

    if not API_TOKEN:
        await update.effective_message.reply_text(
            "API token missing. Set LEAK_API_TOKEN in Render Environment."
        )
        return

    await update.effective_message.reply_text(
        "Testing API connection. This may consume one API request."
    )

    payload = {
        "token": API_TOKEN,
        "request": "connection test",
        "limit": 100,
        "type": "short",
        "lang": "en",
    }

    try:
        timeout = aiohttp.ClientTimeout(total=15)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                API_URL,
                json=payload,
            ) as response:
                status = response.status

                try:
                    data = await response.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    data = None

        if status != 200:
            result = f"API returned HTTP status {status}."
        elif isinstance(data, dict) and "Error code" in data:
            result = (
                "API responded but reported an error. "
                "Check token, balance and provider documentation."
            )
        elif isinstance(data, dict):
            result = "API returned a JSON response successfully."
        else:
            result = "API responded, but its format was unexpected."

        await update.effective_message.reply_text(
            f"API test result:\n{result}"
        )

    except asyncio.TimeoutError:
        await update.effective_message.reply_text(
            "API request timed out."
        )
    except aiohttp.ClientError:
        await update.effective_message.reply_text(
            "Could not connect to API. Check network and endpoint."
        )


async def health(request):
    return web.json_response({
        "status": "ok",
        "service": "telegram-bot",
    })


async def root(request):
    return web.json_response({
        "service": "telexinform",
        "status": "running",
    })


async def start_web_server():
    app = web.Application()
    app.router.add_get("/", root)
    app.router.add_get("/health", health)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    return runner


async def post_init(application: Application):
    application.bot_data["web_runner"] = await start_web_server()


async def post_shutdown(application: Application):
    runner = application.bot_data.get("web_runner")
    if runner:
        await runner.cleanup()


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing in Render Environment.")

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
    application.add_handler(CommandHandler("apitest", api_test))
    application.add_handler(CallbackQueryHandler(admin_button, pattern="^admin_"))
    application.add_handler(CallbackQueryHandler(button_handler))

    print("TelexInform bot starting...")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
