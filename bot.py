
import os
import asyncio
import sqlite3
import logging
from datetime import datetime, timezone

import aiohttp
from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

# =============== CONFIGURATION ===============
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
API_TOKEN = os.getenv("LEAK_API_TOKEN", "").strip()
API_URL = os.getenv("API_URL", "https://leakosintapi.com/").strip()
DB_FILE = os.getenv("DB_FILE", "bot_users.db")
PORT = int(os.getenv("PORT", "10000"))
REFERRAL_REWARD = 50

ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
)
logger = logging.getLogger("telexinform")


# =============== DATABASE ===============
def db_connect():
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db():
    with db_connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_seen TEXT NOT NULL
            )
        """)

        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(users)").fetchall()
        }

        if "tokens" not in columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN tokens INTEGER NOT NULL DEFAULT 0"
            )

        if "referred_by" not in columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN referred_by INTEGER"
            )

        if "referral_rewarded" not in columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN "
                "referral_rewarded INTEGER NOT NULL DEFAULT 0"
            )

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_users_referred_by
            ON users(referred_by)
        """)

    logger.info("Database initialized")


def register_user(user_id, referrer_id=None):
    """
    Returns (is_new_user, rewarded_referrer_id).
    A reward is issued only when a user registers for the first time.
    """
    now = datetime.now(timezone.utc).isoformat()

    with db_connect() as conn:
        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute(
            "SELECT user_id FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        if existing:
            conn.commit()
            return False, None

        valid_referrer = None

        if referrer_id and referrer_id != user_id:
            referrer = conn.execute(
                "SELECT user_id FROM users WHERE user_id = ?",
                (referrer_id,),
            ).fetchone()

            if referrer:
                valid_referrer = referrer_id

        conn.execute(
            """
            INSERT INTO users
                (user_id, first_seen, tokens, referred_by, referral_rewarded)
            VALUES (?, ?, 0, ?, 0)
            """,
            (user_id, now, valid_referrer),
        )

        rewarded_referrer = None

        if valid_referrer is not None:
            conn.execute(
                "UPDATE users SET tokens = tokens + ? WHERE user_id = ?",
                (REFERRAL_REWARD, valid_referrer),
            )

            conn.execute(
                "UPDATE users SET referral_rewarded = 1 WHERE user_id = ?",
                (user_id,),
            )

            rewarded_referrer = valid_referrer

        conn.commit()

    return True, rewarded_referrer


def save_user(user_id):
    # Compatibility helper; does not award repeat referrals.
    register_user(user_id)


def get_user_ids():
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT user_id FROM users ORDER BY user_id"
        ).fetchall()
        return [row["user_id"] for row in rows]


def get_user_count():
    with db_connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM users"
        ).fetchone()
        return int(row["total"])


def get_user_stats(user_id):
    with db_connect() as conn:
        user = conn.execute(
            "SELECT tokens, referred_by FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        count = conn.execute(
            """
            SELECT COUNT(*) AS total
            FROM users
            WHERE referred_by = ? AND referral_rewarded = 1
            """,
            (user_id,),
        ).fetchone()["total"]

        return (dict(user) if user else None), int(count)


def is_admin(user_id):
    return user_id in ADMIN_IDS


# =============== KEYBOARDS ===============
def main_keyboard(user_id):
    rows = [
        [
            InlineKeyboardButton(
                "🎁 Referral Dashboard",
                callback_data="referral",
            ),
            InlineKeyboardButton("❓ Help", callback_data="help"),
        ],
        [
            InlineKeyboardButton("🏓 Ping", callback_data="ping"),
            InlineKeyboardButton("🆔 My ID", callback_data="myid"),
        ],
    ]

    if is_admin(user_id):
        rows.append([
            InlineKeyboardButton("🛠 Admin", callback_data="admin")
        ])

    return InlineKeyboardMarkup(rows)


