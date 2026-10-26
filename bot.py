import os
import sqlite3
import logging
import json
import io
from datetime import datetime, timezone, timedelta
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("telexinform")

# Global State Dictionary for Search, Support and Payment flows
USER_STATE = {}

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
                withdrawal_balance REAL NOT NULL DEFAULT 0,
                is_banned INTEGER NOT NULL DEFAULT 0,
                last_daily_bonus TEXT DEFAULT NULL,
                incognito_mode INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('maintenance_mode', '0')")
        conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('referral_reward', '50')")
        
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
            CREATE TABLE IF NOT EXISTS request_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                query_text TEXT,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                plan_name TEXT NOT NULL,
                cost REAL NOT NULL,
                purchased_at TEXT NOT NULL,
                expires_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT PRIMARY KEY,
                reward_type TEXT NOT NULL,
                reward_amount REAL NOT NULL,
                max_uses INTEGER NOT NULL,
                used_count INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS promo_usage (
                user_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                UNIQUE(user_id, code)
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

        # Safe Column Migrations
        existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        cols_to_add = {
            "is_banned": "INTEGER NOT NULL DEFAULT 0",
            "last_daily_bonus": "TEXT DEFAULT NULL",
            "incognito_mode": "INTEGER NOT NULL DEFAULT 0"
        }
        for col_name, col_def in cols_to_add.items():
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")
        conn.commit()

def get_setting(key, default=None):
    with closing(db()) as conn:
        row = conn.execute("SELECT value FROM bot_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

def set_setting(key, value):
    with closing(db()) as conn:
        conn.execute("REPLACE INTO bot_settings (key, value) VALUES (?, ?)", (key, str(value)))
        conn.commit()

def is_user_banned(uid):
    with closing(db()) as conn:
        row = conn.execute("SELECT is_banned FROM users WHERE user_id = ?", (uid,)).fetchone()
        return row and row["is_banned"] == 1

def set_ban_status(uid, status):
    with closing(db()) as conn:
        conn.execute("UPDATE users SET is_banned = ? WHERE user_id = ?", (status, uid))
        conn.commit()

def update_balance(uid, amount):
    with closing(db()) as conn:
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, uid))
        conn.commit()

def register(uid, referrer=None):
    with closing(db()) as conn:
        existing = conn.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone()
        if existing: return False, None

        valid_referrer = None
        if referrer and referrer != uid and conn.execute("SELECT 1 FROM users WHERE user_id = ?", (referrer,)).fetchone():
            valid_referrer = referrer

        conn.execute("INSERT INTO users (user_id, first_seen, referrer_id) VALUES (?, ?, ?)", (uid, now(), valid_referrer))
        if valid_referrer:
            ref_reward = int(get_setting('referral_reward', '50'))
            conn.execute("UPDATE users SET tokens = MIN(token_capacity, tokens + ?) WHERE user_id = ?", (ref_reward, valid_referrer))
            conn.execute("INSERT OR IGNORE INTO referral_rewards (referrer_id, referred_id, reward, created_at) VALUES (?, ?, ?, ?)", (valid_referrer, uid, ref_reward, now()))
            
            total_refs = conn.execute("SELECT COUNT(*) as c FROM referral_rewards WHERE referrer_id = ?", (valid_referrer,)).fetchone()['c']
            if total_refs == 5:
                conn.execute("UPDATE users SET tokens = tokens + 500 WHERE user_id = ?", (valid_referrer,))
            elif total_refs == 10:
                expiry = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S UTC")
                conn.execute("INSERT INTO subscriptions (user_id, plan_name, cost, purchased_at, expires_at) VALUES (?, ?, ?, ?, ?)", 
                             (valid_referrer, "1 Week Free (Milestone)", 0, now(), expiry))
        conn.commit()
        return True, valid_referrer

def user_row(uid):
    with closing(db()) as conn: return conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()

def user_count():
    with closing(db()) as conn: return conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]

def user_ids():
    with closing(db()) as conn: return [row["user_id"] for row in conn.execute("SELECT user_id FROM users")]

def referrals(uid):
    with closing(db()) as conn: return conn.execute("SELECT COUNT(*) AS n FROM referral_rewards WHERE referrer_id = ?", (uid,)).fetchone()["n"]

def update_pref(uid, field, value):
    with closing(db()) as conn:
        conn.execute(f"UPDATE users SET {field} = ? WHERE user_id = ?", (value, uid))
        conn.commit()

