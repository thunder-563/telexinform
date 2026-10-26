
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
        [InlineKeyboardButton("🔎 Search Tools", callback_data="search"), InlineKeyboardButton("📱 Number Lookup", callback_data="number_lookup")],
        [InlineKeyboardButton("🛒 Shop / Premium", callback_data="shop"), InlineKeyboardButton("👤 My Account", callback_data="account")],
        [InlineKeyboardButton("👥 Refer & Earn", callback_data="referral"), InlineKeyboardButton("⚙️ Settings", callback_data="settings")],
        [InlineKeyboardButton("🔔 Notifications", callback_data="notifications"), InlineKeyboardButton("🆘 Help & Support", callback_data="support")],
    ]
    if uid in ADMIN_IDS:
        rows.append([InlineKeyboardButton("🛠 Admin Dashboard", callback_data="admin")])
    return InlineKeyboardMarkup(rows)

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
        [InlineKeyboardButton("⬅️ Back", callback_data="home")]
    ])

def payment_methods_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🇮🇳 UPI (GPay/PhonePe)", callback_data="pay_upi"), InlineKeyboardButton("🔵 Paytm", callback_data="pay_paytm")],
        [InlineKeyboardButton("🟢 Tether (USDT)", callback_data="pay_usdt"), InlineKeyboardButton("🔴 TRX", callback_data="pay_trx")],
        [InlineKeyboardButton("⚪️ Litecoin", callback_data="pay_ltc"), InlineKeyboardButton("🟣 Ethereum", callback_data="pay_eth")],
        [InlineKeyboardButton("⬅️ Back", callback_data="shop")]
    ])

