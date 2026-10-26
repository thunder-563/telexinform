import os, sqlite3, logging, asyncio, shutil
from datetime import datetime, timezone, timedelta
from contextlib import closing
from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.error import TelegramError, BadRequest
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, filters

BOT_TOKEN = os.getenv('BOT_TOKEN','').strip()
ADMIN_IDS = {int(x.strip()) for x in os.getenv('ADMIN_IDS','').split(',') if x.strip().isdigit()}
SUPPORT_USERNAME = os.getenv('SUPPORT_USERNAME','innocent_boy_69').lstrip('@')
DB_FILE = os.getenv('DB_FILE','bot_users.db')
PORT = int(os.getenv('PORT','10000'))
API_URL = os.getenv('AUTHORIZED_API_URL','').strip()
API_TOKEN = os.getenv('AUTHORIZED_API_TOKEN','').strip()
UPI_ID = os.getenv('UPI_ID','').strip()
PAYTM_NUMBER = os.getenv('PAYTM_NUMBER','').strip()
USDT_WALLET = os.getenv('USDT_WALLET','').strip()
BTC_WALLET = os.getenv('BTC_WALLET','').strip()
PLAN_PRICES = {'1h':float(os.getenv('PRICE_1H','0') or 0),'1d':float(os.getenv('PRICE_1D','0') 
or 0),'1w':float(os.getenv('PRICE_1W','0') or 0),'1m':float(os.getenv('PRICE_1M','0') or 0),'1y':float(os.getenv('PRICE_1Y','0') or 0),'forever':float(os.getenv('PRICE_FOREVER','0') or 0),'depth':float(os.getenv('PRICE_DEPTH','0') or 0),'tokens':float(os.getenv('PRICE_TOKENS','0') or 0),'regen':float(os.getenv('PRICE_REGEN','0') or 0)}
REFERRAL_REWARD = 50
DAILY_REWARD = 10
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('telexinform')