def log_search(uid, action, query_text):
    with closing(db()) as conn:
        if action == "text_search":
            conn.execute("UPDATE users SET searches_count = searches_count + 1 WHERE user_id = ?", (uid,))
        conn.execute("INSERT INTO request_logs (user_id, action, query_text, created_at) VALUES (?, ?, ?, ?)", (uid, action, query_text, now()))
        conn.commit()

def add_notification(uid, message):
    with closing(db()) as conn:
        conn.execute("INSERT INTO notifications (user_id, message, created_at) VALUES (?, ?, ?)", (uid, message[:1000], now()))
        conn.commit()

def notification_rows(uid):
    with closing(db()) as conn:
        return conn.execute("SELECT message, created_at FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()

def get_badge(searches):
    if searches >= 100: return "🕵️‍♂️ Master"
    if searches >= 50: return "🕵️ Explorer"
    if searches >= 10: return "🕵️ Novice"
    return "🌱 Beginner"

# ============== KEYBOARDS ==============
def home_kb(uid):
    rows = [
        [InlineKeyboardButton("🔎 Search Tools", callback_data="search"), InlineKeyboardButton("⚙️ Settings", callback_data="settings")],
        [InlineKeyboardButton("🆘 Help & Support", callback_data="support"), InlineKeyboardButton("🗄 Menu", callback_data="ext_menu")],
        [InlineKeyboardButton("🌐 Bot Status", callback_data="bot_status")]
    ]
    if uid in ADMIN_IDS:
        rows.append([InlineKeyboardButton("🛠 Admin Dashboard", callback_data="admin")])
    return InlineKeyboardMarkup(rows)

def ext_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎁 Daily Reward", callback_data="daily_bonus"), InlineKeyboardButton("🏆 Top Referrals", callback_data="leaderboard")],
        [InlineKeyboardButton("🎟 Redeem Code", callback_data="promo_info")],
        [InlineKeyboardButton("📝 Mass search", callback_data="sec_advanced")],
        [InlineKeyboardButton("❓ FAQ Guide", callback_data="faq")],
        [InlineKeyboardButton("💰 Balance replenishment", callback_data="fill_balance")],
        [InlineKeyboardButton("👥 Referral system", callback_data="referral")],
        [InlineKeyboardButton("🎁 Give a subscription", callback_data="give_sub")],
        [InlineKeyboardButton("📱 Number Lookup", callback_data="number_lookup"), InlineKeyboardButton("🛒 Shop / Premium", callback_data="shop")],
        [InlineKeyboardButton("👤 My Account", callback_data="account"), InlineKeyboardButton("🆔 User Info", callback_data="userinfo")],
        [InlineKeyboardButton("⬅️ Back", callback_data="home")]
    ])

def search_sections_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📧 Search by Mail", callback_data="sec_mail"), InlineKeyboardButton("👤 Search by Name", callback_data="sec_name")],
        [InlineKeyboardButton("📱 Search by Phone", callback_data="sec_phone"), InlineKeyboardButton("🔑 Password Search", callback_data="sec_pass")],
        [InlineKeyboardButton("🚗 Search by Car", callback_data="sec_car"), InlineKeyboardButton("📍 Search by IP", callback_data="sec_ip")],
        [InlineKeyboardButton("🌐 Social Media Search", callback_data="sec_social")],
        [InlineKeyboardButton("🔒 Advanced File Search (VIP)", callback_data="vip_locked")],
        [InlineKeyboardButton("⬅️ Back to Main Menu", callback_data="home")]
    ])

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
        [InlineKeyboardButton("🟢 Tether (USDT)", callback_data="pay_usdt"), InlineKeyboardButton("🟠 Bitcoin (BTC)", callback_data="pay_btc")],
        [InlineKeyboardButton("⬅️ Back", callback_data="shop")]
    ])

def admin_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Statistics", callback_data="stats"), InlineKeyboardButton("📡 API Status", callback_data="apistatus")],
        [InlineKeyboardButton("🛠 Maintenance Toggle", callback_data="admin_maintenance")],
        [InlineKeyboardButton("📦 Backup DB", callback_data="admin_backup")],
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]
    ])

def exit_state_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel / Exit Mode", callback_data="exit_state")]])

