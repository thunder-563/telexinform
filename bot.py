
import os
import sqlite3
import logging
from datetime import datetime, timezone
from contextlib import closing

from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ============== CONFIGURATION ==============
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

SUPPORT_USERNAME = os.getenv(
    "SUPPORT_USERNAME", "innocent_boy_69"
).lstrip("@")

DB_FILE = os.getenv("DB_FILE", "bot_users.db")
PORT = int(os.getenv("PORT", "10000"))

# Optional configuration for an authorized API.
AUTHORIZED_API_URL = os.getenv("AUTHORIZED_API_URL", "").strip()
AUTHORIZED_API_TOKEN = os.getenv("AUTHORIZED_API_TOKEN", "").strip()

REFERRAL_REWARD = 50

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("telexinform")


# ============== DATABASE ==============
def db():
    connection = sqlite3.connect(DB_FILE, timeout=20)
    connection.row_factory = sqlite3.Row
    return connection


def now():
    return datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def init_db():
    with closing(db()) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_seen TEXT NOT NULL,
                referrer_id INTEGER,
                tokens INTEGER NOT NULL DEFAULT 10000,
                token_capacity INTEGER NOT NULL DEFAULT 10000,
                language TEXT NOT NULL DEFAULT 'en',
                timezone TEXT NOT NULL DEFAULT 'UTC',
                currency TEXT NOT NULL DEFAULT 'INR',
                notifications_enabled INTEGER NOT NULL DEFAULT 1,
                searches_count INTEGER NOT NULL DEFAULT 0,
                api_requests_count INTEGER NOT NULL DEFAULT 0,
                file_queries_count INTEGER NOT NULL DEFAULT 0,
                balance REAL NOT NULL DEFAULT 0,
                withdrawal_balance REAL NOT NULL DEFAULT 0
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS referral_rewards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id INTEGER NOT NULL,
                referred_id INTEGER NOT NULL UNIQUE,
                reward INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS request_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        # Add missing columns when upgrading an older database.
        existing = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(users)")
        }

        columns = {
            "referrer_id": "INTEGER",
            "tokens": "INTEGER NOT NULL DEFAULT 10000",
            "token_capacity": "INTEGER NOT NULL DEFAULT 10000",
            "language": "TEXT NOT NULL DEFAULT 'en'",
            "timezone": "TEXT NOT NULL DEFAULT 'UTC'",
            "currency": "TEXT NOT NULL DEFAULT 'INR'",
            "notifications_enabled": "INTEGER NOT NULL DEFAULT 1",
            "searches_count": "INTEGER NOT NULL DEFAULT 0",
            "api_requests_count": "INTEGER NOT NULL DEFAULT 0",
            "file_queries_count": "INTEGER NOT NULL DEFAULT 0",
            "balance": "REAL NOT NULL DEFAULT 0",
            "withdrawal_balance": "REAL NOT NULL DEFAULT 0",
        }

        for name, definition in columns.items():
            if name not in existing:
                conn.execute(
                    f"ALTER TABLE users ADD COLUMN {name} {definition}"
                )

        conn.commit()


