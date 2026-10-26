import os
import sqlite3
import logging
import json
import aiohttp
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

try:
    ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
except Exception:
    ADMIN_IDS = set()

SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "innocent_boy_69").lstrip("@")

DB_FILE = os.getenv("DB_FILE", "bot_users.db")
PORT = int(os.getenv("PORT", "10000"))

AUTHORIZED_API_URL = os.getenv("AUTHORIZED_API_URL", "").strip()
AUTHORIZED_API_TOKEN = os.getenv("AUTHORIZED_API_TOKEN", "").strip()

REFERRAL_REWARD = 50

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("telexinform")


# ============== DATABASE ==============
def db():
    connection = sqlite3.connect(DB_FILE, timeout=20)
    connection.row_factory = sqlite3.Row
    return connection

def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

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

        existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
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
            if name not in existing_cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")

        conn.commit()

def register(uid, referrer=None):
    with closing(db()) as conn:
        existing = conn.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone()
        if existing:
            return False, None

        valid_referrer = None
        if referrer and referrer != uid and conn.execute("SELECT 1 FROM users WHERE user_id = ?", (referrer,)).fetchone():
            valid_referrer = referrer

        conn.execute("INSERT INTO users (user_id, first_seen, referrer_id) VALUES (?, ?, ?)", (uid, now(), valid_referrer))

        if valid_referrer:
            conn.execute("UPDATE users SET tokens = MIN(token_capacity, tokens + ?) WHERE user_id = ?", (REFERRAL_REWARD, valid_referrer))
            conn.execute("INSERT OR IGNORE INTO referral_rewards (referrer_id, referred_id, reward, created_at) VALUES (?, ?, ?, ?)", (valid_referrer, uid, REFERRAL_REWARD, now()))

        conn.commit()
        return True, valid_referrer

def user_row(uid):
    with closing(db()) as conn:
        return conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()

def user_count():
    with closing(db()) as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]

def user_ids():
    with closing(db()) as conn:
        return [row["user_id"] for row in conn.execute("SELECT user_id FROM users")]

def referrals(uid):
    with closing(db()) as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM referral_rewards WHERE referrer_id = ?", (uid,)).fetchone()["n"]

def update_pref(uid, field, value):
    allowed = {
        "language": {"en", "hi", "es", "ar", "fr", "pt"},
        "timezone": {"IST", "UTC", "Europe/London", "Asia/Dubai", "America/New_York", "Asia/Singapore"},
        "currency": {"INR", "USD", "EUR", "GBP", "AED", "CAD"},
        "notifications_enabled": {0, 1},
    }
    if field not in allowed or value not in allowed[field]:
        return
    with closing(db()) as conn:
        conn.execute(f"UPDATE users SET {field} = ? WHERE user_id = ?", (value, uid))
        conn.commit()

def add_notification(uid, message):
    with closing(db()) as conn:
        conn.execute("INSERT INTO notifications (user_id, message, created_at) VALUES (?, ?, ?)", (uid, message[:1000], now()))
        conn.commit()