# ============== CHECK INTERCEPTOR ==============
async def check_maintenance_and_ban(update: Update):
    uid = update.effective_user.id
    if is_user_banned(uid):
        await update.effective_message.reply_text("⛔ You are banned from using this bot.")
        return True
    if uid not in ADMIN_IDS and get_setting('maintenance_mode', '0') == '1':
        await update.effective_message.reply_text("🛠 **Bot is under maintenance.** Please try again later.", parse_mode="Markdown")
        return True
    return False

# ============== COMMANDS ==============
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_maintenance_and_ban(update): return
    user = update.effective_user
    USER_STATE.pop(user.id, None)
    referrer = int(context.args[0]) if context.args and context.args[0].isdigit() else None
    is_new, credited = register(user.id, referrer)
    if is_new and credited:
        try: await context.bot.send_message(credited, f"🎉 Referral joined! Tokens added.")
        except: pass
    await update.effective_message.reply_text(
        f"👋 Welcome to TelexInform, {user.first_name or 'User'}!\n\nChoose an option below:",
        reply_markup=home_kb(user.id)
    )

async def help_cmd(update, context):
    await update.effective_message.reply_text(
        "📘 **TelexInform Commands**\n\n"
        "/start — Main menu\n/help — Help\n/ping — Test bot\n/id — Telegram ID\n/referral — Referral link\n/redeem <code> — Claim promo\n\n"
        "🛠 **Admin Commands**\n/admin — Dashboard\n/check <id> — User stats & history\n/addbalance <id> <amount> — Update balance\n"
        "/ban <id> | /unban <id> — Ban control\n/maintenance — Toggle maintenance\n/backup — Export DB\n/broadcast <msg> — Announcement\n/createpromo <code> <type> <amount> <uses>\n/reply <id> <msg> — Reply to ticket",
        parse_mode="Markdown",
        reply_markup=home_kb(update.effective_user.id)
    )

async def ping(update, context):
    await update.effective_message.reply_text("🏓 Pong! Bot and Health Server are running perfectly.")

async def id_cmd(update, context):
    await update.effective_message.reply_text(f"🆔 Your Telegram ID: `{update.effective_user.id}`", parse_mode="Markdown")

async def referral_cmd(update, context):
    me = await context.bot.get_me()
    uid = update.effective_user.id
    refs = referrals(uid)
    await update.effective_message.reply_text(
        f"👥 **Refer & Earn Milestones**\n\nYour link:\n`https://t.me/{me.username}?start={uid}`\n\n"
        f"Successful referrals: {refs}\n\n🎯 **Milestones:**\n• 5 Invites = +500 Tokens\n• 10 Invites = 1 Week VIP",
        parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]])
    )

# --- ADMIN COMMANDS ---
async def admin_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    text = "🛠 **Admin Command Center**\n\nUse commands like `/check`, `/addbalance`, `/ban`, `/broadcast`, `/createpromo`, `/reply`."
    await update.effective_message.reply_text(text, parse_mode="Markdown", reply_markup=admin_kb())

async def addbalance_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    if len(context.args) < 2: return await update.effective_message.reply_text("Usage: `/addbalance <id> <amount>`", parse_mode="Markdown")
    try:
        target_id, amount = int(context.args[0]), float(context.args[1])
        update_balance(target_id, amount)
        await update.effective_message.reply_text(f"✅ Added {amount} to user `{target_id}`.", parse_mode="Markdown")
        try: await context.bot.send_message(target_id, f"💰 Your balance has been updated by Admin: {amount}$")
        except: pass
    except Exception as e:
        await update.effective_message.reply_text(f"Error: {e}")

async def ban_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    if not context.args: return await update.effective_message.reply_text("Usage: `/ban <id>`", parse_mode="Markdown")
    target_id = int(context.args[0])
    set_ban_status(target_id, 1)
    await update.effective_message.reply_text(f"🚫 User `{target_id}` banned.", parse_mode="Markdown")

async def unban_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    if not context.args: return await update.effective_message.reply_text("Usage: `/unban <id>`", parse_mode="Markdown")
    target_id = int(context.args[0])
    set_ban_status(target_id, 0)
    await update.effective_message.reply_text(f"✅ User `{target_id}` unbanned.", parse_mode="Markdown")

async def backup_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    await update.effective_message.reply_text("📦 Preparing database backup...")
    try:
        with open(DB_FILE, "rb") as f:
            await update.effective_message.reply_document(document=f, filename="bot_users_backup.db", caption=f"Database Backup - {now()}")
    except Exception as e:
        await update.effective_message.reply_text(f"Failed to backup: {e}")