def register(uid, referrer=None):
    """Register a new user and award a valid referral once."""
    with closing(db()) as conn:
        existing = conn.execute(
            "SELECT 1 FROM users WHERE user_id = ?",
            (uid,),
        ).fetchone()

        if existing:
            return False, None

        valid_referrer = None

        if (
            referrer
            and referrer != uid
            and conn.execute(
                "SELECT 1 FROM users WHERE user_id = ?",
                (referrer,),
            ).fetchone()
        ):
            valid_referrer = referrer

        conn.execute(
            """
            INSERT INTO users (user_id, first_seen, referrer_id)
            VALUES (?, ?, ?)
            """,
            (uid, now(), valid_referrer),
        )

        if valid_referrer:
            conn.execute(
                """
                UPDATE users
                SET tokens = MIN(token_capacity, tokens + ?)
                WHERE user_id = ?
                """,
                (REFERRAL_REWARD, valid_referrer),
            )

            conn.execute(
                """
                INSERT OR IGNORE INTO referral_rewards
                (referrer_id, referred_id, reward, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (valid_referrer, uid, REFERRAL_REWARD, now()),
            )

        conn.commit()
        return True, valid_referrer


def user_row(uid):
    with closing(db()) as conn:
        return conn.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (uid,),
        ).fetchone()


def user_count():
    with closing(db()) as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM users"
        ).fetchone()["n"]


def user_ids():
    with closing(db()) as conn:
        return [
            row["user_id"]
            for row in conn.execute("SELECT user_id FROM users")
        ]


def referrals(uid):
    with closing(db()) as conn:
        return conn.execute(
            """
            SELECT COUNT(*) AS n FROM referral_rewards
            WHERE referrer_id = ?
            """,
            (uid,),
        ).fetchone()["n"]


def update_pref(uid, field, value):
    allowed = {
        "language": {"en", "hi", "es", "ar", "fr", "pt"},
        "timezone": {
            "IST",
            "UTC",
            "Europe/London",
            "Asia/Dubai",
            "America/New_York",
            "Asia/Singapore",
        },
        "currency": {"INR", "USD", "EUR", "GBP", "AED", "CAD"},
        "notifications_enabled": {0, 1},
    }

    if field not in allowed or value not in allowed[field]:
        return

    with closing(db()) as conn:
        conn.execute(
            f"UPDATE users SET {field} = ? WHERE user_id = ?",
            (value, uid),
        )
        conn.commit()


def add_notification(uid, message):
    with closing(db()) as conn:
        conn.execute(
            """
            INSERT INTO notifications (user_id, message, created_at)
            VALUES (?, ?, ?)
            """,
            (uid, message[:1000], now()),
        )
        conn.commit()


def notification_rows(uid):
    with closing(db()) as conn:
        return conn.execute(
            """
            SELECT message, created_at FROM notifications
            WHERE user_id = ?
            ORDER BY id DESC LIMIT 10
            """,
            (uid,),
        ).fetchall()


# ============== USER MENUS ==============
def home_kb(uid):
    rows = [
        [
            InlineKeyboardButton(
                "🔎 Search Tools", callback_data="search"
            ),
            InlineKeyboardButton(
                "👤 My Account", callback_data="account"
            ),
        ],
        [
            InlineKeyboardButton(
                "👥 Refer & Earn", callback_data="referral"
            ),
            InlineKeyboardButton(
                "⚙️ Settings", callback_data="settings"
            ),
        ],
        [
            InlineKeyboardButton(
                "🔔 Notifications", callback_data="notifications"
            ),
            InlineKeyboardButton(
                "🆔 User Info", callback_data="userinfo"
            ),
        ],
        [
            InlineKeyboardButton(
                "🆘 Help & Support", callback_data="support"
            )
        ],
    ]

    if uid in ADMIN_IDS:
        rows.append([
            InlineKeyboardButton(
                "🛠 Admin Dashboard", callback_data="admin"
            )
        ])
        rows.append([
            InlineKeyboardButton(
                "📡 API Status (Admin)", callback_data="apistatus"
            )
        ])

    return InlineKeyboardMarkup(rows)


def back_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]
    ])


def admin_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Statistics", callback_data="stats")],
        [InlineKeyboardButton("📡 API Status", callback_data="apistatus")],
        [InlineKeyboardButton("📣 Broadcast Help", callback_data="broadcasthelp")],
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")],
    ])


def options(items, prefix):
    rows = []
    row = []

    for label, value in items:
        row.append(
            InlineKeyboardButton(
                label, callback_data=f"{prefix}:{value}"
            )
        )

        if len(row) == 2:
            rows.append(row)
            row = []

    if row:
        rows.append(row)

    rows.append([
        InlineKeyboardButton("⬅️ Back", callback_data="settings")
    ])

    return InlineKeyboardMarkup(rows)


# ============== COMMANDS ==============
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    referrer = None

    if context.args:
        try:
            referrer = int(context.args[0])
        except ValueError:
            pass

    is_new, credited = register(user.id, referrer)

    if is_new and credited:
        try:
            await context.bot.send_message(
                credited,
                f"🎉 Referral joined! +{REFERRAL_REWARD} tokens added.",
            )
        except Exception:
            pass

    await update.effective_message.reply_text(
        f"👋 Welcome to TelexInform, {user.first_name or 'User'}!\n\n"
        "Choose an option below.\n\n"
        "⚠️ Search is a placeholder for lawful, authorized sources only. "
        "This bot does not retrieve private leaked personal records.",
        reply_markup=home_kb(user.id),
    )


async def help_cmd(update, context):
    await update.effective_message.reply_text(
        "📘 TelexInform Commands\n\n"
        "/start — Main menu\n"
        "/help — Help\n"
        "/ping — Test bot\n"
        "/id — Telegram ID\n"
        "/referral — Referral link\n"
        "/admin — Admin dashboard\n"
        "/stats — Admin statistics\n"
        "/broadcast Your message — Admin announcement\n"
        "/apitest — Admin API configuration status\n\n"
        "Tap Help & Support for assistance.",
        reply_markup=home_kb(update.effective_user.id),
    )


async def ping(update, context):
    await update.effective_message.reply_text(
        "🏓 Pong! Bot is running."
    )


async def id_cmd(update, context):
    await update.effective_message.reply_text(
        f"🆔 Telegram ID: {update.effective_user.id}"
    )


async def referral_cmd(update, context):
    await referral_message(
        update.effective_message,
        context,
        update.effective_user.id,
    )


async def referral_message(message, context, uid):
    me = await context.bot.get_me()
    link = f"https://t.me/{me.username}?start={uid}"

    await message.reply_text(
        "👥 Refer & Earn\n\n"
        f"Your link:\n{link}\n\n"
        f"Reward: {REFERRAL_REWARD} tokens per eligible new user.\n"
        f"Successful referrals: {referrals(uid)}\n\n"
        "Self-referrals and duplicate rewards are blocked. "
        "The referrer must already be registered.",
        reply_markup=back_kb(),
        disable_web_page_preview=True,
    )


async def admin_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("⛔ Admin only.")
        return

    await update.effective_message.reply_text(
        f"🛠 Admin Dashboard\nRegistered users: {user_count()}",
        reply_markup=admin_kb(),
    )


async def stats_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("⛔ Admin only.")
        return

    await update.effective_message.reply_text(
        f"📊 Registered users: {user_count()}"
    )


async def api_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("⛔ Admin only.")
        return

    await update.effective_message.reply_text(
        "📡 API Configuration Status\n"
        f"Endpoint configured: {'Yes' if AUTHORIZED_API_URL else 'No'}\n"
        f"Token configured: {'Yes' if AUTHORIZED_API_TOKEN else 'No'}\n\n"
        "This checks configuration only. It does not query private records."
    )


async def broadcast_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("⛔ Admin only.")
        return

    if not context.args:
        await update.effective_message.reply_text(
            "Usage: /broadcast Your announcement"
        )
        return

    message = " ".join(context.args)
    sent = 0
    failed = 0

    for uid in user_ids():
        try:
            row = user_row(uid)

            if row and row["notifications_enabled"]:
                await context.bot.send_message(
                    uid, "📢 Announcement\n\n" + message
                )
                add_notification(uid, message)
                sent += 1
        except Exception:
            failed += 1

    await update.effective_message.reply_text(
        f"Broadcast finished.\nSent: {sent}\nFailed: {failed}"
    )


# ============== ACCOUNT & SETTINGS ==============
async def account(query, user):
    row = user_row(user.id)

    if not row:
        register(user.id)
        row = user_row(user.id)

    nickname = f"@{user.username}" if user.username else "---"

    text = (
        "👤 MY ACCOUNT\n\n"
        f"🆔 ID: {user.id}\n"
        f"👤 Name: {user.full_name or '---'}\n"
        f"👤 Nickname: {nickname}\n"
        "💎 Subscription time: There is no subscription\n"
        f"🪙 Tokens: {row['tokens']} / {row['token_capacity']}\n"
        "❤️ Token regeneration: 0.1 per second (display only)\n"
        "🚧 Search depth: 300 (display only)\n"
        f"📊 Stream of requests: {row['searches_count']}\n"
        f"⚙️ Number of requests for API: {row['api_requests_count']}\n"
        f"📝 Number of queries through files: {row['file_queries_count']}\n"
        f"💵 Balance: {row['balance']:.2f} {row['currency']}\n"
        f"💳 Remedies for withdrawal: "
        f"{row['withdrawal_balance']:.2f} {row['currency']}\n"
        f"👥 Referrals: {referrals(user.id)}\n"
        "🪞 Mirror users: 0\n"
        f"🇺🇸 Language: {row['language']}\n"
        f"⌚ Time zone: {row['timezone']}\n"
        f"📅 The date of registration: {row['first_seen']}"
    )

    await query.edit_message_text(text, reply_markup=back_kb())


async def settings(query, uid):
    row = user_row(uid)

    if not row:
        register(uid)
        row = user_row(uid)

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            f"🌐 Language: {row['language']}", callback_data="setlang"
        )],
        [InlineKeyboardButton(
            f"🕒 Time zone: {row['timezone']}", callback_data="settz"
        )],
        [InlineKeyboardButton(
            f"💱 Currency: {row['currency']}", callback_data="setcur"
        )],
        [InlineKeyboardButton(
            f"🔔 Notifications: "
            f"{'ON' if row['notifications_enabled'] else 'OFF'}",
            callback_data="toggle",
        )],
        [InlineKeyboardButton(
            "♻️ Reset settings", callback_data="reset"
        )],
        [InlineKeyboardButton(
            "⬅️ Main Menu", callback_data="home"
        )],
    ])

    await query.edit_message_text(
        "⚙️ USER SETTINGS\n\n"
        "Choose a preference below.\n\n"
        "Language is saved as a preference; full translation of every "
        "message is not implemented yet. Currency is display-only, "
        "not live exchange-rate conversion.",
        reply_markup=keyboard,
    )


async def support(query):
    await query.edit_message_text(
        f"🆘 Help & Support\n\n"
        f"Contact @{SUPPORT_USERNAME}\n\n"
        "Never send passwords, bot tokens, or sensitive personal data.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "💬 Contact Support",
                url=f"https://t.me/{SUPPORT_USERNAME}",
            )],
            [InlineKeyboardButton(
                "⬅️ Main Menu", callback_data="home"
            )],
        ]),
    )


# ============== BUTTON HANDLER ==============
async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    user = query.from_user
    data = query.data or ""

    if data == "home":
        await query.edit_message_text(
            "🏠 TelexInform Main Menu",
            reply_markup=home_kb(user.id),
        )

    elif data == "search":
        await query.edit_message_text(
            "🔎 Search Tools\n\n"
            "No search API is enabled in this build. Only connect a "
            "lawful, authorized data source. Private leaked personal-record "
            "lookup is not provided.",
            reply_markup=back_kb(),
        )

    elif data == "account":
        await account(query, user)

    elif data == "userinfo":
        username = f"@{user.username}" if user.username else "---"
        await query.edit_message_text(
            f"🆔 User Info\n\n"
            f"ID: {user.id}\n"
            f"Name: {user.full_name or '---'}\n"
            f"Username: {username}",
            reply_markup=back_kb(),
        )

    elif data == "referral":
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start={user.id}"

        await query.edit_message_text(
            "👥 Refer & Earn\n\n"
            f"Your link:\n{link}\n\n"
            f"Reward: +{REFERRAL_REWARD} tokens per eligible new user.\n"
            f"Successful referrals: {referrals(user.id)}",
            reply_markup=back_kb(),
            disable_web_page_preview=True,
        )

    elif data == "settings":
        await settings(query, user.id)

    elif data == "setlang":
        await query.edit_message_text(
            "Choose language:",
            reply_markup=options([
                ("English", "en"),
                ("Hindi", "hi"),
                ("Spanish", "es"),
                ("Arabic", "ar"),
                ("French", "fr"),
                ("Portuguese", "pt"),
            ], "lang"),
        )

    elif data == "settz":
        await query.edit_message_text(
            "Choose time zone:",
            reply_markup=options([
                ("IST", "IST"),
                ("UTC", "UTC"),
                ("London", "Europe/London"),
                ("Dubai", "Asia/Dubai"),
                ("New York", "America/New_York"),
                ("Singapore", "Asia/Singapore"),
            ], "tz"),
        )

    elif data == "setcur":
        await query.edit_message_text(
            "Choose currency:",
            reply_markup=options([
                ("INR ₹", "INR"),
                ("USD $", "USD"),
                ("EUR €", "EUR"),
                ("GBP £", "GBP"),
                ("AED", "AED"),
                ("CAD", "CAD"),
            ], "cur"),
        )

    elif data.startswith("lang:"):
        update_pref(user.id, "language", data.split(":", 1)[1])
        await settings(query, user.id)

    elif data.startswith("tz:"):
        update_pref(user.id, "timezone", data.split(":", 1)[1])
        await settings(query, user.id)

    elif data.startswith("cur:"):
        update_pref(user.id, "currency", data.split(":", 1)[1])
        await settings(query, user.id)

    elif data == "toggle":
        row = user_row(user.id)
        new_value = 0 if row["notifications_enabled"] else 1
        update_pref(user.id, "notifications_enabled", new_value)
        await settings(query, user.id)

    elif data == "reset":
        update_pref(user.id, "language", "en")
        update_pref(user.id, "timezone", "UTC")
        update_pref(user.id, "currency", "INR")
        update_pref(user.id, "notifications_enabled", 1)
        await settings(query, user.id)

    elif data == "notifications":
        row = user_row(user.id)
        history = notification_rows(user.id)

        body = (
            "\n\n".join(
                f"• {item['created_at']}\n{item['message']}"
                for item in history
            )
            if history
            else "No notification history yet."
        )

        status = (
            "Enabled" if row["notifications_enabled"] else "Disabled"
        )

        await query.edit_message_text(
            f"🔔 Notifications: {status}\n\nRecent history:\n{body}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(
                    "⚙️ Settings", callback_data="settings"
                )],
                [InlineKeyboardButton(
                    "⬅️ Main Menu", callback_data="home"
                )],
            ]),
        )

    elif data == "support":
        await support(query)

    elif data in ("admin", "stats", "apistatus", "broadcasthelp"):
        if user.id not in ADMIN_IDS:
            await query.edit_message_text(
                "⛔ Admin only.",
                reply_markup=back_kb(),
            )
            return

        if data == "admin":
            await query.edit_message_text(
                f"🛠 Admin Dashboard\nRegistered users: {user_count()}",
                reply_markup=admin_kb(),
            )

        elif data == "stats":
            await query.edit_message_text(
                f"📊 Registered users: {user_count()}",
                reply_markup=admin_kb(),
            )

        elif data == "apistatus":
            await query.edit_message_text(
                "📡 API Status (Admin)\n\n"
                f"Endpoint configured: "
                f"{'Yes' if AUTHORIZED_API_URL else 'No'}\n"
                f"Token configured: "
                f"{'Yes' if AUTHORIZED_API_TOKEN else 'No'}\n\n"
                "This checks configuration only.",
                reply_markup=admin_kb(),
            )

        elif data == "broadcasthelp":
            await query.edit_message_text(
                "📣 Broadcast\n\n"
                "Use command:\n/broadcast Your announcement",
                reply_markup=admin_kb(),
            )


async def text_handler(update, context):
    await update.effective_message.reply_text(
        "Please use the menu buttons. Search is limited to lawful, "
        "authorized sources.",
        reply_markup=home_kb(update.effective_user.id),
    )


# ============== RENDER HEALTH SERVER ==============
async def health_root(request):
    return web.Response(text="TelexInform bot is running.")


async def health_check(request):
    return web.json_response({
        "ok": True,
        "service": "telexinform",
    })


async def post_init(application):
    web_app = web.Application()
    web_app.router.add_get("/", health_root)
    web_app.router.add_get("/health", health_check)

    runner = web.AppRunner(web_app)
    await runner.setup()

    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    application.bot_data["health_runner"] = runner
    log.info("Health server started on port %s", PORT)


async def post_shutdown(application):
    runner = application.bot_data.get("health_runner")
    if runner:
        await runner.cleanup()


# ============== START BOT ==============
def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN missing. Set it in environment variables."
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
    application.add_handler(CommandHandler("help", help_cmd))
    application.add_handler(CommandHandler("ping", ping))
    application.add_handler(CommandHandler("id", id_cmd))
    application.add_handler(CommandHandler("referral", referral_cmd))
    application.add_handler(CommandHandler("admin", admin_cmd))
    application.add_handler(CommandHandler("stats", stats_cmd))
    application.add_handler(CommandHandler("broadcast", broadcast_cmd))
    application.add_handler(CommandHandler("apitest", api_cmd))

    application.add_handler(CallbackQueryHandler(callbacks))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler)
    )

    log.info("Starting TelexInform...")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