def notification_rows(uid):
    with closing(db()) as conn:
        return conn.execute("SELECT message, created_at FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()

# ============== KEYBOARDS ==============
def home_kb(uid):
    rows = [
        [InlineKeyboardButton("🔎 Search Tools", callback_data="search"), InlineKeyboardButton("⚙️ Settings", callback_data="settings")],
        [InlineKeyboardButton("🆘 Help & Support", callback_data="support"), InlineKeyboardButton("🗄 Menu", callback_data="ext_menu")],
    ]
    if uid in ADMIN_IDS:
        rows.append([InlineKeyboardButton("🛠 Admin Dashboard", callback_data="admin")])
    return InlineKeyboardMarkup(rows)

def ext_menu_kb():
    return InlineKeyboardMarkup([
        # Image Left Side Items
        [InlineKeyboardButton("📝 Mass search", callback_data="sec_advanced")],
        [InlineKeyboardButton("❓ Answers to frequent qu...", callback_data="faq")],
        [InlineKeyboardButton("💰 Balance replenishment", callback_data="fill_balance")],
        [InlineKeyboardButton("👥 Referral system", callback_data="referral")],
        [InlineKeyboardButton("🎁 Give a subscription", callback_data="give_sub")],
        # Shifted Items
        [InlineKeyboardButton("📱 Number Lookup", callback_data="number_lookup"), InlineKeyboardButton("🛒 Shop / Premium", callback_data="shop")],
        [InlineKeyboardButton("👤 My Account", callback_data="account"), InlineKeyboardButton("🆔 User Info", callback_data="userinfo")],
        [InlineKeyboardButton("🔔 Notifications", callback_data="notifications")],
        [InlineKeyboardButton("⬅️ Back", callback_data="home")]
    ])

def search_sections_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📧 Search by Mail", callback_data="sec_mail"), InlineKeyboardButton("👤 Search by Name", callback_data="sec_name")],
        [InlineKeyboardButton("📱 Search by Phone", callback_data="sec_phone"), InlineKeyboardButton("🔑 Password Search", callback_data="sec_pass")],
        [InlineKeyboardButton("🚗 Search by Car", callback_data="sec_car"), InlineKeyboardButton("📍 Search by IP", callback_data="sec_ip")],
        [InlineKeyboardButton("🌐 Social Media Search", callback_data="sec_social")],
        [InlineKeyboardButton("🔄 Composite & File Search", callback_data="sec_advanced")],
        [InlineKeyboardButton("⬅️ Back to Main Menu", callback_data="home")]
    ])

def search_back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back to Search Menu", callback_data="search")]])

def shop_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⏱ 1 hour", callback_data="buy_1h"), InlineKeyboardButton("📅 1 day", callback_data="buy_1d"), InlineKeyboardButton("🍺 1 week", callback_data="buy_1w")],
        [InlineKeyboardButton("🌙 1 month", callback_data="buy_1m"), InlineKeyboardButton("🎄 1 year", callback_data="buy_1y"), InlineKeyboardButton("🔥 Forever", callback_data="buy_forever")],
        [InlineKeyboardButton("🚧 Search depth", callback_data="upg_depth"), InlineKeyboardButton("🪙 Tokens limit", callback_data="upg_tokens"), InlineKeyboardButton("❤️ Token regen", callback_data="upg_regen")],
        [InlineKeyboardButton("💳 Fill the balance", callback_data="fill_balance")],
        [InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]
    ])

def payment_methods_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🇮🇳 UPI (GPay/PhonePe)", callback_data="pay_upi"), InlineKeyboardButton("🔵 Paytm", callback_data="pay_paytm")],
        [InlineKeyboardButton("🟢 Tether (USDT)", callback_data="pay_usdt"), InlineKeyboardButton("🔴 TRX", callback_data="pay_trx")],
        [InlineKeyboardButton("⚪️ Litecoin", callback_data="pay_ltc"), InlineKeyboardButton("🟣 Ethereum", callback_data="pay_eth")],
        [InlineKeyboardButton("⬅️ Back", callback_data="shop")]
    ])

def back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]])

def admin_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Statistics", callback_data="stats"), InlineKeyboardButton("📡 API Status", callback_data="apistatus")],
        [InlineKeyboardButton("📣 Broadcast Help", callback_data="broadcasthelp")],
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")],
    ])