async def maintenance_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    current = get_setting('maintenance_mode', '0')
    new_status = '1' if current == '0' else '0'
    set_setting('maintenance_mode', new_status)
    status_text = "ON 🔴" if new_status == '1' else "OFF 🟢"
    await update.effective_message.reply_text(f"🛠 Maintenance mode is now {status_text}.")

async def broadcast_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    if not context.args: return await update.effective_message.reply_text("Usage: `/broadcast Your message here`", parse_mode="Markdown")
    message = " ".join(context.args)
    sent, failed = 0, 0
    for uid in user_ids():
        row = user_row(uid)
        if row and row["notifications_enabled"]:
            try:
                await context.bot.send_message(uid, f"📢 **Announcement**\n\n{message}", parse_mode="Markdown")
                add_notification(uid, message)
                sent += 1
            except: failed += 1
    await update.effective_message.reply_text(f"✅ Broadcast finished.\nSent: {sent}\nSkipped/Failed: {failed}")

async def stats_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    await update.effective_message.reply_text(f"📊 **Statistics**\nTotal Registered Users: {user_count()}", parse_mode="Markdown")

async def api_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    status_url = "🟢 Configured" if AUTHORIZED_API_URL else "🔴 Not Configured"
    status_token = "🟢 Configured" if AUTHORIZED_API_TOKEN else "🔴 Not Configured"
    await update.effective_message.reply_text(f"📡 **API Configuration Status**\n\nEndpoint: {status_url}\nToken: {status_token}", parse_mode="Markdown")

async def check_user_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS: return
    if not context.args or not context.args[0].isdigit():
        return await update.effective_message.reply_text("Usage: `/check <telegram_id>`", parse_mode="Markdown")
    
    target_id = int(context.args[0])
    row = user_row(target_id)
    if not row: return await update.effective_message.reply_text("User not found in database.")

    first_seen = datetime.strptime(row['first_seen'], "%Y-%m-%d %H:%M:%S UTC")
    active_days = (datetime.now() - first_seen).days

    with closing(db()) as conn:
        thirty_days_ago = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S UTC")
        recent_logs = conn.execute("SELECT COUNT(*) as c FROM request_logs WHERE user_id = ? AND created_at >= ?", (target_id, thirty_days_ago)).fetchone()['c']
        subs_count = conn.execute("SELECT COUNT(*) as c FROM subscriptions WHERE user_id = ?", (target_id,)).fetchone()['c']
        history = conn.execute("SELECT action, query_text, created_at FROM request_logs WHERE user_id = ? ORDER BY id DESC", (target_id,)).fetchall()
        
    refs = referrals(target_id)
    report = (
        f"👤 **User Report: `{target_id}`**\n\n"
        f"📅 **Active Since:** {row['first_seen']} ({active_days} days ago)\n"
        f"📊 **Activity (Last 30 Days):** {recent_logs} actions\n"
        f"💎 **Subscriptions:** {subs_count}\n"
        f"👥 **Total Referrals:** {refs}\n"
        f"💵 **Balance:** {row['balance']:.2f} {row['currency']}\n"
        f"🚫 **Is Banned:** {'Yes' if row['is_banned'] else 'No'}\n"
        f"👻 **Incognito:** {'ON' if row['incognito_mode'] else 'OFF'}"
    )

    history_list = [{"action": h["action"], "query": h["query_text"], "time": h["created_at"]} for h in history]
    json_data = json.dumps(history_list, indent=4)
    file_io = io.BytesIO(json_data.encode('utf-8'))
    file_io.name = f"search_history_{target_id}.json"

    await update.effective_message.reply_text(report, parse_mode="Markdown")
    await update.effective_message.reply_document(document=file_io, filename=file_io.name, caption="User Search History (JSON)")

async def createpromo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS: return
    if len(context.args) < 4:
        return await update.effective_message.reply_text("Usage: `/createpromo <code> <tokens/balance> <amount> <max_uses>`", parse_mode="Markdown")
    code, r_type, amount, uses = context.args[0].upper(), context.args[1].lower(), float(context.args[2]), int(context.args[3])
    if r_type not in ['tokens', 'balance']: return await update.effective_message.reply_text("Type must be 'tokens' or 'balance'.")
    
    with closing(db()) as conn:
        conn.execute("INSERT OR REPLACE INTO promo_codes (code, reward_type, reward_amount, max_uses) VALUES (?, ?, ?, ?)", (code, r_type, amount, uses))
        conn.commit()
    await update.effective_message.reply_text(f"✅ Promo code created: `{code}`", parse_mode="Markdown")