def referral_text(user_id, bot_username):
    user, referral_count = get_user_stats(user_id)

    if not user:
        return "Pehle /start bhejo, phir referral link milega."

    link = f"https://t.me/{bot_username}?start={user_id}"

    return (
        "🎁 *Referral Dashboard*\n\n"
        f"✅ Successful referrals: *{referral_count}*\n"
        f"🪙 Your token balance: *{user['tokens']}*\n"
        f"🎯 Per successful referral: *{REFERRAL_REWARD} tokens*\n\n"
        "🔗 *Your referral link:*\n"
        f"`{link}`\n\n"
        "Reward tab milega jab koi eligible new user is link se "
        "bot ko pehli baar /start kare.\n"
        "Existing users, self-referrals aur repeat starts count nahi honge."
    )


# =============== START / HELP ===============
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.message:
        return

    user_id = update.effective_user.id
    referrer_id = None

    if context.args:
        arg = context.args[0].strip()
        if arg.isdigit():
            referrer_id = int(arg)

    is_new, rewarded_referrer = register_user(user_id, referrer_id)

    if rewarded_referrer:
        try:
            await context.bot.send_message(
                chat_id=rewarded_referrer,
                text=(
                    "🎉 Successful referral!\n"
                    f"+{REFERRAL_REWARD} tokens aapke account mein add hue."
                ),
            )
        except TelegramError:
            logger.info(
                "Could not notify referrer %s",
                rewarded_referrer,
            )

    if is_new:
        greeting = (
            f"👋 Welcome, {update.effective_user.first_name}!\n\n"
            "Bot is ready. Neeche menu se option choose karo.\n\n"
            f"🎁 Har successful referral par {REFERRAL_REWARD} tokens milte hain."
        )
    else:
        greeting = (
            f"👋 Welcome back, {update.effective_user.first_name}!\n\n"
            "Aapka account pehle se registered hai. "
            "Repeat /start par referral reward nahi milta."
        )

    await update.message.reply_text(
        greeting,
        reply_markup=main_keyboard(user_id),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = (
        "📚 *Bot Help*\n\n"
        "/start — Bot start karo\n"
        "/help — Help aur commands\n"
        "/ping — Bot status check\n"
        "/id — Apni Telegram ID\n"
        "/referral — Referral link aur token balance\n"
        "/admin — Admin menu\n"
        "/stats — User/referral statistics (admin)\n"
        "/broadcast MESSAGE — Users ko message (admin)\n"
        "/apitest — API connectivity test (admin)\n\n"
        f"Referral reward: *{REFERRAL_REWARD} tokens* per eligible new user."
    )

    if update.message:
        await update.message.reply_text(message, parse_mode="Markdown")


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message:
        await update.message.reply_text("🏓 Pong! Bot is running.")


async def my_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user and update.message:
        await update.message.reply_text(
            f"🆔 Your Telegram ID: `{update.effective_user.id}`",
            parse_mode="Markdown",
        )


async def referral_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.message:
        return

    me = await context.bot.get_me()

    await update.message.reply_text(
        referral_text(update.effective_user.id, me.username or ""),
        parse_mode="Markdown",
        disable_web_page_preview=True,
    )


# =============== ADMIN COMMANDS ===============
async def admin_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.message:
        return

    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ This command is for admins only.")
        return

    await update.message.reply_text(
        "🛠 *Admin Menu*\n\n"
        f"Registered users: `{get_user_count()}`\n\n"
        "/stats — Bot statistics\n"
        "/broadcast MESSAGE — Broadcast message\n"
        "/apitest — API connectivity test",
        parse_mode="Markdown",
    )


async def stats_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.message:
        return

    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admins only.")
        return

    with db_connect() as conn:
        total_tokens = conn.execute(
            "SELECT COALESCE(SUM(tokens), 0) AS total FROM users"
        ).fetchone()["total"]

        referral_total = conn.execute(
            "SELECT COUNT(*) AS total FROM users WHERE referral_rewarded = 1"
        ).fetchone()["total"]

    await update.message.reply_text(
        "📊 *Bot Statistics*\n\n"
        f"Registered users: `{get_user_count()}`\n"
        f"Successful referrals: `{referral_total}`\n"
        f"Total tokens credited: `{total_tokens}`",
        parse_mode="Markdown",
    )


async def broadcast(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.message:
        return

    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admins only.")
        return

    message = " ".join(context.args).strip()

    if not message:
        await update.message.reply_text(
            "Usage: /broadcast Your message here"
        )
        return

    user_ids = get_user_ids()
    sent = 0
    failed = 0

    status = await update.message.reply_text(
        f"📣 Starting broadcast to {len(user_ids)} users..."
    )

    for user_id in user_ids:
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=message,
            )
            sent += 1
        except TelegramError:
            failed += 1

        # Async delay avoids blocking the bot's event loop.
        await asyncio.sleep(0.04)

    await status.edit_text(
        f"✅ Broadcast complete.\nSent: {sent}\nFailed: {failed}"
    )


async def apitest(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.effective_user or not update.message:
        return

    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admins only.")
        return

    if not API_TOKEN:
        await update.message.reply_text(
            "⚠️ LEAK_API_TOKEN Render Environment Variables mein set nahi hai."
        )
        return

    payload = {
        "token": API_TOKEN,
        "request": "test",
        "limit": 1,
        "lang": "en",
    }

    try:
        timeout = aiohttp.ClientTimeout(total=15)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(API_URL, json=payload) as response:
                body = await response.text()

                # Avoid sending potentially sensitive or oversized responses.
                preview = body[:500]

                await update.message.reply_text(
                    f"API HTTP status: {response.status}\n"
                    f"Response preview:\n{preview}"
                )

    except (aiohttp.ClientError, TimeoutError) as exc:
        logger.warning("API test failed: %s", exc)
        await update.message.reply_text(
            "❌ API request failed. Check URL, token and service logs."
        )


# =============== BUTTON CALLBACKS ===============
async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query

    if not query or not query.from_user:
        return

    await query.answer()
    data = query.data

    if data == "help":
        await query.message.reply_text(
            "Commands: /start, /help, /ping, /id, /referral\n"
            "Admin: /admin, /stats, /broadcast, /apitest"
        )

    elif data == "ping":
        await query.message.reply_text("🏓 Pong! Bot is running.")

    elif data == "myid":
        await query.message.reply_text(
            f"🆔 Your Telegram ID: {query.from_user.id}"
        )

    elif data == "referral":
        me = await context.bot.get_me()

        await query.message.reply_text(
            referral_text(query.from_user.id, me.username or ""),
            parse_mode="Markdown",
            disable_web_page_preview=True,
        )

    elif data == "admin":
        if not is_admin(query.from_user.id):
            await query.message.reply_text("⛔ Admins only.")
        else:
            await query.message.reply_text(
                f"🛠 Admin menu\nRegistered users: {get_user_count()}\n"
                "Use /stats, /broadcast MESSAGE, /apitest"
            )


# =============== HEALTH SERVER ===============
async def health(request: web.Request):
    return web.json_response({
        "status": "ok",
        "service": "telexinform",
        "users": get_user_count(),
    })


async def on_startup(app: Application):
    init_db()

    web_app = web.Application()
    web_app.router.add_get("/", health)
    web_app.router.add_get("/health", health)

    runner = web.AppRunner(web_app)
    await runner.setup()

    site = web.TCPSite(
        runner,
        host="0.0.0.0",
        port=PORT,
    )
    await site.start()

    app.bot_data["health_runner"] = runner
    logger.info("Health server listening on port %s", PORT)


async def on_shutdown(app: Application):
    runner = app.bot_data.get("health_runner")

    if runner:
        await runner.cleanup()


# =============== MAIN ===============
def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN missing. Set BOT_TOKEN in Render Environment Variables."
        )

    init_db()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(on_startup)
        .post_shutdown(on_shutdown)
        .build()
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("ping", ping))
    application.add_handler(CommandHandler("id", my_id))
    application.add_handler(CommandHandler("referral", referral_command))
    application.add_handler(CommandHandler("admin", admin_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("broadcast", broadcast))
    application.add_handler(CommandHandler("apitest", apitest))
    application.add_handler(CallbackQueryHandler(button_handler))

    logger.info("Starting Telegram bot polling")
    application.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