# SQLite helpers: existing users table 
is migrated in place, never dropped.
def db():
    c = sqlite3.connect(DB_FILE, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c

def now_dt(): return datetime.now(timezone.utc)
def now(): return now_dt().strftime('%Y-%m-%d %H:%M:%S UTC')
def ensure_col(c, table, col, definition):
    if col not in {r['name'] for r in c.execute(f'PRAGMA table_info({table})')}:
        c.execute(f'ALTER TABLE {table} ADD COLUMN {col} {definition}')

def 
init_db():
    with closing(db()) as c:
        c.execute('''CREATE TABLE IF NOT EXISTS users(
          user_id INTEGER PRIMARY KEY, first_seen TEXT NOT NULL, referrer_id INTEGER,
          tokens INTEGER NOT NULL DEFAULT 10000, token_capacity INTEGER NOT NULL DEFAULT 10000,
          language TEXT NOT NULL DEFAULT 'en', timezone TEXT NOT NULL DEFAULT 'UTC', currency TEXT NOT NULL DEFAULT 'INR',
          notifications_enabled INTEGER NOT NULL DEFAULT 1, searches_count INTEGER NOT NULL DEFAULT 0,
          api_requests_count INTEGER NOT NULL DEFAULT 0, file_queries_count INTEGER NOT NULL DEFAULT 0,
          balance REAL NOT NULL DEFAULT 0, withdrawal_balance 
REAL NOT NULL DEFAULT 0,
          is_banned INTEGER NOT NULL DEFAULT 0, last_daily_bonus TEXT, incognito_mode INTEGER NOT NULL DEFAULT 0,
          search_depth INTEGER NOT NULL DEFAULT 300, token_regen REAL NOT NULL DEFAULT 0.1, last_token_update TEXT)''')
        # Preserve/migrate older database schemas.
        cols = {
          'referrer_id':'INTEGER','tokens':'INTEGER NOT NULL DEFAULT 10000','token_capacity':'INTEGER NOT NULL DEFAULT 10000',
          'language':"TEXT NOT NULL DEFAULT 'en'",'timezone':"TEXT NOT NULL DEFAULT 'UTC'",'currency':"TEXT NOT NULL DEFAULT 'INR'",
          
'notifications_enabled':'INTEGER NOT NULL DEFAULT 1','searches_count':'INTEGER NOT NULL DEFAULT 0',
          'api_requests_count':'INTEGER NOT NULL DEFAULT 0','file_queries_count':'INTEGER NOT NULL DEFAULT 0',
          'balance':'REAL NOT NULL DEFAULT 0','withdrawal_balance':'REAL NOT NULL DEFAULT 0','is_banned':'INTEGER NOT NULL DEFAULT 0',
          'last_daily_bonus':'TEXT','incognito_mode':'INTEGER NOT NULL DEFAULT 0','search_depth':'INTEGER NOT NULL DEFAULT 300',
          'token_regen':'REAL NOT NULL DEFAULT 
0.1','last_token_update':'TEXT'}
        for col, definition in cols.items(): ensure_col(c,'users',col,definition)
        c.executescript('''
          CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
          INSERT OR IGNORE INTO app_settings(key,value) VALUES('maintenance_mode','0');
          INSERT OR IGNORE INTO app_settings(key,value) VALUES('referral_reward','50');
          CREATE TABLE IF NOT EXISTS referral_rewards(id INTEGER PRIMARY KEY AUTOINCREMENT,referrer_id INTEGER NOT NULL,referred_id INTEGER NOT NULL UNIQUE,reward INTEGER NOT NULL,created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS request_logs(id INTEGER PRIMARY 
KEY AUTOINCREMENT,user_id INTEGER NOT NULL,action TEXT NOT NULL,created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS promo_codes(code TEXT PRIMARY KEY,reward REAL NOT NULL,token_reward INTEGER NOT NULL DEFAULT 0,expires_at TEXT,max_uses INTEGER NOT NULL DEFAULT 1,uses INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
          CREATE TABLE IF NOT EXISTS promo_usage(id INTEGER PRIMARY KEY AUTOINCREMENT,code TEXT NOT NULL,user_id INTEGER NOT 
NULL,created_at TEXT NOT NULL,UNIQUE(code,user_id));
          CREATE TABLE IF NOT EXISTS subscriptions(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,plan TEXT NOT NULL,starts_at TEXT NOT NULL,expires_at TEXT,active INTEGER NOT NULL DEFAULT 1,source TEXT NOT NULL DEFAULT 'manual');
          CREATE TABLE IF NOT EXISTS payment_requests(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,plan TEXT NOT NULL,amount REAL NOT NULL,method TEXT NOT NULL,proof_file_id TEXT,proof_text TEXT,status TEXT NOT NULL DEFAULT 'pending',created_at TEXT NOT NULL,reviewed_at TEXT,reviewed_by INTEGER);
          CREATE TABLE IF NOT EXISTS 
support_messages(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,admin_id INTEGER,body TEXT NOT NULL,created_at TEXT NOT NULL,direction TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS incognito_searches(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER NOT NULL,username TEXT,display_name TEXT,category TEXT NOT NULL,query_text TEXT NOT NULL,created_at TEXT NOT NULL);
        ''')
        c.commit()

def setting(key, default=''):
    with closing(db()) as c:
        r=c.execute('SELECT value FROM app_settings WHERE 
key=?',(key,)).fetchone()
        return r['value'] if r else default

def set_setting(key,value):
    with closing(db()) as c: c.execute('INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,str(value))); c.commit()
def user_row(uid):
    with closing(db()) as c:
        r=c.execute('SELECT * FROM users WHERE user_id=?',(uid,)).fetchone()
        if not r: return None
        last=r['last_token_update']
        if not last:
            c.execute('UPDATE users SET last_token_update=? WHERE user_id=?',(now(),uid)); c.commit()
            return c.execute('SELECT * FROM users WHERE 
user_id=?',(uid,)).fetchone()
        try: elapsed=max(0,(now_dt()-datetime.strptime(last.replace(' UTC',''),'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)).total_seconds())
        except ValueError: elapsed=0
        if r['tokens'] >= r['token_capacity']:
            c.execute('UPDATE users SET last_token_update=? WHERE user_id=?',(now(),uid)); c.commit()
        elif elapsed >= 1:
            earned=int(elapsed*float(r['token_regen'] or 0))
            if earned>0:
                c.execute('UPDATE users SET tokens=MIN(token_capacity,tokens+?),last_token_update=? WHERE user_id=?',(earned,now(),uid)); c.commit()
        return c.execute('SELECT * FROM users WHERE 
user_id=?',(uid,)).fetchone()
def user_count():
    with closing(db()) as c: return c.execute('SELECT COUNT(*) n FROM users').fetchone()['n']
def user_ids():
    with closing(db()) as c: return [r['user_id'] for r in c.execute('SELECT user_id FROM users')]
def referrals(uid):
    with closing(db()) as c: return c.execute('SELECT COUNT(*) n FROM referral_rewards WHERE referrer_id=?',(uid,)).fetchone()['n']
def log_action(uid,action):
    with closing(db()) as c: c.execute('INSERT INTO request_logs(user_id,action,created_at) VALUES(?,?,?)',(uid,action[:250],now())); c.commit()
def notify(uid,message):
    with closing(db()) as c: 
c.execute('INSERT INTO notifications(user_id,message,created_at) VALUES(?,?,?)',(uid,message[:1500],now())); c.commit()
def update_user(uid,field,value):
    allowed={'language','timezone','currency','notifications_enabled','incognito_mode','search_depth','token_regen'}
    if field not in allowed: return
    with closing(db()) as c: c.execute(f'UPDATE users SET {field}=? WHERE user_id=?',(value,uid)); c.commit()
def register(uid,referrer=None):
    with closing(db()) as c:
        if c.execute('SELECT 1 FROM users WHERE user_id=?',(uid,)).fetchone(): return False,None
        valid=None
        if referrer and referrer != uid and c.execute('SELECT 1 
FROM users WHERE user_id=?',(referrer,)).fetchone(): valid=referrer
        c.execute('INSERT INTO users(user_id,first_seen,referrer_id) VALUES(?,?,?)',(uid,now(),valid))
        if valid:
            reward=int(setting('referral_reward',REFERRAL_REWARD))
            c.execute('UPDATE users SET token_capacity=MAX(token_capacity,tokens+?),tokens=tokens+? WHERE user_id=?',(reward,reward,valid))
            c.execute('INSERT OR IGNORE INTO referral_rewards(referrer_id,referred_id,reward,created_at) VALUES(?,?,?,?)',(valid,uid,reward,now()))
            c.execute('INSERT INTO notifications(user_id,message,created_at) VALUES(?,?,?)',(valid,f'🎉 A new referral joined. +{reward} tokens 
credited.',now()))
            count=c.execute('SELECT COUNT(*) n FROM referral_rewards WHERE referrer_id=?',(valid,)).fetchone()['n']
            if count == 5:
                c.execute('UPDATE users SET token_capacity=MAX(token_capacity,tokens+500),tokens=tokens+500 WHERE user_id=?',(valid,))
                c.execute('INSERT INTO notifications(user_id,message,created_at) VALUES(?,?,?)',(valid,'🏆 Milestone reached: 5 referrals. +500 bonus tokens.',now()))
            if count == 10:
                start=now(); expiry=(now_dt()+timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S UTC')
                c.execute('INSERT INTO 
subscriptions(user_id,plan,starts_at,expires_at,active,source) VALUES(?,?,?,?,1,?)',(valid,'7-day referral milestone',start,expiry,'referral'))
                c.execute('INSERT INTO notifications(user_id,message,created_at) VALUES(?,?,?)',(valid,'🏆 Milestone reached: 10 referrals. A 7-day subscription was added.',now()))
        c.commit(); return True,valid

def active_subscription(uid):
    with closing(db()) as c:
        rows=c.execute('SELECT * FROM subscriptions WHERE user_id=? AND active=1 ORDER BY id DESC',(uid,)).fetchall()
        for r in rows:
            if not r['expires_at']:
                return r
            try:
                exp=datetime.strptime(r['expires_at'].replace(' UTC',''),'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
                if exp > now_dt(): return r
                c.execute('UPDATE subscriptions SET active=0 WHERE id=?',(r['id'],))
            except ValueError: continue
        c.commit(); return None

def admin(uid): return uid in ADMIN_IDS
async def deny_if_banned(message,uid):
    r=user_row(uid)
    if r and r['is_banned'] and not admin(uid):
        await message.reply_text('⛔ Your account is restricted. Contact support if 
you believe this is a mistake.'); return True
    if setting('maintenance_mode','0')=='1' and not admin(uid):
        await message.reply_text('🛠 Bot is temporarily under maintenance. Please try again later.'); return True
    return False

def btn(text,data): return InlineKeyboardButton(text,callback_data=data)
def home_kb(uid):
    # Incognito intentionally exposes only Search Tools on the home screen.
    r=user_row(uid)
    if r and r['incognito_mode']:
        return InlineKeyboardMarkup([[btn('🔎 Search Tools','search')]])
    rows=[[btn('🔎 Search 
Tools','search')],[btn('👤 My Account','account'),btn('⚙️ Settings','settings')],[btn('📂 Other','other')]]
    if admin(uid): rows.append([btn('🛠 Admin Dashboard','admin')])
    return InlineKeyboardMarkup(rows)
def other_kb():
    rows=[[btn('👥 Refer & Earn','referral'),btn('🛍 Shop / Premium','shop')],
          [btn('💰 Balance & Redeem','balance'),btn('🎁 Daily Reward','daily')],
          [btn('🏆 Top Referrals','toprefs'),btn('🎟 Redeem Code','redeemmenu')],
          [btn('🔔 Notifications','notifications'),btn('🆔 User Info','userinfo')],
          [btn('🆘 Help & 
Support','support'),btn('❓ FAQ','faq')],
          [btn('📡 Bot Status','botstatus'),btn('⬅️ Main Menu','home')]]
    return InlineKeyboardMarkup(rows)
def back(data='home'): return InlineKeyboardMarkup([[btn('⬅️ Back',data)]])
async def delete_after_delay(bot, chat_id, message_id, delay=60):
    await asyncio.sleep(delay)
    try: await bot.delete_message(chat_id=chat_id,message_id=message_id)
    except TelegramError: pass
def admin_kb():
    return InlineKeyboardMarkup([[btn('📊 Overview / Statistics','adm:stats'),btn('👥 User Management','adm:users')],[btn('🔍 Find User','adm:find'),btn('🧰 
User Actions','adm:manage')],[btn('🧾 Request Logs','adm:logs'),btn('🕶 Incognito Searches','adm:incognito')],[btn('👥 Referrals','adm:referrals'),btn('🎟 Promo Codes','adm:promos')],[btn('⭐ Subscriptions','adm:subs'),btn('💳 Payments','adm:payments')],[btn('📣 Broadcast','adm:broadcast'),btn('🛠 Maintenance','adm:maintenance')],[btn('📡 API Status','adm:api'),btn('🧪 API Test','adm:apitest')],[btn('🗄 Database Backup','adm:backup'),btn('📬 Notifications','adm:notifs')],[btn('🆘 Support Replies','adm:support'),btn('📚 Admin Commands','adm:commands')],[btn('⬅️ Main Menu','home')]])
def two_col(items,prefix,back_to='settings'):
    rows=[]; row=[]
    for label,val in items:
        row.append(btn(label,f'{prefix}:{val}'))
        if len(row)==2: rows.append(row); row=[]
    if row: rows.append(row)
    rows.append([btn('⬅️ Back',back_to)])
    return InlineKeyboardMarkup(rows)
async def safe_edit(q,text,markup=None,**kwargs):
    try: await q.edit_message_text(text,reply_markup=markup,**kwargs)
    except BadRequest as e:
        if 'Message is not modified' not in str(e):
            try: await q.message.reply_text(text,reply_markup=markup,**kwargs)
            except TelegramError: 
log.exception('Failed to send callback response')
    except TelegramError: log.exception('Failed to edit callback response')
async def safe_answer(q,text=None,alert=False):
    try: await q.answer(text=text,show_alert=alert)
    except TelegramError: pass

async def start(update:Update,context:ContextTypes.DEFAULT_TYPE):
    u=update.effective_user; ref=None
    if context.args:
        try: ref=int(context.args[0])
        except ValueError: pass
    new,credited=register(u.id,ref)
    if new: log_action(u.id,'start')
    if new and credited:
        try: await 
context.bot.send_message(credited,f'🎉 Referral joined! +{setting("referral_reward",REFERRAL_REWARD)} tokens credited.')
        except TelegramError: pass
    await update.effective_message.reply_text(f'👋 Welcome to TelexInform, {u.first_name or "User"}!\n\nChoose an option below.',reply_markup=home_kb(u.id))
async def help_cmd(update,context):
    await update.effective_message.reply_text('📘 Commands\n/start /help /ping /id /referral /redeem CODE\nAdmin: /admin /stats /check ID /addbalance ID AMOUNT /addtokens ID AMOUNT /ban ID /unban ID /maintenance /backup /broadcast TEXT /createpromo CODE REWARD MAX_USES [HOURS] /reply ID MESSAGE 
/apitest',reply_markup=home_kb(update.effective_user.id))
async def ping(update,context): await update.effective_message.reply_text('🏓 Pong! Bot is running.')
async def id_cmd(update,context): await update.effective_message.reply_text(f'🆔 Telegram ID: {update.effective_user.id}')
async def incognito_cmd(update,context):
    uid=update.effective_user.id; r=user_row(uid)
    if not r: register(uid); r=user_row(uid)
    new_value=0 if r['incognito_mode'] else 1
    update_user(uid,'incognito_mode',new_value)
    if 
new_value:
        await update.effective_message.reply_text('🕶 Incognito ON. Main menu is reduced to Search Tools only. Queries are omitted from personal history, but are retained in a separate admin audit log. Search messages and bot responses are scheduled for deletion after 60 seconds.',reply_markup=home_kb(uid))
    else:
        await update.effective_message.reply_text('✅ Incognito OFF. All main menu sections are restored.',reply_markup=home_kb(uid))
async def referral_cmd(update,context):
    u=update.effective_user; me=await context.bot.get_me(); await 
update.effective_message.reply_text(f'👥 Refer & Earn\n\nYour link:\nhttps://t.me/{me.username}?start={u.id}\n\nReward: {setting("referral_reward",REFERRAL_REWARD)} tokens per eligible new user.\nSuccessful referrals: {referrals(u.id)}',disable_web_page_preview=True)
async def admin_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    await update.effective_message.reply_text(f'🛠 Admin Dashboard\nRegistered users: {user_count()}',reply_markup=admin_kb())
async def 
stats_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    await send_stats(update.effective_message)
async def send_stats(message):
    with closing(db()) as c:
        total=c.execute('SELECT COUNT(*) n FROM users').fetchone()['n']; banned=c.execute('SELECT COUNT(*) n FROM users WHERE is_banned=1').fetchone()['n']
        searches=c.execute('SELECT COALESCE(SUM(searches_count),0) n FROM users').fetchone()['n']; api=c.execute('SELECT COALESCE(SUM(api_requests_count),0) n FROM users').fetchone()['n']
        pending=c.execute("SELECT 
COUNT(*) n FROM payment_requests WHERE status='pending'").fetchone()['n']; subs=c.execute('SELECT COUNT(*) n FROM subscriptions WHERE active=1').fetchone()['n']
        balance=c.execute('SELECT COALESCE(SUM(balance),0) n FROM users').fetchone()['n']; refs=c.execute('SELECT COUNT(*) n FROM referral_rewards').fetchone()['n']
    await message.reply_text(f'📊 TELEXINFORM STATISTICS\n\n👥 Registered users: {total}\n🚫 Banned users: {banned}\n🔎 Search requests: {searches}\n📡 API requests: {api}\n👥 Successful referrals: {refs}\n⭐ Active subscription records: {subs}\n💳 Pending payments: {pending}\n💰 Total user balance: {balance:.2f}',reply_markup=admin_kb())
async def api_status_text(): return 
f'📡 API configuration\nEndpoint configured: {"Yes" if API_URL else "No"}\nToken configured: {"Yes" if API_TOKEN else "No"}\nAPI integration is intentionally not used in this build.'
async def apitest_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    await update.effective_message.reply_text(await api_status_text()+'\n\nNo provider test was run because API work is paused.')
async def broadcast_cmd(update,context):
    if not admin(update.effective_user.id): return await 
update.effective_message.reply_text('⛔ Admin only.')
    msg=' '.join(context.args).strip()
    if not msg: return await update.effective_message.reply_text('Usage: /broadcast Your announcement')
    sent=failed=0
    for uid in user_ids():
        r=user_row(uid)
        if not r or not r['notifications_enabled']: continue
        try: await context.bot.send_message(uid,'📢 Announcement\n\n'+msg); notify(uid,msg); sent+=1
        except TelegramError: failed+=1
    await update.effective_message.reply_text(f'Broadcast finished.\nSent: {sent}\nFailed: {failed}')
async def check_cmd(update,context):
    if not 
admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if not context.args or not context.args[0].isdigit(): return await update.effective_message.reply_text('Usage: /check TELEGRAM_ID')
    uid=int(context.args[0]); r=user_row(uid)
    if not r: return await update.effective_message.reply_text('User not found in database.')
    sub=active_subscription(uid)
    await update.effective_message.reply_text(f'👤 User {uid}\nRegistered: {r["first_seen"]}\nTokens: {r["tokens"]}/{r["token_capacity"]}\nBalance: {r["balance"]:.2f} {r["currency"]}\nWithdrawal: 
{r["withdrawal_balance"]:.2f}\nSearches: {r["searches_count"]}\nReferrals: {referrals(uid)}\nBanned: {bool(r["is_banned"])}\nSubscription: {sub["plan"] if sub else "None"}')
async def adjust_cmd(update,context,field):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if len(context.args)<2 or not context.args[0].isdigit(): return await update.effective_message.reply_text(f'Usage: /{"addbalance" if field=="balance" else "addtokens"} TELEGRAM_ID AMOUNT')
    uid=int(context.args[0]); r=user_row(uid)
    if not r: return await 
update.effective_message.reply_text('User not found.')
    try: amount=float(context.args[1]) if field=='balance' else int(context.args[1])
    except ValueError: return await update.effective_message.reply_text('Amount must be a number.')
    if amount<=0: return await update.effective_message.reply_text('Amount must be positive.')
    with closing(db()) as c:
        if field=='balance': c.execute('UPDATE users SET balance=balance+? WHERE user_id=?',(amount,uid))
        else: c.execute('UPDATE users SET tokens=MIN(token_capacity,tokens+?) WHERE user_id=?',(amount,uid))
        c.commit()
    notify(uid,f'Admin credited {amount} {"balance" if 
field=="balance" else "tokens"}.')
    await update.effective_message.reply_text(f'Updated {field} for {uid}.')
async def addbalance_cmd(u,c): await adjust_cmd(u,c,'balance')
async def addtokens_cmd(u,c): await adjust_cmd(u,c,'tokens')
async def ban_cmd(update,context,value):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if not context.args or not context.args[0].isdigit(): return await update.effective_message.reply_text(f'Usage: /{"ban" if value else "unban"} TELEGRAM_ID')
    uid=int(context.args[0])
    with closing(db()) as 
c:
        r=c.execute('SELECT user_id FROM users WHERE user_id=?',(uid,)).fetchone()
        if not r: return await update.effective_message.reply_text('User not found.')
        c.execute('UPDATE users SET is_banned=? WHERE user_id=?',(1 if value else 0,uid)); c.commit()
    notify(uid,'Your account has been restricted by an administrator.' if value else 'Your account restriction has been lifted.')
    await update.effective_message.reply_text(f'User {uid} {"banned" if value else "unbanned"}.')
async def ban_user(u,c): await ban_cmd(u,c,True)
async def unban_user(u,c): await 
ban_cmd(u,c,False)
async def maintenance_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    value='0' if setting('maintenance_mode','0')=='1' else '1'; set_setting('maintenance_mode',value)
    await update.effective_message.reply_text(f'Maintenance mode: {"ON" if value=="1" else "OFF"}')
async def backup_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin 
only.')
    dest=f'{DB_FILE}.backup-{now_dt().strftime("%Y%m%d-%H%M%S")}'
    try:
        with closing(db()) as c: c.execute('PRAGMA wal_checkpoint(FULL)')
        shutil.copy2(DB_FILE,dest)
        with open(dest,'rb') as f: await update.effective_message.reply_document(document=InputFile(f,filename=os.path.basename(dest)),caption='🗄 TelexInform database backup')
    except Exception as e: log.exception('Backup failed'); await update.effective_message.reply_text(f'Backup failed: {e}')
    finally:
        try: os.remove(dest)
        except OSError: pass
async def 
createpromo_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if len(context.args)<3: return await update.effective_message.reply_text('Usage: /createpromo CODE BALANCE_REWARD MAX_USES [EXPIRY_HOURS]')
    code=context.args[0].strip().upper()
    try:
        reward=float(context.args[1]); maxuses=int(context.args[2]); hours=int(context.args[3]) if len(context.args)>3 else 0
        if reward<0 or maxuses<1 or hours<0: raise ValueError
    except ValueError: return await update.effective_message.reply_text('Invalid values. Reward >= 0, max uses 
>= 1, expiry hours >= 0.')
    exp=(now_dt()+timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S UTC') if hours else None
    try:
        with closing(db()) as c: c.execute('INSERT INTO promo_codes(code,reward,max_uses,expires_at,created_at) VALUES(?,?,?,?,?)',(code,reward,maxuses,exp,now())); c.commit()
    except sqlite3.IntegrityError: return await update.effective_message.reply_text('That promo code already exists.')
    await update.effective_message.reply_text(f'Promo created: {code}\nBalance reward: {reward}\nMax uses: {maxuses}\nExpires: {exp or "Never"}')
async def 
togglepromo_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if not context.args: return await update.effective_message.reply_text('Usage: /togglepromo CODE')
    code=context.args[0].upper()
    with closing(db()) as c:
        row=c.execute('SELECT active FROM promo_codes WHERE code=?',(code,)).fetchone()
        if not row: return await update.effective_message.reply_text('Promo code not found.')
        new=0 if row['active'] else 1
        c.execute('UPDATE promo_codes SET active=? WHERE code=?',(new,code)); c.commit()
    await 
update.effective_message.reply_text(f'{code} is now {"active" if new else "inactive"}.')

async def deletepromo_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if not context.args: return await update.effective_message.reply_text('Usage: /deletepromo CODE')
    code=context.args[0].upper()
    with closing(db()) as c:
        row=c.execute('SELECT code FROM promo_codes WHERE code=?',(code,)).fetchone()
        if not row: return await update.effective_message.reply_text('Promo code not 
found.')
        c.execute('UPDATE promo_codes SET active=0 WHERE code=?',(code,)); c.commit()
    await update.effective_message.reply_text(f'{code} deactivated (redemption history preserved).')

async def grantplan_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if len(context.args)<2 or not context.args[0].isdigit(): return await update.effective_message.reply_text('Usage: /grantplan TELEGRAM_ID PLAN [DAYS]')
    uid=int(context.args[0]); 
plan=context.args[1]
    if not user_row(uid): return await update.effective_message.reply_text('User not found.')
    try: days=int(context.args[2]) if len(context.args)>2 else (None if plan=='forever' else 30)
    except ValueError: return await update.effective_message.reply_text('Days must be an integer.')
    if days is not None and days<1: return await update.effective_message.reply_text('Days must be positive.')
    exp=(now_dt()+timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S UTC') if days is not None else None
    with closing(db()) as c: c.execute('INSERT INTO subscriptions(user_id,plan,starts_at,expires_at,active,source) 
VALUES(?,?,?,?,1,?)',(uid,plan,now(),exp,'admin')); c.commit()
    notify(uid,f'Admin granted subscription: {plan}, expiry {exp or "never"}.')
    await update.effective_message.reply_text(f'Granted {plan} to {uid}; expires {exp or "never"}.')

async def removesub_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if not context.args or not context.args[0].isdigit(): return await update.effective_message.reply_text('Usage: /removesub 
TELEGRAM_ID')
    uid=int(context.args[0])
    with closing(db()) as c:
        cur=c.execute('UPDATE subscriptions SET active=0 WHERE user_id=? AND active=1',(uid,)); c.commit()
    await update.effective_message.reply_text(f'Deactivated {cur.rowcount} active subscription record(s) for {uid}.')

async def redeem_cmd(update,context):
    if not user_row(update.effective_user.id): register(update.effective_user.id)
    if not context.args: return await update.effective_message.reply_text('Usage: /redeem CODE')
    await 
redeem_code(update.effective_message,update.effective_user.id,context.args[0])
async def redeem_code(message,uid,rawcode):
    code=rawcode.strip().upper()
    with closing(db()) as c:
        p=c.execute('SELECT * FROM promo_codes WHERE code=? AND active=1',(code,)).fetchone()
        if not p: return await message.reply_text('❌ Promo code not found or inactive.')
        if p['uses']>=p['max_uses']: return await message.reply_text('❌ This promo code has reached its usage limit.')
        if p['expires_at']:
            try:
                exp=datetime.strptime(p['expires_at'].replace(' UTC',''),'%Y-%m-%d 
%H:%M:%S').replace(tzinfo=timezone.utc)
                if exp<now_dt(): return await message.reply_text('❌ Promo code expired.')
            except ValueError: pass
        try: c.execute('INSERT INTO promo_usage(code,user_id,created_at) VALUES(?,?,?)',(code,uid,now()))
        except sqlite3.IntegrityError: return await message.reply_text('❌ You have already redeemed this code.')
        c.execute('UPDATE users SET balance=balance+?,token_capacity=MAX(token_capacity,tokens+?),tokens=tokens+? WHERE user_id=?',(p['reward'],p['token_reward'],p['token_reward'],uid))
        c.execute('UPDATE promo_codes SET uses=uses+1 WHERE code=?',(code,)); c.commit()
    notify(uid,f'Promo {code} 
redeemed. Balance +{p["reward"]:.2f}, tokens +{p["token_reward"]}.')
    await message.reply_text(f'✅ Promo redeemed!\nBalance added: {p["reward"]:.2f}\nTokens added: {p["token_reward"]}')
async def reply_cmd(update,context):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if len(context.args)<2 or not context.args[0].isdigit(): return await update.effective_message.reply_text('Usage: /reply TELEGRAM_ID message')
    uid=int(context.args[0]); body=' '.join(context.args[1:])
    try: await context.bot.send_message(uid,'🆘 Support reply:\n\n'+body); notify(uid,'Support: 
'+body)
    except TelegramError as e: return await update.effective_message.reply_text(f'Could not send reply: {e}')
    with closing(db()) as c: c.execute('INSERT INTO support_messages(user_id,admin_id,body,created_at,direction) VALUES(?,?,?,?,?)',(uid,update.effective_user.id,body,now(),'out')); c.commit()
    await update.effective_message.reply_text('Reply sent.')

async def account_text(uid,u):
    r=user_row(uid); sub=active_subscription(uid)
    return (f'👤 MY ACCOUNT\n\n🆔 ID: {uid}\n👤 Name: {u.full_name or "---"}\n👤 Nickname: @{u.username if 
u.username else "---"}\n'
      f'⭐ Subscription: {sub["plan"] if sub else "There is no subscription"}\n⏳ Expires: {sub["expires_at"] if sub and sub["expires_at"] else ("Never" if sub else "—")}\n'
      f'🪙 Tokens: {r["tokens"]}/{r["token_capacity"]}\n❤️ Token regeneration: {r["token_regen"]}/sec\n🚧 Search depth: {r["search_depth"]}\n'
      f'📊 Search requests: {r["searches_count"]}\n📡 API requests: {r["api_requests_count"]}\n📁 File queries: {r["file_queries_count"]}\n'
      f'💵 Balance: {r["balance"]:.2f} {r["currency"]}\n💳 Withdrawal balance: {r["withdrawal_balance"]:.2f} {r["currency"]}\n'
      f'👥 Referrals: {referrals(uid)}\n🌐 Language: {r["language"]}\n🕒 Timezone: {r["timezone"]}\n🔔 
Notifications: {"ON" if r["notifications_enabled"] else "OFF"}\n'
      f'🕶 Incognito: {"ON" if r["incognito_mode"] else "OFF"}\n🚫 Banned: {bool(r["is_banned"])}\n📅 Registered: {r["first_seen"]}')
async def settings_text(q,uid):
    r=user_row(uid)
    kb=InlineKeyboardMarkup([[btn(f'🌐 Language: {r["language"]}','setlang')],[btn(f'🕒 Timezone: {r["timezone"]}','settz')],[btn(f'💱 Currency: {r["currency"]}','setcur')],[btn(f'🔔 Notifications: {"ON" if r["notifications_enabled"] else "OFF"}','toggle')],[btn(f'🕶 Incognito: {"ON" if r["incognito_mode"] else "OFF"}','incognito')],[btn('♻️ Reset settings','resetsettings')],[btn('⬅️ Main 
Menu','home')]])
    note='\n\nIncognito: searches are hidden from your personal history. For transparency, query details are retained in a separate admin audit section; search messages are scheduled for deletion after 60 seconds.'
    await safe_edit(q,'⚙️ Settings\nLanguage/timezone/currency preferences are saved. Currency conversion is display-only; no live FX rate is used.'+note,kb)
async def support_text(q):
    rows=[]
    if SUPPORT_USERNAME: rows.append([InlineKeyboardButton('💬 Contact Support',url=f'https://t.me/{SUPPORT_USERNAME}')])
    rows.append([btn('✉️ Send support message','supportmsg'),btn('⬅️ Main 
Menu','home')])
    await safe_edit(q,'🆘 Help & Support\n\nContact support using the button or send a message through this bot. Do not send passwords or secrets.',InlineKeyboardMarkup(rows))
async def search_menu(q):
    items=[('📧 Mail Search','mail'),('👤 Name Search','name'),('📱 Phone Search','phone'),('🔐 Password Search (restricted)','password'),('🚗 Car Search','car'),('🌐 IP Search','ip'),('📲 Social Media','social'),('☎️ Number Lookup','number'),('📚 Mass Search','mass'),('🔒 Advanced File Search (VIP)','file')]
    rows=[]
    for i in range(0,len(items),2): rows.append([btn(items[j][0],f'search:{items[j][1]}') for j in range(i,min(i+2,len(items)))])
    
r=user_row(q.from_user.id)
    if r and r['incognito_mode']:
        rows.append([btn('🕶 Turn Incognito OFF','incognito')])
        rows.append([btn('⬅️ Main Menu','home')])
        text='🔎 Search Tools — INCOGNITO\n\nYour search is not added to personal search history. Admins can review query details in a separate audit section. Search message and bot response are scheduled for deletion after 60 seconds. API lookups are paused; no external result is returned.'
    else:
        rows.append([btn('🧾 Search History','history'),btn('⬅️ Main Menu','home')])
        text='🔎 Search Tools\n\nSearch UI and request history are available. API lookups are paused. No private 
leaked records or credentials are retrieved.'
    await safe_edit(q,text,InlineKeyboardMarkup(rows))
async def shop_menu(q):
    rows=[[btn('⏱ 1 Hour','plan:1h'),btn('📅 1 Day','plan:1d')],[btn('🗓 1 Week','plan:1w'),btn('🗓 1 Month','plan:1m')],[btn('📆 1 Year','plan:1y'),btn('♾ Forever','plan:forever')],[btn('🔎 Search Depth Upgrade','upgrade:depth'),btn('🪙 Token Limit Upgrade','upgrade:tokens')],[btn('⚡ Token Regen Upgrade','upgrade:regen'),btn('💰 Fill Balance','balance')],[btn('⬅️ Main Menu','home')]]
    await safe_edit(q,'🛍 Shop / 
Premium\n\nChoose a plan or upgrade. Payment requests are manually reviewed by an admin. Set PRICE_* and payment destination environment variables before accepting real payments.',InlineKeyboardMarkup(rows))
async def balance_menu(q):
    await safe_edit(q,'💰 Balance & Promo Codes\n\nUse /redeem CODE or the Redeem Code button. Choose top-up to enter the amount you want to pay.',InlineKeyboardMarkup([[btn('➕ Request Balance Top-up','topupstart')],[btn('🎟 Redeem Code','redeemmenu')],[btn('⬅️ Main Menu','home')]]))
def payment_instruction(method):
    values={'UPI':UPI_ID,'Paytm':PAYTM_NUMBER,'USDT':USDT_WALLET,'BTC':BTC_WALLET}
    
value=values.get(method,'')
    if value: return f'Payment destination: {value}'
    return f'Payment destination for {method} is not configured yet. Admin must set the corresponding environment variable before collecting payment.'

async def create_payment(q,uid,plan,method,amount_override=None):
    amount=amount_override if amount_override is not None else PLAN_PRICES.get(plan,0)
    if amount <= 0:
        return await safe_edit(q,f'Price is not configured for {plan}. Admin must set the matching PRICE_* environment variable before payment requests can be 
created.',InlineKeyboardMarkup([[btn('⬅️ Shop','shop'),btn('🏠 Main Menu','home')]]))
    if not {'UPI':UPI_ID,'Paytm':PAYTM_NUMBER,'USDT':USDT_WALLET,'BTC':BTC_WALLET}.get(method):
        return await safe_edit(q,f'Payment destination for {method} is not configured. Admin must set its environment variable before creating a request.',InlineKeyboardMarkup([[btn('⬅️ Shop','shop'),btn('🏠 Main Menu','home')]]))
    with closing(db()) as c:
        cur=c.execute('INSERT INTO payment_requests(user_id,plan,amount,method,status,created_at) VALUES(?,?,?,?,?,?)',(uid,plan,amount,method,'pending',now())); pid=cur.lastrowid; c.commit()
    notify(uid,f'Payment request #{pid} 
created; status pending.')
    await safe_edit(q,f'💳 Payment Request #{pid}\n\nItem: {plan}\nAmount: ₹{amount:.2f}\nMethod: {method}\n{payment_instruction(method)}\nStatus: Pending\n\nSend payment proof as a photo or document, with caption containing request ID #{pid}. Admin will review it manually. This bot does not automatically verify payments.',InlineKeyboardMarkup([[btn('📎 Submit proof instructions','proofhelp')],[btn('⬅️ Shop','shop'),btn('🏠 Main Menu','home')]]))
async def user_message(update,context):
    m=update.effective_message; u=update.effective_user
    if not m or not u: return
    if await deny_if_banned(m,u.id): 
return
    state=context.user_data.get('state')
    if state=='topup_amount':
        context.user_data.pop('state',None)
        try: amount=float((m.text or '').strip())
        except ValueError: return await m.reply_text('Send a valid positive amount, e.g. 250.')
        if amount<=0 or amount>1000000: return await m.reply_text('Amount must be between 1 and 1,000,000.')
        context.user_data['topup_amount']=amount
        return await m.reply_text(f'Top-up amount: ₹{amount:.2f}. Choose payment method:',reply_markup=InlineKeyboardMarkup([[btn('UPI','topup:UPI'),btn('Paytm','topup:Paytm')],[btn('USDT','topup:USDT'),btn('BTC','top
up:BTC')]]))
    if state=='redeem':
        context.user_data.pop('state',None)
        code=(m.text or '').strip()
        if not code: return await m.reply_text('Send a valid promo code text.')
        await redeem_code(m,u.id,code); return
    if state=='search':
        category=context.user_data.pop('search_category','search'); context.user_data.pop('state',None)
        query_text=(m.text or m.caption or '[attachment]').strip()[:1000]
        r=user_row(u.id); incognito=bool(r and r['incognito_mode'])
        with closing(db()) as c:
            c.execute('UPDATE users SET searches_count=searches_count+1 WHERE 
user_id=?',(u.id,))
            if category=='file': c.execute('UPDATE users SET file_queries_count=file_queries_count+1 WHERE user_id=?',(u.id,))
            if incognito:
                # Separate, clearly disclosed admin audit log; never appears in personal search history.
                c.execute('INSERT INTO incognito_searches(user_id,username,display_name,category,query_text,created_at) VALUES(?,?,?,?,?,?)',
                          (u.id,('@'+u.username) if u.username else None,u.full_name or 'Unknown',category,query_text,now()))
            c.commit()
        if not incognito:
            log_action(u.id,f'search:{category}')
            notify(u.id,f'Search request recorded ({category}). API is paused; 
no result was queried.')
        response=await m.reply_text((f'🕶 Incognito request received: {category}\n\nThis request is not added to your personal search history. Admin audit retention is disclosed in the Incognito notice. API integration is paused, so no external lookup was performed. This message and your query message will be deleted after 60 seconds.' if incognito else f'✅ Request recorded: {category}\n\nAPI integration is paused, so no external lookup was performed and no results are fabricated.'),reply_markup=home_kb(u.id))
        if incognito:
            context.application.create_task(delete_after_delay(context.bot,m.chat_id,m.message_id,60),update=update)
            context.application.create_task(delete_after_delay(context.bot,response.chat_id,response.message_id,60),update=update)
        return
    if state=='support':
        context.user_data.pop('state',None); body=m.text or m.caption or '[attachment]'
        with closing(db()) as c: c.execute('INSERT INTO support_messages(user_id,body,created_at,direction) VALUES(?,?,?,?)',(u.id,body,now(),'in')); c.commit()
        for aid in ADMIN_IDS:
            try: await context.bot.send_message(aid,f'🆘 Support message from {u.full_name} (ID {u.id})\n\n{body}\n\nReply: /reply {u.id} Your 
message')
            except TelegramError: pass
        await m.reply_text('Your message was forwarded to the admin team.',reply_markup=home_kb(u.id)); return
    if state=='proof':
        pid=context.user_data.pop('payment_id',None); context.user_data.pop('state',None)
        if not pid: return await m.reply_text('Payment request context expired. Please start again from Shop.')
        proof_file=m.photo[-1].file_id if m.photo else (m.document.file_id if m.document else None)
        proof_text=m.caption or m.text or ''
        with closing(db()) as c:
            req=c.execute('SELECT * FROM payment_requests WHERE id=? AND 
user_id=?',(pid,u.id)).fetchone()
            if not req: return await m.reply_text('Payment request not found.')
            c.execute('UPDATE payment_requests SET proof_file_id=?,proof_text=?,status=? WHERE id=?',(proof_file,proof_text,'proof_submitted',pid)); c.commit()
        for aid in ADMIN_IDS:
            try:
                await context.bot.send_message(aid,f'💳 Payment proof submitted\nRequest #{pid}\nUser: {u.id}\nPlan: {req["plan"]}\nAmount: {req["amount"]}\nMethod: {req["method"]}\nCaption: {proof_text}\nApprove: /approvepayment {pid}\nReject: /rejectpayment 
{pid}')
                if proof_file: await context.bot.send_document(aid,proof_file,caption=f'Payment proof for request #{pid}')
            except TelegramError: pass
        await m.reply_text(f'Proof submitted for request #{pid}. Awaiting manual review.',reply_markup=home_kb(u.id)); return
    if state=='admin_user_action' and admin(u.id):
        action=context.user_data.pop('admin_user_action',''); context.user_data.pop('state',None)
        parts=(m.text or '').split()
        if not parts or not parts[0].isdigit(): return await m.reply_text('Send a numeric Telegram ID (and amount if 
required).')
        uid=int(parts[0]); row=user_row(uid)
        if not row: return await m.reply_text('User not found.')
        if action in ('balance','tokens'):
            if len(parts)<2: return await m.reply_text('Send ID and positive amount, e.g. 123456 100.')
            try: amount=float(parts[1]) if action=='balance' else int(parts[1])
            except ValueError: return await m.reply_text('Amount must be numeric.')
            if amount<=0: return await m.reply_text('Amount must be positive.')
            with closing(db()) as c:
                if action=='balance': c.execute('UPDATE users SET balance=balance+? WHERE 
user_id=?',(amount,uid))
                else: c.execute('UPDATE users SET tokens=MIN(token_capacity,tokens+?) WHERE user_id=?',(amount,uid))
                c.commit()
            notify(uid,f'Admin credited {amount} {action}.')
            return await m.reply_text(f'Updated {action} for {uid}.',reply_markup=admin_kb())
        with closing(db()) as c: c.execute('UPDATE users SET is_banned=? WHERE user_id=?',(1 if action=='ban' else 0,uid)); c.commit()
        notify(uid,'Your account has been restricted by an administrator.' if action=='ban' else 'Your account restriction has been lifted.')
        return await m.reply_text(f'User {uid} {action} 
complete.',reply_markup=admin_kb())
    if state=='admin_find' and admin(u.id):
        context.user_data.pop('state',None)
        if not (m.text or '').strip().isdigit(): return await m.reply_text('Send a numeric Telegram ID.')
        r=user_row(int(m.text.strip()))
        return await m.reply_text('User not found.' if not r else f'ID: {r["user_id"]}\nRegistered: {r["first_seen"]}\nTokens: {r["tokens"]}/{r["token_capacity"]}\nBalance: {r["balance"]:.2f}\nBanned: {bool(r["is_banned"])}')
    if state=='admin_broadcast' and admin(u.id):
        context.user_data.pop('state',None); msg=m.text or m.caption or ''
        sent=failed=0
        for uid in 
user_ids():
            r=user_row(uid)
            if not r or not r['notifications_enabled']: continue
            try: await context.bot.send_message(uid,'📢 Announcement\n\n'+msg); notify(uid,msg); sent+=1
            except TelegramError: failed+=1
        return await m.reply_text(f'Broadcast complete. Sent {sent}, failed {failed}.',reply_markup=admin_kb())
    if state=='admin_promo' and admin(u.id):
        context.user_data.pop('state',None)
        parts=(m.text or '').split()
        if len(parts)<3: return await m.reply_text('Format: CODE BALANCE_REWARD MAX_USES [EXPIRY_HOURS]')
        
context.args=parts
        return await createpromo_cmd(update,context)
    # payment proof may be sent without state only if there is an open request
    if m.text and not m.text.startswith('/'):
        await m.reply_text('Use the menu buttons or /help.',reply_markup=home_kb(u.id))

async def approve_payment(update,context,approve=True):
    if not admin(update.effective_user.id): return await update.effective_message.reply_text('⛔ Admin only.')
    if not context.args or not context.args[0].isdigit(): return await 
update.effective_message.reply_text('Usage: /approvepayment REQUEST_ID')
    pid=int(context.args[0])
    with closing(db()) as c:
        req=c.execute('SELECT * FROM payment_requests WHERE id=?',(pid,)).fetchone()
        if not req: return await update.effective_message.reply_text('Request not found.')
        if req['status'] not in ('pending','proof_submitted'): return await update.effective_message.reply_text(f'Request already {req["status"]}.')
        status='approved' if approve else 'rejected'
        c.execute('UPDATE payment_requests SET status=?,reviewed_at=?,reviewed_by=? WHERE 
id=?',(status,now(),update.effective_user.id,pid))
        if approve:
            if req['plan']=='balance': c.execute('UPDATE users SET balance=balance+? WHERE user_id=?',(req['amount'],req['user_id']))
            else:
                durations={'1h':timedelta(hours=1),'1d':timedelta(days=1),'1w':timedelta(days=7),'1m':timedelta(days=30),'1y':timedelta(days=365),'depth':timedelta(days=30),'tokens':timedelta(days=30),'regen':timedelta(days=30)}
                exp=(now_dt()+durations[req['plan']]).strftime('%Y-%m-%d %H:%M:%S UTC') if req['plan'] in durations else None
                c.execute('INSERT INTO 
subscriptions(user_id,plan,starts_at,expires_at,active,source) VALUES(?,?,?,?,1,?)',(req['user_id'],req['plan'],now(),exp,'payment'))
                if req['plan']=='depth': c.execute('UPDATE users SET search_depth=search_depth+300 WHERE user_id=?',(req['user_id'],))
                elif req['plan']=='tokens': c.execute('UPDATE users SET token_capacity=token_capacity+5000,tokens=tokens+5000 WHERE user_id=?',(req['user_id'],))
                elif req['plan']=='regen': c.execute('UPDATE users SET token_regen=token_regen+0.1 WHERE user_id=?',(req['user_id'],))
        c.commit()
    notify(req['user_id'],f'Payment request #{pid} {status}.')
    try: await 
context.bot.send_message(req['user_id'],f'Your payment request #{pid} was {status}.')
    except TelegramError: pass
    await update.effective_message.reply_text(f'Request #{pid} {status}.')
async def approvepayment_cmd(u,c): await approve_payment(u,c,True)
async def rejectpayment_cmd(u,c): await approve_payment(u,c,False)

async def callbacks(update:Update,context:ContextTypes.DEFAULT_TYPE):
    q=update.callback_query; await safe_answer(q); u=q.from_user; d=q.data or ''
    if user_row(u.id) is None: register(u.id)
    current_user=user_row(u.id)
    if current_user and 
current_user['incognito_mode'] and not admin(u.id):
        allowed={'home','search','incognito'}
        if d not in allowed and not d.startswith('search:'):
            return await safe_edit(q,'🕶 Incognito is ON. Only Search Tools are available. Use /incognito to turn it off.',home_kb(u.id))
    if d not in ('home','botstatus','faq','support') and await callback_access_blocked(q,u.id): return
    if d=='home':
        r=user_row(u.id)
        title='🕶 Incognito Mode\nOnly Search Tools are available. Use /incognito to turn Incognito off.' if r and r['incognito_mode'] and not admin(u.id) else '🏠 TelexInform Main 
Menu'
        await safe_edit(q,title,home_kb(u.id))
    elif d=='other': await safe_edit(q,'📂 Other Features\nChoose a section:',other_kb())
    elif d=='search': await search_menu(q)
    elif d.startswith('search:'):
        cat=d.split(':',1)[1]
        if cat=='file' and not active_subscription(u.id): return await safe_edit(q,'🔒 Advanced File Search is a VIP-only menu option. Subscribe to unlock access.',InlineKeyboardMarkup([[btn('🛍 Shop','shop')],[btn('⬅️ Search Tools','search')]]))
        if cat=='password': return await safe_edit(q,'🔐 Password lookup is disabled. This bot will not search for or expose credentials. Choose another 
lawful search category.',back('search'))
        context.user_data['state']='search'; context.user_data['search_category']=cat
        await safe_edit(q,f'Enter a query for {cat}. Your request will be logged; external API lookups are paused.',back('search'))
    elif d=='history':
        with closing(db()) as c: rows=c.execute('SELECT action,created_at FROM request_logs WHERE user_id=? ORDER BY id DESC LIMIT 10',(u.id,)).fetchall()
        body='\n'.join(f'• {r["created_at"]} — {r["action"]}' for r in rows) or 'No search history yet.'
        await safe_edit(q,'🧾 Your recent activity\n\n'+body,back('search'))
    elif d=='daily':
        r=user_row(u.id); last=r['last_daily_bonus']; 
eligible=True
        if last:
            try: eligible=(now_dt()-datetime.strptime(last.replace(' UTC',''),'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc))>=timedelta(hours=24)
            except ValueError: eligible=True
        if not eligible: await safe_edit(q,'🎁 Daily reward already claimed. Come back after 24 hours.',back()); return
        with closing(db()) as c: c.execute('UPDATE users SET token_capacity=MAX(token_capacity,tokens+?),tokens=tokens+?,last_daily_bonus=? WHERE user_id=?',(DAILY_REWARD,DAILY_REWARD,now(),u.id)); c.commit()
        notify(u.id,f'Daily reward claimed: +{DAILY_REWARD} tokens.')
        await safe_edit(q,f'🎁 Daily reward claimed! +{DAILY_REWARD} 
tokens.',back())
    elif d=='toprefs':
        with closing(db()) as c: rows=c.execute('SELECT referrer_id,COUNT(*) n FROM referral_rewards GROUP BY referrer_id ORDER BY n DESC LIMIT 10').fetchall()
        body='\n'.join(f'{i+1}. ID {r["referrer_id"]} — {r["n"]} referrals' for i,r in enumerate(rows)) or 'No referrals yet.'
        await safe_edit(q,'🏆 Top Referrals\n\n'+body,back())
    elif d=='redeemmenu': context.user_data['state']='redeem'; await safe_edit(q,'Send your promo code in the next message.',back())
    elif d=='account': await safe_edit(q,await account_text(u.id,u),back())
    elif d=='userinfo':
        r=user_row(u.id); await 
safe_edit(q,f'🆔 User Info\n\nID: {u.id}\nName: {u.full_name}\nUsername: @{u.username if u.username else "—"}\nRegistered: {r["first_seen"]}',back())
    elif d=='referral':
        me=await context.bot.get_me(); await safe_edit(q,f'👥 Refer & Earn\n\nhttps://t.me/{me.username}?start={u.id}\nReward: {setting("referral_reward",REFERRAL_REWARD)} tokens\nSuccessful referrals: {referrals(u.id)}',back(),disable_web_page_preview=True)
    elif d=='settings': await settings_text(q,u.id)
    elif d=='setlang': await safe_edit(q,'Choose language:',two_col([('English','en'),('Hindi','hi'),('Spanish','es'),('Arabic','ar'),
('French','fr'),('Portuguese','pt')],'lang'))
    elif d=='settz': await safe_edit(q,'Choose timezone:',two_col([('India / IST','Asia/Kolkata'),('UTC','UTC'),('London','Europe/London'),('Dubai','Asia/Dubai'),('New York','America/New_York'),('Singapore','Asia/Singapore')],'tz'))
    elif d=='setcur': await safe_edit(q,'Choose currency:',two_col([('INR ₹','INR'),('USD $','USD'),('EUR €','EUR'),('GBP £','GBP'),('AED','AED'),('CAD','CAD')],'cur'))
    elif d.startswith('lang:'): update_user(u.id,'language',d.split(':',1)[1]); await settings_text(q,u.id)
    elif d.startswith('tz:'): update_user(u.id,'timezone',d.split(':',1)[1]); await settings_text(q,u.id)
    elif d.startswith('cur:'): 
update_user(u.id,'currency',d.split(':',1)[1]); await settings_text(q,u.id)
    elif d=='toggle':
        r=user_row(u.id); update_user(u.id,'notifications_enabled',0 if r['notifications_enabled'] else 1); await settings_text(q,u.id)
    elif d=='incognito':
        r=user_row(u.id); new_value=0 if r['incognito_mode'] else 1
        update_user(u.id,'incognito_mode',new_value)
        if new_value:
            await safe_edit(q,'🕶 Incognito is ON. Main menu now shows only Search Tools. Queries are excluded from personal search history, but query details are retained in a separate admin audit log. Search and response messages are scheduled for deletion after 60 
seconds.',home_kb(u.id))
        else:
            await safe_edit(q,'✅ Incognito is OFF. All main menu sections are restored.',home_kb(u.id))
    elif d=='resetsettings':
        for f,v in [('language','en'),('timezone','UTC'),('currency','INR'),('notifications_enabled',1),('incognito_mode',0)]: update_user(u.id,f,v)
        await settings_text(q,u.id)
    elif d=='notifications':
        r=user_row(u.id)
        with closing(db()) as c: rows=c.execute('SELECT message,created_at FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 10',(u.id,)).fetchall()
        body='\n\n'.join(f'• {x["created_at"]}\n{x["message"]}' for x in rows) or 'No notifications 
yet.'
        await safe_edit(q,f'🔔 Notifications: {"ON" if r["notifications_enabled"] else "OFF"}\n\n{body}',InlineKeyboardMarkup([[btn('⚙️ Settings','settings')],[btn('⬅️ Main Menu','home')]]))
    elif d=='support': await support_text(q)
    elif d=='supportmsg': context.user_data['state']='support'; await safe_edit(q,'✉️ Send your support message in the next message.',back('support'))
    elif d=='faq': await safe_edit(q,'❓ FAQ\n\n• Tokens and referral rewards are stored in the database.\n• Promo codes can be redeemed with /redeem CODE.\n• Payments are manually reviewed.\n• API searches are paused.\n• Never share passwords or 
secrets.',back())
    elif d=='botstatus': await safe_edit(q,f'📡 Bot Status\n\nStatus: Running\nRegistered users: {user_count()}\nMaintenance: {"ON" if setting("maintenance_mode","0")=="1" else "OFF"}',back())
    elif d=='shop': await shop_menu(q)
    elif d=='balance': await balance_menu(q)
    elif d=='topupstart': context.user_data['state']='topup_amount'; await safe_edit(q,'Enter the balance top-up amount in INR (1–1,000,000).',back('balance'))
    elif d.startswith('topup:'):
        method=d.split(':',1)[1]; amount=context.user_data.pop('topup_amount',None)
        if amount is None: return await safe_edit(q,'Top-up amount expired. Start 
again.',back('balance'))
        await create_payment(q,u.id,'balance',method,amount_override=amount)
    elif d.startswith('plan:'):
        plan=d.split(':',1)[1]
        await safe_edit(q,f'Plan selected: {plan}\nChoose a payment method. The price must be configured in environment variables before a request can be created.',InlineKeyboardMarkup([[btn('UPI','pay:'+plan+':UPI'),btn('Paytm','pay:'+plan+':Paytm')],[btn('USDT','pay:'+plan+':USDT'),btn('BTC','pay:'+plan+':BTC')],[btn('⬅️ Shop','shop')]]))
    elif d.startswith('upgrade:'):
        plan=d.split(':',1)[1]
        await safe_edit(q,f'Upgrade selected: 
{plan}',InlineKeyboardMarkup([[btn('UPI',f'pay:{plan}:UPI'),btn('Paytm',f'pay:{plan}:Paytm')],[btn('USDT',f'pay:{plan}:USDT'),btn('BTC',f'pay:{plan}:BTC')],[btn('⬅️ Shop','shop')]]))
    elif d=='proofhelp':
        with closing(db()) as c: req=c.execute("SELECT id FROM payment_requests WHERE user_id=? AND status='pending' ORDER BY id DESC LIMIT 1",(u.id,)).fetchone()
        if not req: return await safe_edit(q,'No pending payment request found.',back('shop'))
        context.user_data['state']='proof'; context.user_data['payment_id']=req['id']; await safe_edit(q,f'Send the payment screenshot/document now. Include request ID #{req["id"]} in the caption if possible.',back('shop'))
    elif d.startswith('pay:'):
        _,plan,method=d.split(':',2); await 
create_payment(q,u.id,plan,method)
    elif d=='admin' or d.startswith('adm:') or d.startswith('admact:'):
        if not admin(u.id): return await safe_edit(q,'⛔ Admin only.',back())
        if d=='admin': return await safe_edit(q,'🛠 Admin Dashboard\nChoose a management section:',admin_kb())
        if d.startswith('admact:'):
            action=d.split(':',1)[1]
            context.user_data['state']='admin_user_action'; context.user_data['admin_user_action']=action
            return await safe_edit(q, f'Send Telegram ID and amount separated by a space for {action}. For ban/unban send only the ID.', admin_kb())
        action=d.split(':',1)[1]
        if 
action=='stats':
            with closing(db()) as c:
                active=c.execute("SELECT COUNT(DISTINCT user_id) n FROM request_logs WHERE created_at >= ?",((now_dt()-timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S UTC'),)).fetchone()['n']
                pending=c.execute("SELECT COUNT(*) n FROM payment_requests WHERE status IN ('pending','proof_submitted')").fetchone()['n']
            return await safe_edit(q,f'📊 Dashboard\nUsers: {user_count()}\nActive in last 7 days (logged requests): {active}\nPending payments: {pending}\nMaintenance: {setting("maintenance_mode","0")}',admin_kb())
        if action=='users':
            with closing(db()) as c: 
rows=c.execute('SELECT user_id,first_seen,tokens,balance,is_banned FROM users ORDER BY user_id DESC LIMIT 10').fetchall()
            body='\n'.join(f'{r["user_id"]} | tokens {r["tokens"]} | balance {r["balance"]:.2f} | banned {bool(r["is_banned"])}' for r in rows) or 'No users.'
            return await safe_edit(q,'👥 Latest 10 users\nID | tokens | balance | banned\n'+body+'\n\nUse /check ID, /ban ID, /unban ID, /addbalance ID AMOUNT, /addtokens ID AMOUNT.',admin_kb())
        if action=='find': context.user_data['state']='admin_find'; return await safe_edit(q,'Send the Telegram numeric ID to find.',admin_kb())
        if action=='manage': return await safe_edit(q,'🧰 User Actions\nChoose 
an action:',InlineKeyboardMarkup([[btn('➕ Add Balance','admact:balance'),btn('🪙 Add Tokens','admact:tokens')],[btn('🚫 Ban User','admact:ban'),btn('✅ Unban User','admact:unban')],[btn('🔍 Find User','adm:find'),btn('⬅️ Admin Dashboard','admin')]]))
        if action=='logs':
            with closing(db()) as c: rows=c.execute('SELECT user_id,action,created_at FROM request_logs ORDER BY id DESC LIMIT 15').fetchall()
            body='\n'.join(f'{r["created_at"]} | {r["user_id"]} | {r["action"]}' for r in rows) or 'No logged activity.'
            return await safe_edit(q,'🧾 Recent activity\n'+body,admin_kb())
        if action=='incognito':
            with closing(db()) as c: 
rows=c.execute('SELECT user_id,username,display_name,category,query_text,created_at FROM incognito_searches ORDER BY id DESC LIMIT 10').fetchall()
            body='\n\n'.join('{}\n{} ({}) | ID {}\nCategory: {}\nQuery: {}'.format(r['created_at'],r['display_name'],r['username'] or 'no username',r['user_id'],r['category'],r['query_text'][:120]) for r in rows) or 'No incognito searches recorded.'
            return await safe_edit(q,'🕶 Incognito Search Audit — latest 10\nThese details are retained separately from user search history.\n\n'+body,InlineKeyboardMarkup([[btn('⬅️ Admin Dashboard','admin')],[btn('🏠 Main Menu','home')]]))
        if action=='referrals':
            with closing(db()) as c: 
rows=c.execute('SELECT referrer_id,COUNT(*) n,SUM(reward) reward FROM referral_rewards GROUP BY referrer_id ORDER BY n DESC LIMIT 10').fetchall()
            body='\n'.join(f'{r["referrer_id"]}: {r["n"]} referrals, {r["reward"] or 0} tokens rewarded' for r in rows) or 'No referrals yet.'
            return await safe_edit(q,'👥 Referral leaderboard\n'+body,admin_kb())
        if action=='promos':
            with closing(db()) as c: rows=c.execute('SELECT code,reward,uses,max_uses,expires_at,active FROM promo_codes ORDER BY created_at DESC LIMIT 15').fetchall()
            body='\n'.join(f'{r["code"]}: reward {r["reward"]}, uses {r["uses"]}/{r["max_uses"]}, active 
{r["active"]}, expiry {r["expires_at"] or "never"}' for r in rows) or 'No promo codes. Create: /createpromo CODE REWARD MAX_USES [EXPIRY_HOURS]'
            return await safe_edit(q,'🎟 Promo Codes\n'+body,admin_kb())
        if action=='subs':
            with closing(db()) as c: rows=c.execute('SELECT user_id,plan,expires_at,active FROM subscriptions ORDER BY id DESC LIMIT 15').fetchall()
            body='\n'.join(f'user {r["user_id"]}: {r["plan"]}, expires {r["expires_at"] or "never"}, active {r["active"]}' for r in rows) or 'No subscription records.'
            return await safe_edit(q,'⭐ Recent subscriptions\n'+body,admin_kb())
        if action=='payments':
            with closing(db()) as c: 
rows=c.execute('SELECT id,user_id,plan,amount,method,status,created_at FROM payment_requests ORDER BY id DESC LIMIT 15').fetchall()
            body='\n'.join(f'#{r["id"]} user {r["user_id"]}: {r["plan"]} {r["amount"]:.2f} {r["method"]} — {r["status"]}' for r in rows) or 'No payment requests.'
            return await safe_edit(q,'💳 Payment Requests\n'+body+'\nApprove: /approvepayment ID\nReject: /rejectpayment ID',admin_kb())
        if action=='broadcast': context.user_data['state']='admin_broadcast'; return await safe_edit(q,'Send the announcement text in your next message. It will go to users with notifications enabled.',admin_kb())
        if action=='maintenance':
            value='0' if setting('maintenance_mode','0')=='1' 
else '1'; set_setting('maintenance_mode',value)
            return await safe_edit(q,f'Maintenance is now {"OFF" if value=="0" else "ON"}.',admin_kb())
        if action=='api': return await safe_edit(q,await api_status_text(),admin_kb())
        if action=='apitest': return await safe_edit(q,await api_status_text()+'\n\nNo network/API test run: API integration is paused.',admin_kb())
        if action=='backup':
            dest=f'{DB_FILE}.backup-{now_dt().strftime("%Y%m%d-%H%M%S")}'
            try:
                with closing(db()) as c: c.execute('PRAGMA 
wal_checkpoint(FULL)')
                shutil.copy2(DB_FILE,dest)
                with open(dest,'rb') as f: await q.message.reply_document(document=InputFile(f,filename=os.path.basename(dest)),caption='🗄 Database backup')
            except Exception as e: await safe_edit(q,f'Backup failed: {e}',admin_kb())
            finally:
                try: os.remove(dest)
                except OSError: pass
            return
        if action=='notifs':
            with closing(db()) as c: rows=c.execute('SELECT user_id,message,created_at FROM notifications ORDER BY id DESC LIMIT 15').fetchall()
            body='\n'.join(f'{r["created_at"]} | {r["user_id"]} | {r["message"][:80]}' for r in rows) or 'No 
notifications.'
            return await safe_edit(q,'📬 Recent notifications\n'+body,admin_kb())
        if action=='support':
            with closing(db()) as c: rows=c.execute("SELECT user_id,body,created_at FROM support_messages WHERE direction='in' ORDER BY id DESC LIMIT 10").fetchall()
            body='\n'.join(f'{r["created_at"]} | {r["user_id"]}: {r["body"][:120]}' for r in rows) or 'No support messages.'
            return await safe_edit(q,'🆘 Recent support messages\n'+body+'\nReply with /reply ID MESSAGE',admin_kb())
        if action=='commands':
            return await safe_edit(q,'📚 ADMIN COMMANDS\n/admin /stats /check ID /addbalance ID AMOUNT 
/addtokens ID AMOUNT\n/ban ID /unban ID /maintenance /backup /broadcast TEXT\n/createpromo CODE REWARD MAX_USES [EXPIRY_HOURS] /togglepromo CODE /deletepromo CODE\n/grantplan ID PLAN [DAYS] /removesub ID\n/reply ID MESSAGE /approvepayment ID /rejectpayment ID /apitest',admin_kb())
    else: await safe_edit(q,'Unknown menu action.',home_kb(u.id))
async def callback_access_blocked(q,uid):
    r=user_row(uid)
    if r and r['is_banned'] and not admin(uid): await safe_edit(q,'⛔ Your account is restricted.',back()); return True
    if setting('maintenance_mode','0')=='1' and not admin(uid): await safe_edit(q,'🛠 Bot is under 
maintenance.',back()); return True
    return False

async def health_root(request): return web.Response(text='TelexInform bot is running.')
async def health_check(request): return web.json_response({'ok':True,'service':'telexinform'})
async def post_init(app):
    webapp=web.Application(); webapp.router.add_get('/',health_root); webapp.router.add_get('/health',health_check)
    runner=web.AppRunner(webapp); await runner.setup(); site=web.TCPSite(runner,'0.0.0.0',PORT); await site.start(); app.bot_data['health_runner']=runner
async def post_shutdown(app):
    
runner=app.bot_data.get('health_runner')
    if runner: await runner.cleanup()

def main():
    if not BOT_TOKEN: raise RuntimeError('BOT_TOKEN missing. Set it in environment variables.')
    init_db()
    app=Application.builder().token(BOT_TOKEN).post_init(post_init).post_shutdown(post_shutdown).build()
    handlers=[CommandHandler('start',start),CommandHandler('help',help_cmd),CommandHandler('ping',ping),CommandHandler('id',id_cmd),CommandHandler('incognito',incognito_cmd),CommandHandler('referral',referral_cmd),CommandHandler('admin',admin_cmd),CommandHandler('stats',stats_cmd),CommandHand
ler('broadcast',broadcast_cmd),CommandHandler('check',check_cmd),CommandHandler('addbalance',addbalance_cmd),CommandHandler('addtokens',addtokens_cmd),CommandHandler('ban',ban_user),CommandHandler('unban',unban_user),CommandHandler('maintenance',maintenance_cmd),CommandHandler('backup',backup_cmd),CommandHandler('createpromo',createpromo_cmd),CommandHandler('togglepromo',togglepromo_cmd),CommandHandler('deletepromo',deletepromo_cmd),CommandHandler('grantplan',grantplan_cmd),CommandHandler('removesub',removesub_cmd),CommandHandler('redeem',redeem_cmd),CommandHandler('reply',reply_cmd),CommandHandler('apitest',apitest_cmd),CommandHandler('approvepayment',approvepayment_cmd),CommandHandler('rejectpayment',rejectpayment_cmd),CallbackQueryHandler(
callbacks),MessageHandler((filters.TEXT|filters.PHOTO|filters.Document.ALL)&~filters.COMMAND,user_message)]
    for h in handlers: app.add_handler(h)
    app.run_polling(drop_pending_updates=False)
if __name__=='__main__': main()