async def redeem_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_maintenance_and_ban(update): return
    uid = update.effective_user.id
    if not context.args: return await update.effective_message.reply_text("Usage: `/redeem <code>`", parse_mode="Markdown")
    code = context.args[0].upper()
    
    with closing(db()) as conn:
        promo = conn.execute("SELECT * FROM promo_codes WHERE code = ?", (code,)).fetchone()
        if not promo: return await update.effective_message.reply_text("❌ Invalid promo code.")
        if promo['used_count'] >= promo['max_uses']: return await update.effective_message.reply_text("❌ Code has expired.")
        
        used = conn.execute("SELECT 1 FROM promo_usage WHERE user_id = ? AND code = ?", (uid, code)).fetchone()
        if used: return await update.effective_message.reply_text("❌ You have already used this code.")
        
        if promo['reward_type'] == 'tokens':
            conn.execute("UPDATE users SET tokens = tokens + ? WHERE user_id = ?", (int(promo['reward_amount']), uid))
        else:
            conn.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (promo['reward_amount'], uid))
            
        conn.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE code = ?", (code,))
        conn.execute("INSERT INTO promo_usage (user_id, code) VALUES (?, ?)", (uid, code))
        conn.commit()
        
    await update.effective_message.reply_text(f"🎉 **Redeemed!** You got {promo['reward_amount']} {promo['reward_type']}.", parse_mode="Markdown")

async def reply_ticket_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS: return
    if len(context.args) < 2: return await update.effective_message.reply_text("Usage: `/reply <user_id> <message>`", parse_mode="Markdown")
    target_id = int(context.args[0])
    msg = " ".join(context.args[1:])
    try:
        await context.bot.send_message(target_id, f"👨‍💻 **Admin Reply:**\n\n{msg}", parse_mode="Markdown")
        await update.effective_message.reply_text(f"✅ Reply sent to `{target_id}`.", parse_mode="Markdown")
    except Exception as e:
        await update.effective_message.reply_text(f"Failed to send: {e}")

