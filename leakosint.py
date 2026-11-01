import asyncio, hashlib, html, os, time

import httpx

URL           = os.getenv("LEAK_API_URL", "https://leakosintapi.com/")
TOKEN         = os.getenv("LEAK_API_TOKEN", "")
BOT_NAME      = os.getenv("LEAK_BOT_NAME", "")
DEFAULT_LIMIT = int(os.getenv("DEFAULT_LIMIT", "100"))
LANG          = os.getenv("RESULT_LANG", "en")
DAILY_BUDGET  = float(os.getenv("DAILY_BUDGET_USD", "0.50"))
CACHE_TTL     = int(os.getenv("CACHE_TTL", "600"))
RPS           = float(os.getenv("API_RPS", "2.5"))

class ApiError(Exception):
    pass

class BudgetExceeded(ApiError):
    pass

ERRORS = {
    "001": "Khaali request.",
    "002": "Request bahut lambi hai.",
    "003": "API token invalid — /API se naya lo.",
    "004": "Limit 100 se 10000 ke beech honi chahiye.",
    "005": "LeakOSINT balance khatam — account recharge karo.",
    "006": "Rate limit (3/sec) — thoda ruko.",
    "007": "Server busy hai.",
}

class _Bucket:
    def __init__(self, rate):
        self.rate, self.tokens, self.ts = rate, 1.0, time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self):
        async with self._lock:
            while True:
                now = time.monotonic()
                self.tokens = min(1.0, self.tokens + (now - self.ts) * self.rate)
                self.ts = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return
                await asyncio.sleep((1.0 - self.tokens) / self.rate)

_bucket = _Bucket(RPS)
_client = None
_cache = {}
_spent = {"day": time.strftime("%Y-%m-%d"), "usd": 0.0}

async def start():
    global _client
    _client = httpx.AsyncClient(timeout=60, follow_redirects=True)

async def stop():
    if _client:
        await _client.aclose()

def _roll_day():
    today = time.strftime("%Y-%m-%d")
    if _spent["day"] != today:
        _spent["day"], _spent["usd"] = today, 0.0

def complexity(query):
    if '"' in query:
        return 1
    words = [w for w in query.split() if len(w) >= 4 and not (w.isdigit() and len(w) < 6)]
    n = len(words)
    if n <= 1:
        return 1
    return 5 if n == 2 else 16 if n == 3 else 40

def estimate_cost(query, limit):
    return round(0.0002 * (5 + (limit * complexity(query)) ** 0.5), 6)

def budget_left():
    _roll_day()
    return round(DAILY_BUDGET - _spent["usd"], 6)

async def search(query, limit):
    limit = max(100, min(10000, int(limit)))
    key = hashlib.sha256(f"{query.lower()}|{limit}|{LANG}".encode()).hexdigest()

    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1], True, 0, 0.0

    est = estimate_cost(query, limit)
    if est > budget_left():
        raise BudgetExceeded(f"Aaj ka API budget (${DAILY_BUDGET}) khatam. Kal try karo.")

    body = {"token": TOKEN, "request": query, "limit": limit, "lang": LANG, "type": "json"}
    if BOT_NAME:
        body["bot_name"] = BOT_NAME

    t0 = time.perf_counter()
    try:
        async with asyncio.timeout(90):
            await _bucket.acquire()
            r = await _client.post(URL, json=body)
    except asyncio.TimeoutError:
        raise ApiError("API timeout — dobara try karo.")
    except httpx.HTTPError as e:
        raise ApiError(f"API se connect nahi hua ({type(e).__name__}).")
    ms = int((time.perf_counter() - t0) * 1000)

    if r.status_code == 429:
        raise ApiError("API rate limit — 5 sec baad try karo.")
    if r.status_code >= 500:
        raise ApiError(f"API down ({r.status_code}).")
    if r.status_code >= 400:
        raise ApiError(f"API error {r.status_code}: {r.text[:120]}")

    try:
        data = r.json()
    except ValueError:
        raise ApiError("API ne valid JSON nahi bheja.")

    code = str(data.get("Error code", "")).strip()
    if code:
        raise ApiError(ERRORS.get(code, f"API error code {code}."))

    _roll_day()
    _spent["usd"] += est

    if len(_cache) > 800:
        _cache.clear()
    _cache[key] = (time.time(), data)
    return data, False, ms, est

def render_pages(payload, max_chars=3400, max_pages=25):
    pages = []
    for db_name, info in (payload.get("List") or {}).items():
        if db_name == "No results found":
            pages.append("<b>❌ Koi result nahi mila</b>\n\nQuery badal ke try karo, ya phrase quotes mein bhejo.")
            continue
        block = f"<b>{html.escape(str(db_name))}</b>\n"
        leak = str(info.get("InfoLeak") or "").strip()
        if leak:
            block += f"{html.escape(leak)}\n\n"

        for rec in info.get("Data") or []:
            lines = [f"<b>{html.escape(str(k))}</b>: {html.escape(str(v))}"
                     for k, v in rec.items() if v not in (None, "")]
            if not lines:
                continue
            chunk = "\n".join(lines) + "\n\n"
            while len(chunk) > max_chars:
                pages.append(block + chunk[:max_chars])
                block, chunk = "", chunk[max_chars:]
            if len(block) + len(chunk) > max_chars:
                pages.append(block)
                block = chunk
            else:
                block += chunk

        if block.strip():
            pages.append(block)
        if len(pages) >= max_pages:
            pages = pages[:max_pages]
            pages.append("<i>…baaki result trim ho gaya. Exact query bhejo.</i>")
            break
    return pages or ["<b>❌ Koi result nahi mila</b>"]