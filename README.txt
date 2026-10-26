Telegram bot for Render Web Service

Render settings:
- Build Command: pip install -r requirements.txt
- Start Command: python bot.py
- Environment variable: BOT_TOKEN = your Telegram bot token
- Use Render's automatically assigned PORT; bot.py reads it automatically.

Test:
- Open your Render service URL or append /health. It should return JSON status=ok.
- In Telegram, test /start, /help, and /ping.

Important:
1. Only ONE process can poll a given bot token. Stop any other Render service,
   VPS process, Termux session, or local script using this same token. A
   'Conflict: terminated by other getUpdates request' error means another
   poller is active.
2. Render Free Web Services may sleep after inactivity; this is not a guarantee
   of uninterrupted 24/7 polling. The HTTP endpoint addresses the missing-port
   scan but does not keep the free service permanently awake.
3. If your token appeared in a screenshot or was shared publicly, revoke it via
   @BotFather and put the new token in Render's BOT_TOKEN environment variable.