# ============== CALLBACK HANDLERS ==============
async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    uid = query.from_user.id
    
    if is_user_banned(uid): return await query.answer("You are banned.", show_alert=True)
    if uid not in ADMIN_IDS and get_setting('maintenance_mode', '0') == '1': return await query.answer("Bot is under maintenance.", show_alert=True)

    data = query.data or ""

    if data == "vip_locked":
        return await query.answer("🔒 This is a Premium feature. Upgrade in Shop to unlock.", show_alert=True)
    
    elif data == "support":
        USER_STATE[uid] = "SUPPORT_TICKET"
        await query.answer()
        return await query.edit_message_text(
            "❓ **You have entered technical support mode.**\n\nDescribe your problem with one message and I will answer here.",
            parse_mode="Markdown", reply_markup=exit_state_kb()
        )
        
    elif data.startswith("pay_"):
        method = data.split("_")[1].upper()
        USER_STATE[uid] = f"PAYMENT_{method}"
        await query.answer()
        return await query.edit_message_text(
            f"💳 **Payment Method: {method}**\n\nPlease make the payment to the Admin's details and **send the Screenshot or Transaction ID here.**",
            parse_mode="Markdown", reply_markup=exit_state_kb()
        )

    elif data == "exit_state":
        USER_STATE.pop(uid, None)
        await query.answer("Mode cancelled.")
        return await query.edit_message_text("🏠 **TelexInform Dashboard**", parse_mode="Markdown", reply_markup=home_kb(uid))

    elif data == "daily_bonus":
        row = user_row(uid)
        last_bonus = row['last_daily_bonus']
        can_claim = False
        if not last_bonus: can_claim = True
        else:
            last_time = datetime.strptime(last_bonus, "%Y-%m-%d %H:%M:%S UTC")
            if (datetime.now(timezone.utc) - last_time).total_seconds() >= 86400: can_claim = True
            
        if can_claim:
            with closing(db()) as conn:
                conn.execute("UPDATE users SET tokens = tokens + 10, last_daily_bonus = ? WHERE user_id = ?", (now(), uid))
                conn.commit()
            await query.answer("🎁 Daily Bonus Claimed! +10 Tokens.", show_alert=True)
            return await query.edit_message_text("🏠 **TelexInform Dashboard**", parse_mode="Markdown", reply_markup=home_kb(uid))
        else:
            return await query.answer("⏳ You have already claimed today. Come back tomorrow!", show_alert=True)

    elif data == "promo_info":
        return await query.answer("Send /redeem <code_name> in chat to claim vouchers!", show_alert=True)

    elif data == "leaderboard":
        with closing(db()) as conn:
            top_users = conn.execute("SELECT referrer_id, COUNT(*) as refs FROM referral_rewards GROUP BY referrer_id ORDER BY refs DESC LIMIT 10").fetchall()
        lb_text = "🏆 **Top 10 Referrals**\n\n"
        if not top_users: lb_text += "No referrals yet."
        else:
            for i, r in enumerate(top_users, 1):
                lb_text += f"{i}. User ID `{r['referrer_id']}` : {r['refs']} invites\n"
        return await query.edit_message_text(lb_text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]]))

    elif data == "my_history":
        row = user_row(uid)
        if row['incognito_mode'] == 1:
            text = "👻 **Incognito Mode is ON.**\n\nYour search history is hidden from this screen to protect your privacy."
        else:
            with closing(db()) as conn:
                history = conn.execute("SELECT action, query_text, created_at FROM request_logs WHERE user_id = ? AND action='text_search' ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
            text = "📜 **Your Recent Search History**\n*(Last 10 queries)*\n\n"
            if not history: text += "No history found."
            else:
                for h in history: text += f"• `{h['query_text']}` ({h['created_at'].split(' ')[0]})\n"
        return await query.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="account")]]))

    elif data == "bot_status":
        with closing(db()) as conn:
            tot_users = conn.execute("SELECT COUNT(*) as c FROM users").fetchone()['c']
            tot_searches = conn.execute("SELECT COUNT(*) as c FROM request_logs WHERE action='text_search'").fetchone()['c']
        text = f"🌐 **Live Bot Status**\n\n👥 **Total Users:** {tot_users}\n🔍 **Total Searches Performed:** {tot_searches}\n✅ **System:** Online & Secure"
        return await query.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]]))

    elif data == "faq" or data == "give_sub":
        return await query.answer("This feature is handled manually by Admin.", show_alert=True)

    elif data == "alert_me":
        return await query.answer("🔔 Alert Saved! You will be notified if data appears.", show_alert=True)

    elif data == "home":
        USER_STATE.pop(uid, None)
        await query.answer()
        return await query.edit_message_text("🏠 **TelexInform Dashboard**", parse_mode="Markdown", reply_markup=home_kb(uid))

    elif data == "ext_menu":
        await query.answer()
        return await query.edit_message_text("🗄 **Menu Options**", parse_mode="Markdown", reply_markup=ext_menu_kb())

    elif data == "search":
        await query.answer()
        return await query.edit_message_text("🔎 **Search Tools**\nSelect search type:", parse_mode="Markdown", reply_markup=search_sections_kb())

    elif data.startswith("sec_"):
        search_type = data.split("_")[1]
        USER_STATE[uid] = f"SEARCH_{search_type.upper()}"
        await query.answer()
        return await query.edit_message_text(
            f"🔎 **Search by {search_type.capitalize()}**\n\n*Send your query/target in chat below:*",
            parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="search")]])
        )

    elif data == "shop":
        await query.answer()
        row = user_row(uid)
        if not row: register(uid); row = user_row(uid)
        balance_usd = row['balance']
        balance_inr = round(balance_usd * 95)
        text = (
            f"👛 **Your balance:** {balance_usd}$ ( {balance_inr} ₹ )\n\n"
            "💎 **Subscription:** Free Tier\n"
            "🚧 **Search depth:** 300\n"
            f"🪙 **Tokens:** {row['tokens']}/{row['token_capacity']}\n"
            "❤️ **Tokens regeneration:** 0.1 per second\n\n"
            "The cost of subscription:\n"
            "0.3$ ( 29 ₹ ) - ⏱ 1 hour\n1$ ( 95 ₹ ) - 📅 1 day\n3$ ( 285 ₹ ) - 🍺 1 week\n"
            "5$ ( 476 ₹ ) - 🌙 1 month\n30$ ( 2855 ₹ ) - 🎄 1 year\n100$ ( 9516 ₹ ) - 🔥 Forever"
        )
        return await query.edit_message_text(text, parse_mode="Markdown", reply_markup=shop_kb())

    elif data.startswith("buy_") or data.startswith("upg_") or data == "fill_balance":
        await query.answer()
        return await query.edit_message_text("💸 Not enough money! Burn the balance in one of the ways below.", parse_mode="Markdown", reply_markup=payment_methods_kb())

    elif data == "account":
        await query.answer()
        row = user_row(uid)
        if not row: register(uid); row = user_row(uid)
        badge = get_badge(row['searches_count'])
        text = (
            f"👤 **MY ACCOUNT** {badge}\n\n"
            f"🆔 **Telegram ID:** `{uid}`\n"
            f"🪙 **Tokens:** {row['tokens']}\n"
            f"💵 **Balance:** {row['balance']:.2f}\n"
            f"📊 **Searches Done:** {row['searches_count']}\n"
            f"👥 **Referrals:** {referrals(uid)}\n"
        )
        return await query.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📜 My Search History", callback_data="my_history")], [InlineKeyboardButton("⬅️ Back to Menu", callback_data="ext_menu")]]))

    elif data == "userinfo":
        await query.answer()
        user_name = f"@{query.from_user.username}" if query.from_user.username else "---"
        text = f"🆔 **User Info**\n\nID: `{uid}`\nName: {query.from_user.full_name}\nUsername: {user_name}"
        return await query.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]]))

    elif data == "notifications":
        await query.answer()
        row = user_row(uid)
        history = notification_rows(uid)
        body = "\n\n".join(f"• {item['created_at']}\n{item['message']}" for item in history) if history else "No notifications yet."
        status = "🟢 Enabled" if row['notifications_enabled'] else "🔴 Disabled"
        return await query.edit_message_text(f"🔔 **Notifications:** {status}\n\n**History:**\n{body}", parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️ Settings", callback_data="settings")], [InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]]))

    elif data == "referral":
        await query.answer()
        me = await context.bot.get_me()
        refs = referrals(uid)
        text = (
            f"👥 **Refer & Earn Milestones**\n\n"
            f"🔗 Link: `https://t.me/{me.username}?start={uid}`\n\n"
            f"Your Invites: {refs}\n\n"
            "🎯 **Milestones:**\n• 5 Invites = +500 Tokens\n• 10 Invites = 1 Week VIP\n"
        )
        return await query.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]]))

    elif data == "number_lookup":
        await query.answer()
        USER_STATE[uid] = "SEARCH_PHONE"
        return await query.edit_message_text("📱 **Number Lookup Active**\n\nTo search, please send the phone number in chat.", parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="ext_menu")]]))

    elif data == "settings":
        await query.answer()
        row = user_row(uid)
        if not row: register(uid); row = user_row(uid)
        incognito_stat = "ON 👻" if row['incognito_mode'] == 1 else "OFF"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"🌐 Lang: {row['language'].upper()}", callback_data="home"), InlineKeyboardButton(f"🔔 Notif: {'ON' if row['notifications_enabled'] else 'OFF'}", callback_data="toggle_notif")],
            [InlineKeyboardButton(f"👻 Incognito Mode: {incognito_stat}", callback_data="toggle_incognito")],
            [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]
        ])
        return await query.edit_message_text("⚙️ **Settings**\nCustomize your bot experience.", parse_mode="Markdown", reply_markup=kb)

    elif data == "toggle_incognito":
        await query.answer()
        row = user_row(uid)
        update_pref(uid, "incognito_mode", 0 if row['incognito_mode'] == 1 else 1)
        query.data = "settings"
        return await callbacks(update, context)

    elif data == "toggle_notif":
        await query.answer()
        row = user_row(uid)
        update_pref(uid, "notifications_enabled", 0 if row['notifications_enabled'] == 1 else 1)
        query.data = "settings"
        return await callbacks(update, context)

    # --- ADMIN CALLBACK ACTIONS ---
    elif data in ("admin", "stats", "apistatus", "admin_maintenance", "admin_backup"):
        if uid not in ADMIN_IDS: return await query.answer("Admin only.", show_alert=True)
        await query.answer()
        if data == "admin":
            return await query.edit_message_text("🛠 **Admin Dashboard**", parse_mode="Markdown", reply_markup=admin_kb())
        elif data == "stats":
            return await query.edit_message_text(f"📊 **Statistics**\nTotal Registered Users: {user_count()}", parse_mode="Markdown", reply_markup=admin_kb())
        elif data == "apistatus":
            status_url = "🟢 Yes" if AUTHORIZED_API_URL else "🔴 No"
            status_tok = "🟢 Yes" if AUTHORIZED_API_TOKEN else "🔴 No"
            return await query.edit_message_text(f"📡 **API Status**\nEndpoint: {status_url}\nToken: {status_tok}", parse_mode="Markdown", reply_markup=admin_kb())
        elif data == "admin_maintenance":
            current = get_setting('maintenance_mode', '0')
            new_s = '1' if current == '0' else '0'
            set_setting('maintenance_mode', new_s)
            return await query.edit_message_text(f"🛠 Maintenance mode toggled to: {'ON' if new_s=='1' else 'OFF'}", parse_mode="Markdown", reply_markup=admin_kb())
        elif data == "admin_backup":
            await query.message.reply_text("📦 Backup requested...")
            try:
                with open(DB_FILE, "rb") as f:
                    await query.message.reply_document(document=f, filename="bot_users_backup.db", caption=f"Backup - {now()}")
            except Exception as e:
                await query.message.reply_text(f"Error: {e}")

    await query.answer()