def back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]])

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
    
    # Handle payment method clicks (Dummy response for now)
    if data.startswith("pay_"):
        await query.answer("Payment gateway abhi link nahi hua hai. Kripya Admin se contact karein.", show_alert=True)
        return

    await query.answer()

    if data == "home":
        await query.edit_message_text("🏠 **TelexInform Dashboard**", parse_mode="Markdown", reply_markup=home_kb(uid))
        
    elif data == "shop":
        row = user_row(uid)
        if not row: register(uid); row = user_row(uid)
        
        balance_usd = row['balance']
        balance_inr = round(balance_usd * 95)
        
        text = (
            f"👛 **Your balance:** {balance_usd}$ ( {balance_inr} ₹ )\n\n"
            "💎 **Your subscription time:** There is no subscription\n"
            "🚧 **Search depth:** 300\n"
            f"🪙 **Your tokens:** {row['tokens']}/{row['token_capacity']}\n"
            "❤️ **Tokens regeneration:** 0.1 per second\n\n"
            "The cost of subscription. It is bought for a while.\n"
            "0.3$ ( 29 ₹ ) - ⏱ 1 hour\n"
            "1$ ( 95 ₹ ) - 📅 1 day\n"
            "3$ ( 285 ₹ ) - 🍺 1 week\n"
            "5$ ( 476 ₹ ) - 🌙 1 month\n"
            "30$ ( 2855 ₹ ) - 🎄 1 year\n"
            "100$ ( 9516 ₹ ) - 🔥 Forever\n\n"
            "The cost of improvements. They are bought forever.\n"
            "1$ ( 95 ₹ ) - 🚧 Search depth +100\n"
            "1$ ( 95 ₹ ) - 🪙 Tokens limit +10 000\n"
            "1$ ( 95 ₹ ) - ❤️ Token regeneration +0.1"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=shop_kb())

    # Handle insufficient balance when clicking any shop item or "Fill the balance"
    elif data.startswith("buy_") or data.startswith("upg_") or data == "fill_balance":
        await query.edit_message_text(
            "💸 Not enough money! Burn the balance in one of the ways below.",
            parse_mode="Markdown",
            reply_markup=payment_methods_kb()
        )

    elif data == "search":
        await query.edit_message_text(
            "🔎 **Search Tools**\n\n"
            "Select the type of data you want to search for from the sections below:",
            parse_mode="Markdown", reply_markup=search_sections_kb()
        )
    
    # --- SEARCH SECTIONS ---
    elif data == "sec_mail":
        await query.edit_message_text(
            "📧 **Search by mail**\n\n"
            "├ `example@gmail.com` - Search for specific mail\n"
            "├ `example@` - Search without taking domain into account\n"
            "└ `@gmail.com` - Search for certain domains\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    elif data == "sec_name":
        await query.edit_message_text(
            "👤 **Search by name or Nick**\n\n"
            "├ `Petrov`\n"
            "├ `Petrov Maxim`\n"
            "├ `Petrov Sergeevich`\n"
            "├ `Maxim Sergeevich`\n"
            "├ `Petrov Maxim Sergeevich`\n"
            "└ `ShadowPlayer228`\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    elif data == "sec_phone":
        await query.edit_message_text(
            "📱 **Search by phone number**\n\n"
            "├ `+79002206090`\n"
            "├ `79002206090`\n"
            "└ `89002206090`\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    elif data == "sec_pass":
        await query.edit_message_text(
            "🔑 **Password search**\n\n"
            "└ `123qwe`\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    elif data == "sec_car":
        await query.edit_message_text(
            "🚗 **Search by car**\n\n"
            "├ `O999MY777` - Search for cars in the Russian Federation\n"
            "├ `BO4561AX` - Search for cars by the Criminal Code\n"
            "└ `XTA21150053965897` - Search by VIN\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    elif data == "sec_ip":
        await query.edit_message_text(
            "📍 **Search by IP**\n\n"
            "└ `127.0.0.1`\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    elif data == "sec_social":
        await query.edit_message_text(
            "🌐 **Social Media Search**\n\n"
            "✈️ **Telegram**\n"
            "├ `Petrov Ivan` - By name and surname\n"
            "├ `314159265` - By ID account\n"
            "└ `Petivan` - By username\n\n"
            "📘 **Facebook & 🌟 VKontakte & 📸 Instagram**\n"
            "├ `Petrov Ivan` - Search by name and surname\n"
            "└ `314159265` - Search by ID account\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    elif data == "sec_advanced":
        await query.edit_message_text(
            "🔄 **Composite & File Search**\n\n"
            "📁 **Mass search through file:**\n"
            "Encoding UTF-8. One request on each line.\n\n"
            "🔗 **Composite requests formats:**\n"
            "├ `Petrov 79002206090`\n"
            "├ `Maxim Sergeevich 127.0.0.1`\n"
            "├ `Petrov Maxim Sergeevich 02/16/1995`\n"
            "├ `ShadowPlayer228 example@gmail.com`\n"
            "├ `Maxim Sergeevich Moscow`\n"
            "├ `example@gmail.com 123qwe`\n"
            "└ `ShadowPlayer228 16.08.1994`\n\n"
            "You can also search multiple data at once. Indicate each request on a separate line to execute simultaneously.\n\n"
            "*Send your query in chat.*", parse_mode="Markdown", reply_markup=search_back_kb()
        )
    # -----------------------

    elif data == "number_lookup":
        if not AUTHORIZED_API_URL:
            msg = "📱 **Number Lookup**\n\nAPI endpoint is currently not configured by the admin."
        else:
            msg = "📱 **Number Lookup Active**\n\nTo search, please reply with the number."
        await query.edit_message_text(msg, parse_mode="Markdown", reply_markup=back_kb())

    elif data == "account":
        row = user_row(uid)
        if not row: register(uid); row = user_row(uid)
        nickname = f"@{user.username}" if user.username else "---"
        text = (
            "👤 **MY ACCOUNT**\n\n"
            f"🆔 **Telegram ID:** `{uid}`\n"
            f"👤 **Name:** {user.full_name or '---'}\n"
            f"🔗 **Username:** {nickname}\n"
            f"💎 **Subscription:** Free Tier\n"
            f"🪙 **Tokens:** {row['tokens']} / {row['token_capacity']}\n"
            f"❤️ **Token regeneration:** 0.1/sec (Simulated Display)\n"
            f"🚧 **Search depth:** 300\n"
            f"📊 **Search Requests:** {row['searches_count']}\n"
            f"⚙️ **API Requests:** {row['api_requests_count']}\n"
            f"📝 **File Queries:** {row['file_queries_count']}\n"
            f"💵 **Balance:** {row['balance']:.2f} {row['currency']}\n"
            f"💳 **Withdrawal:** {row['withdrawal_balance']:.2f} {row['currency']}\n"
            f"👥 **Referrals:** {referrals(uid)}\n"
            f"🪞 **Mirror users:** 0\n"
            f"🇺🇸 **Language:** {row['language'].upper()}\n"
            f"⌚ **Time zone:** {row['timezone']}\n"
            f"📅 **Registered:** {row['first_seen']}"
        )
        await query.edit_message_text(text, parse_mode="Markdown", reply_markup=back_kb())

    elif data == "userinfo":
        username = f"@{user.username}" if user.username else "---"
        await query.edit_message_text(
            f"🆔 **User Info**\n\nID: `{uid}`\nName: {user.full_name or '---'}\nUsername: {username}",
            parse_mode="Markdown", reply_markup=back_kb()
        )

    elif data == "referral":
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start={uid}"
        await query.edit_message_text(
            f"👥 **Refer & Earn**\n\nShare this link to earn tokens:\n{link}\n\n"
            f"Reward: +{REFERRAL_REWARD} tokens per new user.\nYour Referrals: {referrals(uid)}",
            parse_mode="Markdown", reply_markup=back_kb(), disable_web_page_preview=True
        )

    elif data == "settings":
        row = user_row(uid)
        if not row: register(uid); row = user_row(uid)
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"🌐 Language: {row['language'].upper()}", callback_data="setlang")],
            [InlineKeyboardButton(f"🕒 Time zone: {row['timezone']}", callback_data="settz")],
            [InlineKeyboardButton(f"💱 Currency: {row['currency']}", callback_data="setcur")],
            [InlineKeyboardButton(f"🔔 Notifications: {'ON' if row['notifications_enabled'] else 'OFF'}", callback_data="toggle")],
            [InlineKeyboardButton("♻️ Reset settings", callback_data="reset")],
            [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")],
        ])
        await query.edit_message_text("⚙️ **Settings**\nCustomize your bot experience.", parse_mode="Markdown", reply_markup=keyboard)

    elif data == "setlang":
        await query.edit_message_text("Choose Language:", reply_markup=options([("English", "en"), ("Hindi", "hi"), ("Spanish", "es"), ("Arabic", "ar"), ("French", "fr"), ("Portuguese", "pt")], "lang"))
    elif data == "settz":
        await query.edit_message_text("Choose Timezone:", reply_markup=options([("IST", "IST"), ("UTC", "UTC"), ("London", "Europe/London"), ("Dubai", "Asia/Dubai"), ("New York", "America/New_York"), ("Singapore", "Asia/Singapore")], "tz"))
    elif data == "setcur":
        await query.edit_message_text("Choose Currency:", reply_markup=options([("INR ₹", "INR"), ("USD $", "USD"), ("EUR €", "EUR"), ("GBP £", "GBP"), ("AED", "AED"), ("CAD", "CAD")], "cur"))
    
    elif data.startswith("lang:"):
        update_pref(uid, "language", data.split(":", 1)[1]); query.data = "settings"; await callbacks(update, context)
    elif data.startswith("tz:"):
        update_pref(uid, "timezone", data.split(":", 1)[1]); query.data = "settings"; await callbacks(update, context)
    elif data.startswith("cur:"):
        update_pref(uid, "currency", data.split(":", 1)[1]); query.data = "settings"; await callbacks(update, context)
    elif data == "toggle":
        row = user_row(uid)
        update_pref(uid, "notifications_enabled", 0 if row["notifications_enabled"] else 1)
        query.data = "settings"; await callbacks(update, context)
    elif data == "reset":
        update_pref(uid, "language", "en"); update_pref(uid, "timezone", "UTC"); update_pref(uid, "currency", "INR"); update_pref(uid, "notifications_enabled", 1)
        query.data = "settings"; await callbacks(update, context)

    elif data == "notifications":
        row = user_row(uid)
        history = notification_rows(uid)
        body = "\n\n".join(f"• {item['created_at']}\n{item['message']}" for item in history) if history else "No notifications yet."
        status = "🟢 Enabled" if row["notifications_enabled"] else "🔴 Disabled"
        await query.edit_message_text(f"🔔 **Notifications:** {status}\n\n**History:**\n{body}", parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️ Settings", callback_data="settings")], [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]]))

    elif data == "support":
        await query.edit_message_text(
            f"🆘 **Help & Support**\n\nContact the developer for assistance.\nSupport ID: @{SUPPORT_USERNAME}\n\n"
            "⚠️ Never share passwords, bot tokens, or sensitive API keys.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💬 Contact Support", url=f"https://t.me/{SUPPORT_USERNAME}")], [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]])
        )

    # Admin actions
    elif data in ("admin", "stats", "apistatus", "broadcasthelp"):
        if uid not in ADMIN_IDS:
            await query.edit_message_text("⛔ Admin only.", reply_markup=back_kb())
            return
        if data == "admin": await query.edit_message_text(f"🛠 **Admin Dashboard**", parse_mode="Markdown", reply_markup=admin_kb())
        elif data == "stats": await query.edit_message_text(f"📊 **Statistics**\nRegistered users: {user_count()}", parse_mode="Markdown", reply_markup=admin_kb())
        elif data == "apistatus":
            status_url = "🟢 Yes" if AUTHORIZED_API_URL else "🔴 No"
            status_tok = "🟢 Yes" if AUTHORIZED_API_TOKEN else "🔴 No"
            await query.edit_message_text(f"📡 **API Status (Admin)**\n\nEndpoint Configured: {status_url}\nToken Configured: {status_tok}", parse_mode="Markdown", reply_markup=admin_kb())
        elif data == "broadcasthelp":
            await query.edit_message_text("📣 **Broadcast Help**\n\nUse this command in chat:\n`/broadcast Your announcement`", parse_mode="Markdown", reply_markup=admin_kb())

async def text_handler(update, context):
    """Handles text input. Future logic for searching will go here."""
    await update.effective_message.reply_text(
        "Please select a search type from the Search Tools menu before sending a query, or ensure the API is configured.",
        reply_markup=home_kb(update.effective_user.id)
    )

# ============== HEALTH SERVER (FOR RENDER) ==============
async def health_root(request):
    return web.Response(text="TelexInform bot is online and running.")

async def health_check(request):
    return web.json_response({"ok": True, "service": "telexinform", "timestamp": now()})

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
    if runner: await runner.cleanup()

# ============== START BOT ==============
def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing. Please set it in Render Environment Variables.")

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
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))

    log.info("Starting TelexInform...")
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()

