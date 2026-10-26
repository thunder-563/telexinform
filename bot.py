import os
import sqlite3
import logging
import json
import io
import aiohttp
from datetime import datetime, timezone, timedelta
from contextlib import closing

from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputFile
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
                is_banned INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        # Set default settings if not exist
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
        # Safe Column Migrations
        existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        if "is_banned" not in existing_cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0")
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
        conn.commit()
        return True, valid_referrer

def user_row(uid):
    with closing(db()) as conn: return conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()

def update_balance(uid, amount):
    with closing(db()) as conn:
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, uid))
        conn.commit()

def set_ban_status(uid, status):
    with closing(db()) as conn:
        conn.execute("UPDATE users SET is_banned = ? WHERE user_id = ?", (status, uid))
        conn.commit()

def referrals(uid):
    with closing(db()) as conn: return conn.execute("SELECT COUNT(*) AS n FROM referral_rewards WHERE referrer_id = ?", (uid,)).fetchone()["n"]

# ============== KEYBOARDS ==============
def home_kb(uid):
    rows = [
        [InlineKeyboardButton("🔎 Search Tools", callback_data="search"), InlineKeyboardButton("⚙️ Settings", callback_data="settings")],
        [InlineKeyboardButton("🆘 Help & Support", callback_data="support"), InlineKeyboardButton("🗄 Menu", callback_data="ext_menu")],
    ]
    if uid in ADMIN_IDS:
        rows.append([InlineKeyboardButton("🛠 Admin Dashboard", callback_data="admin")])
    return InlineKeyboardMarkup(rows)

def admin_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")]
    ])

# ============== COMMANDS ==============
async def check_maintenance_and_ban(update: Update):
    uid = update.effective_user.id
    if is_user_banned(uid):
        await update.effective_message.reply_text("⛔ You are banned from using this bot.")
        return True
    
    if uid not in ADMIN_IDS and get_setting('maintenance_mode', '0') == '1':
        await update.effective_message.reply_text("🛠 **Bot is under maintenance.** Please try again later.", parse_mode="Markdown")
        return True
    return False

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_maintenance_and_ban(update): return
    
    user = update.effective_user
    referrer = int(context.args[0]) if context.args and context.args[0].isdigit() else None
    is_new, credited = register(user.id, referrer)
    if is_new and credited:
        try: await context.bot.send_message(credited, f"🎉 Referral joined! Tokens added.")
        except: pass
    await update.effective_message.reply_text(
        f"👋 Welcome to TelexInform, {user.first_name or 'User'}!\n\nChoose an option below:",
        reply_markup=home_kb(user.id)
    )

# --- NEW ADMIN COMMANDS ---
async def admin_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    text = (
        "🛠 **Admin Command Center**\n\n"
        "`/check <id>` - View user details\n"
        "`/addbalance <id> <amount>` - Add/Deduct balance\n"
        "`/ban <id>` - Ban user\n"
        "`/unban <id>` - Unban user\n"
        "`/maintenance` - Toggle Maintenance Mode\n"
        "`/backup` - Download Database File\n"
    )
    await update.effective_message.reply_text(text, parse_mode="Markdown", reply_markup=admin_kb())

async def addbalance_cmd(update, context):
    if update.effective_user.id not in ADMIN_IDS: return
    if len(context.args) < 2:
        await update.effective_message.reply_text("Usage: `/addbalance <id> <amount>`", parse_mode="Markdown")
        return
    try:
        target_id = int(context.args[0])
        amount = float(context.args[1])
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

# ============== CALLBACK HANDLERS ==============
async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    uid =