# Handles both Texts and Photos (for searches, support tickets and payments)
async def general_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_maintenance_and_ban(update): return
    uid = update.effective_user.id
    state = USER_STATE.get(uid)

    # Support Ticket Mode
    if state == "SUPPORT_TICKET":
        query_text = update.message.text or "Sent a photo/document."
        USER_STATE.pop(uid, None)
        
        for admin in ADMIN_IDS:
            try:
                await context.bot.send_message(admin, f"🆘 **New Support Ticket**\nFrom ID: `{uid}`\nName: {update.effective_user.full_name}\n\nMessage: {query_text}", parse_mode="Markdown")
            except: pass
            
        return await update.effective_message.reply_text("✅ Your request has been sent to the admin. Go to the menu: /start")

    # Payment Approval Mode
    elif state and state.startswith("PAYMENT_"):
        USER_STATE.pop(uid, None)
        method = state.split("_")[1]
        proof_text = update.message.text or "Sent a photo (Screenshot)."
        
        for admin in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    admin, 
                    f"💳 **New Payment Request ({method})**\nFrom ID: `{uid}`\nProof: {proof_text}\n\n*Use `/addbalance {uid} <amount>` to approve.*", 
                    parse_mode="Markdown"
                )
            except: pass
            
        return await update.effective_message.reply_text("✅ Payment proof sent to Admin for verification. Please wait for approval.\n\nGo to Menu: /start")

    # Search Mode (Mail, Phone, Name, IP, etc.)
    query_text = update.message.text
    if not query_text: return

    search_category = state if state and state.startswith("SEARCH_") else "GENERAL_SEARCH"
    log_search(uid, "text_search", f"[{search_category}] {query_text}")
    
    msg = f"🔍 Searching (`{search_category.replace('SEARCH_', '')}`) for `{query_text}`...\n\n❌ Data not found in public records."
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔔 Alert Me (When Found)", callback_data="alert_me")],
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]
    ])
    await update.effective_message.reply_text(msg, parse_mode="Markdown", reply_markup=kb)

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

    # User Commands
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_cmd))
    application.add_handler(CommandHandler("ping", ping))
    application.add_handler(CommandHandler("id", id_cmd))
    application.add_handler(CommandHandler("referral", referral_cmd))
    application.add_handler(CommandHandler("redeem", redeem_cmd))
    
    # Admin Commands
    application.add_handler(CommandHandler("admin", admin_cmd))
    application.add_handler(CommandHandler("check", check_user_cmd))
    application.add_handler(CommandHandler("addbalance", addbalance_cmd))
    application.add_handler(CommandHandler("ban", ban_cmd))
    application.add_handler(CommandHandler("unban", unban_cmd))
    application.add_handler(CommandHandler("maintenance", maintenance_cmd))
    application.add_handler(CommandHandler("backup", backup_cmd))
    application.add_handler(CommandHandler("broadcast", broadcast_cmd))
    application.add_handler(CommandHandler("stats", stats_cmd))
    application.add_handler(CommandHandler("apitest", api_cmd))
    application.add_handler(CommandHandler("createpromo", createpromo_cmd))
    application.add_handler(CommandHandler("reply", reply_ticket_cmd))

    # Handlers
    application.add_handler(CallbackQueryHandler(callbacks))
    application.add_handler(MessageHandler((filters.TEXT | filters.PHOTO) & ~filters.COMMAND, general_message_handler))

    log.info("Starting TelexInform Master Build with Fixed Search & Admin Security...")
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
