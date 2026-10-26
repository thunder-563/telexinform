
import os
import sqlite3
import logging
from datetime import datetime, timezone
from contextlib import closing

from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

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
API_URL = os.getenv("AUTHORIZED_API_URL", "").strip()
API_TOKEN = os.getenv("AUTHORIZED_API_TOKEN", "").strip()
REFERRAL_REWARD = 50

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("telexinform")


def db():
    parent = os.path.dirname(os.path.abspath(DB_FILE))
    os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(DB_FILE, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def now():
    return datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def init_db():
    with closing(db()) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users(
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
            CREATE TABLE IF NOT EXISTS referral_rewards(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id INTEGER NOT NULL,
                referred_id INTEGER NOT NULL UNIQUE,
                reward INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS notifications(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS request_logs(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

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
    with closing(db()) as conn:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE user_id = ?", (uid,)
        ).fetchone()
        if exists:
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
            INSERT INTO users(user_id, first_seen, referrer_id)
            VALUES(?, ?, ?)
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
                VALUES(?, ?, ?, ?)
                """,
                (valid_referrer, uid, REFERRAL_REWARD, now()),
            )

        conn.commit()
        return True, valid_referrer


def user_row(uid):
    with closing(db()) as conn:
        return conn.execute(
            "SELECT * FROM users WHERE user_id = ?", (uid,)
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
            SELECT COUNT(*) AS n
            FROM referral_rewards
            WHERE referrer_id = ?
            """,
            (uid,),
        ).fetchone()["n"]


def update_pref(uid, field, value):
    allowed = {
        "language": {"en", "hi", "es", "ar", "fr", "pt"},
        "timezone": {
            "IST", "UTC", "Europe/London", "Asia/Dubai",
            "America/New_York", "Asia/Singapore",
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
            INSERT INTO notifications(user_id, message, created_at)
            VALUES(?, ?, ?)
            """,
            (uid, message[:1000], now()),
        )
        conn.commit()


def notification_rows(uid):
    with closing(db()) as conn:
        return conn.execute(
            """
            SELECT message, created_at
            FROM notifications
            WHERE user_id = ?
            ORDER BY id DESC LIMIT 10
            """,
            (uid,),
        ).fetchall()


def home_kb(uid):
    rows = [
        [
            InlineKeyboardButton("🔎 Search Tools", callback_data="search"),
            InlineKeyboardButton("👤 My Account", callback_data="account"),
        ],
        [
            InlineKeyboardButton("👥 Refer & Earn", callback_data="referral"),
            InlineKeyboardButton("⚙️ Settings", callback_data="settings"),
        ],
        [
            InlineKeyboardButton("🔔 Notifications", callback_data="notifications"),
            InlineKeyboardButton("🆔 User Info", callback_data="userinfo"),
        ],
        [
            InlineKeyboardButton("🆘 Help & Support", callback_data="support")
        ],
    ]
    if uid in ADMIN_IDS:
        rows.extend([
            [
                InlineKeyboardButton(
                    "🛠 Admin Dashboard", callback_data="admin"
                )
            ],
            [
                InlineKeyboardButton(
                    "📡 API Status (Admin)", callback_data="apistatus"
                )
            ],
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
        [InlineKeyboardButton("📣 Broadcast help", callback_data="broadcasthelp")],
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


async def safe_edit(query, text, reply_markup=None, **kwargs):
    try:
        await query.edit_message_text(
            text, reply_markup=reply_markup, **kwargs
        )
    except BadRequest as exc:
        if "Message is not modified" not in str(exc):
            log.warning("Callback message edit failed: %s", exc)
            try:
                await query.message.reply_text(
                    text, reply_markup=reply_markup, **kwargs
                )
            except TelegramError:
                pass
    except TelegramError as exc:
        log.warning("Telegram callback edit failed: %s", exc)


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
        except TelegramError:
            pass

    await update.effective_message.reply_text(
        f"👋 Welcome to TelexInform, {user.first_name or 'User'}!\n\n"
        "Choose an option below.\n\n"
        "⚠️ Search is a placeholder for lawful, authorized sources only; "
        "this bot does not retrieve private leaked records.",
        reply_markup=home_kb(user.id),
    )


async def help_cmd(update, context):
    await update.effective_message.reply_text(
        "📘 Commands\n"
        "/start — Main menu\n"
        "/help — Help\n"
        "/ping — Test bot\n"
        "/id — Telegram ID\n"
        "/referral — Referral link\n"
        "/admin, /stats, /broadcast, /apitest — Admin only\n\n"
        "Tap Help & Support for assistance.",
        reply_markup=home_kb(update.effective_user.id),
    )


async def ping(update, context):
    await update.effective_message.reply_text("🏓 Pong! Bot is running.")


async def id_cmd(update, context):
    await update.effective_message.reply_text(
        f"🆔 Telegram ID: {update.effective_user.id}"
    )


async def referral_cmd(update, context):
    await referral_message(
        update.effective_message, context, update.effective_user.id
    )


async def referral_message(message, context, uid):
    me = await context.bot.get_me()
    link = f"https://t.me/{me.username}?start={uid}"
    await message.reply_text(
        f"👥 Refer & Earn\n\nYour link:\n{link}\n\n"
        f"Reward: {REFERRAL_REWARD} tokens per eligible new user.\n"
        f"Successful referrals: {referrals(uid)}\n\n"
        "Self-referrals and duplicate rewards are blocked; "
        "the referrer must already be registered.",
        reply_markup=back_kb(),
        disable_web_page_preview=True,
    )


async def admin_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        return await update.effective_message.reply_text("⛔ Admin only.")

    await update.effective_message.reply_text(
        f"🛠 Admin Dashboard\nRegistered users: {user_count()}",
        reply_markup=admin_kb(),
    )


async def stats_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        return await update.effective_message.reply_text("⛔ Admin only.")
    await update.effective_message.reply_text(
        f"📊 Registered users: {user_count()}"
    )


async def api_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        return await update.effective_message.reply_text("⛔ Admin only.")

    await update.effective_message.reply_text(
        "📡 API config\n"
        f"Endpoint configured: {'Yes' if API_URL else 'No'}\n"
        f"Token configured: {'Yes' if API_TOKEN else 'No'}\n"
        "Configuration only; no private leaked data is queried."
    )


async def broadcast_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        return await update.effective_message.reply_text("⛔ Admin only.")

    if not context.args:
        return await update.effective_message.reply_text(
            "Usage: /broadcast Your announcement"
        )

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
        except TelegramError:
            failed += 1

    await update.effective_message.reply_text(
        f"Broadcast finished.\nSent: {sent}\nFailed: {failed}"
    )


async def account(query, user):
    row = user_row(user.id)
    if not row:
        register(user.id)
        row = user_row(user.id)

    if not row:
        return await safe_edit(
            query, "Could not load your account. Please try again.",
            reply_markup=back_kb(),
        )

    name = user.full_name or "---"
    nickname = f"@{user.username}" if user.username else "---"

    await safe_edit(
        query,
        "👤 MY ACCOUNT\n\n"
        f"🆔 ID: {user.id}\n"
        f"👤 Name: {name}\n"
        f"👤 Nickname: {nickname}\n"
        "💎 Subscription time: There is no subscription\n"
        f"🪙 Tokens: {row['tokens']} / {row['token_capacity']}\n"
        "❤️ Token regeneration: 0.1 per second (display only)\n"
        "🚧 Search depth: 300 (display only)\n"
        f"📊 Stream of requests: {row['searches_count']}\n"
        f"⚙️ Number of requests for API: {row['api_requests_count']}\n"
        f"📝 Number of queries through files: {row['file_queries_count']}\n"
        f"💵 Balance: {row['balance']:.2f} {row['currency']}\n"
        f"💳 Remedies for withdrawal: {row['withdrawal_balance']:.2f} "
        f"{row['currency']}\n"
        f"👥 Referrals: {referrals(user.id)}\n"
        "🪞 Mirror users: 0\n"
        f"🇺🇸 Language: {row['language']}\n"
        f"⌚ Time zone: {row['timezone']}\n"
        f"📅 The date of registration: {row['first_seen']}",
        reply_markup=back_kb(),
    )


async def settings(query, uid):
    row = user_row(uid)
    if not row:
        register(uid)
        row = user_row(uid)

    if not row:
        return await safe_edit(
            query, "Could not load settings. Please try again.",
            reply_markup=back_kb(),
        )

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
        [InlineKeyboardButton("♻️ Reset settings", callback_data="reset")],
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")],
    ])

    await safe_edit(
        query,
        "⚙️ USER SETTINGS\n\nChoose a preference below.\n"
        "Language is saved as a preference; complete translation of all "
        "bot messages is not wired in yet. Currency is display-only, "
        "not live FX conversion.",
        reply_markup=keyboard,
    )


async def support(query):
    if SUPPORT_USERNAME:
        text = (
            f"🆘 Help & Support\n\nContact @{SUPPORT_USERNAME}\n"
            "Never send passwords, bot tokens, or sensitive personal data."
        )
        rows = [[InlineKeyboardButton(
            "💬 Contact Support",
            url=f"https://t.me/{SUPPORT_USERNAME}",
        )]]
    else:
        text = (
            "🆘 Help & Support\n\nSupport contact is not configured yet.\n"
            "Never send passwords, bot tokens, or sensitive personal data."
        )
        rows = []

    rows.append([
        InlineKeyboardButton("⬅️ Main Menu", callback_data="home")
    ])
    await safe_edit(
        query, text, reply_markup=InlineKeyboardMarkup(rows)
    )


async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    try:
        await query.answer()
    except TelegramError:
        pass

    user = query.from_user
    data = query.data or ""

    if user_row(user.id) is None:
        register(user.id)

    if data == "home":
        await safe_edit(
            query, "🏠 TelexInform Main Menu",
            reply_markup=home_kb(user.id),
        )

    elif data == "search":
        await safe_edit(
            query,
            "🔎 Search Tools\n\n"
            "No search API is enabled in this build. Add only a lawful, "
            "authorized data source. Private leaked personal-record "
            "lookup is not provided.",
            reply_markup=back_kb(),
        )

    elif data == "account":
        await account(query, user)

    elif data == "userinfo":
        await safe_edit(
            query,
            f"🆔 User Info\n\nID: {user.id}\n"
            f"Name: {user.full_name or '---'}\n"
            f"Username: @{user.username if user.username else '---'}",
            reply_markup=back_kb(),
        )

    elif data == "referral":
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start={user.id}"
        await safe_edit(
            query,
            f"👥 Refer & Earn\n\n{link}\n"
            f"Reward: +{REFERRAL_REWARD} tokens per eligible new user.\n"
            f"Successful referrals: {referrals(user.id)}",
            reply_markup=back_kb(),
            disable_web_page_preview=True,
        )

    elif data == "settings":
        await settings(query, user.id)

    elif data == "setlang":
        await safe_edit(
            query,
            "Choose language:",
            reply_markup=options([
                ("English", "en"), ("Hindi", "hi"),
                ("Spanish", "es"), ("Arabic", "ar"),
                ("French", "fr"), ("Portuguese", "pt"),
            ], "lang"),
        )

    elif data == "settz":
        await safe_edit(
            query,
            "Choose time zone:",
            reply_markup=options([
                ("IST", "IST"), ("UTC", "UTC"),
                ("London", "Europe/London"),
                ("Dubai", "Asia/Dubai"),
                ("New York", "America/New_York"),
                ("Singapore", "Asia/Singapore"),
            ], "tz"),
        )

    elif data == "setcur":
        await safe_edit(
            query,
            "Choose currency:",
            reply_markup=options([
                ("INR ₹", "INR"), ("USD $", "USD"),
                ("EUR €", "EUR"), ("GBP £", "GBP"),
                ("AED", "AED"), ("CAD", "CAD"),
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
        if row:
            update_pref(
                user.id,
                "notifications_enabled",
                0 if row["notifications_enabled"] else 1,
            )
        await settings(query, user.id)

    elif data == "reset":
        for field, value in [
            ("language", "en"),
            ("timezone", "UTC"),
            ("currency", "INR"),
            ("notifications_enabled", 1),
        ]:
            update_pref(user.id, field, value)
        await settings(query, user.id)

    elif data == "notifications":
        row = user_row(user.id)
        if not row:
            register(user.id)
            row = user_row(user.id)

        if not row:
            return await safe_edit(
                query, "Could not load notifications.",
                reply_markup=back_kb(),
            )

        history = notification_rows(user.id)
        body = (
            "\n\n".join(
                f"• {item['created_at']}\n{item['message']}"
                for item in history
            )
            if history else "No notification history yet."
        )

        await safe_edit(
            query,
            f"🔔 Notifications: "
            f"{'Enabled' if row['notifications_enabled'] else 'Disabled'}"
            f"\n\nRecent history:\n{body}",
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
            await safe_edit(
                query, "⛔ Admin only.", reply_markup=back_kb()
            )
        elif data == "admin":
            await safe_edit(
                query,
                f"🛠 Admin Dashboard\nRegistered users: {user_count()}",
                reply_markup=admin_kb(),
            )
        elif data == "stats":
            await safe_edit(
                query,
                f"📊 Registered users: {user_count()}",
                reply_markup=admin_kb(),
            )
        elif data == "apistatus":
            await safe_edit(
                query,
                "📡 API Status (Admin)\n"
                f"Endpoint configured: {'Yes' if API_URL else 'No'}\n"
                f"Token configured: {'Yes' if API_TOKEN else 'No'}\n"
                "This only checks configuration.",
                reply_markup=admin_kb(),
            )
        else:
            await safe_edit(
                query,
                "Use command:\n/broadcast Your announcement",
                reply_markup=admin_kb(),
            )


async def text_handler(update, context):
    await update.effective_message.reply_text(
        "Please use the menu buttons. Search is limited to lawful, "
        "authorized sources.",
        reply_markup=home_kb(update.effective_user.id),
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.error("Unhandled bot error", exc_info=context.error)


async def health_root(request):
    return web.Response(text="TelexInform bot is running.")


async def health_check(request):
    return web.json_response({"ok": True, "service": "telexinform"})


async def post_init(app):
    webapp = web.Application()
    webapp.router.add_get("/", health_root)
    webapp.router.add_get("/health", health_check)

    runner = web.AppRunner(webapp)
    await runner.setup()

    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    app.bot_data["health_runner"] = runner


async def post_shutdown(app):
    runner = app.bot_data.get("health_runner")
    if runner:
        await runner.cleanup()


def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN missing. Set it in environment variables."
        )

    init_db()

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("ping", ping))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("referral", referral_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("broadcast", broadcast_cmd))
    app.add_handler(CommandHandler("apitest", api_cmd))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler)
    )
    app.add_error_handler(error_handler)

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