def options(items, prefix):
    rows = []
    row = []
    for label, value in items:
        row.append(InlineKeyboardButton(label, callback_data=f"{prefix}:{value}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row: rows.append(row)
    rows.append([InlineKeyboardButton("⬅️ Back to Settings", callback_data="settings")])
    return InlineKeyboardMarkup(rows)

# ============== COMMANDS ==============
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    referrer = None
    if context.args:
        try: referrer = int(context.args[0])
        except ValueError: pass

    is_new, credited = register(user.id, referrer)

    if is_new and credited:
        try: await context.bot.send_message(credited, f"🎉 Referral joined! +{REFERRAL_REWARD} tokens added.")
        except Exception: pass

    await update.effective_message.reply_text(
        f"👋 Welcome to TelexInform, {user.first_name or 'User'}!\n\n"
        "Choose an option below to get started. All data lookups strictly adhere to lawful constraints.",
        reply_markup=home_kb(user.id),
    )

async def help_cmd(update, context):
    await update.effective_message.reply_text(
        "📘 **TelexInform Commands**\n\n"
        "/start — Main menu\n"
        "/help — Help\n"
        "/ping — Test bot\n"
        "/id — Telegram ID\n"
        "/referral — Referral link\n\n"
        "🛠 **Admin Only**\n"
        "/admin — Admin dashboard\n"
        "/stats — Statistics\n"
        "/broadcast [message] — Announcement\n"
        "/apitest — API status\n\n"
        "Tap Help & Support in the menu for assistance.",
        parse_mode="Markdown",
        reply_markup=home_kb(update.effective_user.id),
    )

async def ping(update, context):
    await update.effective_message.reply_text("🏓 Pong! Bot and Health Server are running perfectly.")

async def id_cmd(update, context):
    await update.effective_message.reply_text(f"🆔 Your Telegram ID: `{update.effective_user.id}`", parse_mode="Markdown")

async def referral_cmd(update, context):
    me = await context.bot.get_me()
    uid = update.effective_user.id
    link = f"https://t.me/{me.username}?start={uid}"
    await update.effective_message.reply_text(
        f"👥 **Refer & Earn**\n\nYour unique link:\n{link}\n\n"
        f"Reward: {REFERRAL_REWARD} tokens per new user.\nSuccessful referrals: {referrals(uid)}\n\n"
        "Duplicate and self-referrals are securely blocked.",
        parse_mode="Markdown", reply_markup=back_kb(), disable_web_page_preview=True,
    )

async def admin_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("⛔ Access Denied. Admin only.")
        return
    await update.effective_message.reply_text(f"🛠 **Admin Dashboard**\nManage your bot here.", parse_mode="Markdown", reply_markup=admin_kb())

async def stats_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        return
    await update.effective_message.reply_text(f"📊 **Statistics**\nTotal Registered Users: {user_count()}", parse_mode="Markdown")

async def api_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        return
    status_url = "🟢 Configured" if AUTHORIZED_API_URL else "🔴 Not Configured"
    status_token = "🟢 Configured" if AUTHORIZED_API_TOKEN else "🔴 Not Configured"
    await update.effective_message.reply_text(
        f"📡 **API Configuration Status**\n\nEndpoint: {status_url}\nToken: {status_token}\n\n"
        "Actual integration runs strictly on authorized requests.", parse_mode="Markdown"
    )

async def broadcast_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("⛔ Admin only.")
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: `/broadcast Your message here`", parse_mode="Markdown")
        return
    message = " ".join(context.args)
    sent, failed = 0, 0
    for uid in user_ids():
        row = user_row(uid)
        if row and row["notifications_enabled"]:
            try:
                await context.bot.send_message(uid, f"📢 **Announcement**\n\n{message}", parse_mode="Markdown")
                add_notification(uid, message)
                sent += 1
            except Exception:
                failed += 1
    await update.effective_message.reply_text(f"✅ Broadcast finished.\nSent: {sent}\nSkipped/Failed: {failed}")

# ============== CALLBACK HANDLERS ==============
async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    data = query.data or ""
    uid = user.id
    
    if data.startswith("pay_") or data == "give_sub":
        await query.answer("Payment module pending. Please contact admin.", show_alert=True)
        return
    elif data == "faq":
        await query.answer("FAQ section is under development.", show_alert=True)
        return

    await query.answer()

    if data == "home":
        await query.edit_message_text("🏠 **TelexInform Dashboard**", parse_mode="Markdown", reply_markup=home_kb(uid))
        
    elif data == "ext_menu":
        await query.edit_message_text(
            "🗄 **Menu Options**\n\nChoose an option from the menu below:",
            parse_mode="Markdown", reply_markup=ext_menu_kb()
        )
        
    elif data == "shop":
        row = user_row(uid)
        if not row: register(uid); row = user
