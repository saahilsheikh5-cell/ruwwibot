
from telebot import TeleBot, types
import requests
import math
from statistics import mean

# ================== CONFIG ==================
BOT_TOKEN = "7638935379:AAEmLD7JHLZ36Ywh5tvmlP1F8xzrcNrym_Q"  # <-- replace before deploy
DEFAULT_COINS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
DEFAULT_FIAT = "usd"  # usd or inr for portfolio/prices (TA uses USDT market data)
# ============================================

bot = TeleBot(BOT_TOKEN)

# In-memory stores
user_portfolios = {}   # {user_id: {coingecko_id: amount}}
user_prefs = {}        # {user_id: {"fiat": "usd"|"inr"}}

# Simple common symbol -> CoinGecko id map
SYMBOL_MAP = {
    "btc": "bitcoin", "xbt": "bitcoin",
    "eth": "ethereum",
    "sol": "solana",
    "matic": "matic-network",
    "pol": "polygon-ecosystem-token",
    "ada": "cardano",
    "xrp": "ripple",
    "dot": "polkadot",
    "doge": "dogecoin",
    "shib": "shiba-inu",
    "ltc": "litecoin",
    "bch": "bitcoin-cash",
    "trx": "tron",
    "avax": "avalanche-2",
    "link": "chainlink",
    "uni": "uniswap",
    "atom": "cosmos",
    "near": "near",
    "etc": "ethereum-classic",
    "apt": "aptos",
    "arb": "arbitrum",
    "op": "optimism",
}

def get_pref(user_id, key, default):
    return user_prefs.setdefault(user_id, {}).setdefault(key, default)

def set_pref(user_id, key, value):
    user_prefs.setdefault(user_id, {})[key] = value

# ---------------- CoinGecko helpers ----------------
def resolve_coin_id(symbol_or_id: str):
    s = symbol_or_id.strip().lower()
    if s in SYMBOL_MAP.values():
        return s
    if s in SYMBOL_MAP:
        return SYMBOL_MAP[s]
    # Fallback search
    try:
        url = f"https://api.coingecko.com/api/v3/search?query={s}"
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        coins = r.json().get("coins", [])
        for c in coins:
            if c.get("symbol", "").lower() == s:
                return c.get("id")
        if coins:
            return coins[0].get("id")
    except Exception:
        pass
    return None

def fmt_fiat(v, fiat):
    if v is None:
        return "N/A"
    if fiat == "inr":
        return f"₹{v:,.2f}"
    return f"${v:,.2f}"

# ---------------- Binance TA helpers ----------------
# Fetch recent klines (candles) from Binance public API (no key needed)
def get_klines(symbol: str, interval: str, limit: int = 200):
    url = "https://api.binance.com/api/v3/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    r = requests.get(url, params=params, timeout=15)
    r.raise_for_status()
    data = r.json()
    # Each kline: [openTime, open, high, low, close, volume, ...]
    closes = [float(k[4]) for k in data]
    highs = [float(k[2]) for k in data]
    lows  = [float(k[3]) for k in data]
    return closes, highs, lows

def ema(values, period):
    if len(values) < period:
        return [None]*len(values)
    k = 2/(period+1)
    ema_vals = [None]*(period-1)
    # start with simple average
    sma = mean(values[:period])
    ema_vals.append(sma)
    for price in values[period:]:
        ema_vals.append((price - ema_vals[-1]) * k + ema_vals[-1])
    return ema_vals

def rsi(values, period=14):
    if len(values) < period + 1:
        return [None]*len(values)
    gains = [0.0]
    losses = [0.0]
    for i in range(1, len(values)):
        change = values[i] - values[i-1]
        gains.append(max(change, 0.0))
        losses.append(abs(min(change, 0.0)))
    rsis = [None]*len(values)
    avg_gain = mean(gains[1:period+1])
    avg_loss = mean(losses[1:period+1])
    rs = (avg_gain / avg_loss) if avg_loss != 0 else math.inf
    rsis[period] = 100 - (100 / (1 + rs))
    for i in range(period+1, len(values)):
        avg_gain = (avg_gain*(period-1) + gains[i]) / period
        avg_loss = (avg_loss*(period-1) + losses[i]) / period
        rs = (avg_gain / avg_loss) if avg_loss != 0 else math.inf
        rsis[i] = 100 - (100 / (1 + rs))
    return rsis

def macd(values, fast=12, slow=26, signal=9):
    ema_fast = ema(values, fast)
    ema_slow = ema(values, slow)
    macd_line = [None]*len(values)
    for i in range(len(values)):
        if ema_fast[i] is not None and ema_slow[i] is not None:
            macd_line[i] = ema_fast[i] - ema_slow[i]
    # signal line
    sig = ema([v for v in macd_line if v is not None], signal)
    signal_line = [None]*len(values)
    hist = [None]*len(values)
    # align signal to end
    # find start index where macd_line not None
    start = next((i for i,v in enumerate(macd_line) if v is not None), None)
    if start is not None:
        for j, sv in enumerate(sig):
            idx = start + j
            if idx < len(values):
                signal_line[idx] = sv
                if macd_line[idx] is not None and sv is not None:
                    hist[idx] = macd_line[idx] - sv
    return macd_line, signal_line, hist

def generate_signals_from_indicators(closes):
    # latest non-None indices
    r = rsi(closes, 14)
    macd_line, signal_line, hist = macd(closes)
    e9 = ema(closes, 9)
    e21 = ema(closes, 21)
    last = len(closes) - 1

    latest_price = closes[-1]
    sigs = []

    # RSI
    rsi_val = next((r[i] for i in range(last, -1, -1) if r[i] is not None), None)
    if rsi_val is not None:
        if rsi_val < 30: sigs.append("🟢 RSI oversold (<30) • BUY bias")
        elif rsi_val > 70: sigs.append("🔴 RSI overbought (>70) • SELL bias")
        else: sigs.append("⚪ RSI neutral • HOLD")

    # EMA crossover
    e9v = next((e9[i] for i in range(last, -1, -1) if e9[i] is not None), None)
    e21v = next((e21[i] for i in range(last, -1, -1) if e21[i] is not None), None)
    if e9v is not None and e21v is not None:
        if e9v > e21v: sigs.append("🟢 EMA(9) > EMA(21) • short-term uptrend")
        elif e9v < e21v: sigs.append("🔴 EMA(9) < EMA(21) • short-term downtrend")

    # MACD cross
    macd_v = next((macd_line[i] for i in range(last, -1, -1) if macd_line[i] is not None), None)
    signal_v = next((signal_line[i] for i in range(last, -1, -1) if signal_line[i] is not None), None)
    if macd_v is not None and signal_v is not None:
        if macd_v > signal_v: sigs.append("🟢 MACD above signal • bullish momentum")
        elif macd_v < signal_v: sigs.append("🔴 MACD below signal • bearish momentum")

    summary = "\n".join(sigs) if sigs else "No indicators available."
    return latest_price, rsi_val, e9v, e21v, macd_v, signal_v, summary

# ================== COMMANDS ==================
@bot.message_handler(commands=['start'])
def start_cmd(message):
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📊 Portfolio", callback_data="portfolio"))
    markup.add(types.InlineKeyboardButton("📈 Prices", callback_data="prices"))
    markup.add(types.InlineKeyboardButton("🚀 Top Movers", callback_data="movers"))
    markup.add(types.InlineKeyboardButton("📉 Signals / TA", callback_data="ta_home"))
    markup.add(types.InlineKeyboardButton("⚙️ Settings", callback_data="settings"))
    markup.add(types.InlineKeyboardButton("ℹ️ About", callback_data="about"))
    welcome = (f"👋 Hi *{message.from_user.first_name}*!\n\n"
               "Welcome to *SaahilCryptoBot* 🚀\n"
               "Use the buttons below or try /help.")
    bot.send_message(message.chat.id, welcome, parse_mode="Markdown", reply_markup=markup)

@bot.message_handler(commands=['help'])
def help_cmd(message):
    bot.reply_to(message, (
        "🤖 *Commands*\n"
        "/start — open dashboard\n"
        "/help — this help\n"
        "/addcoin <symbol|id> <amount> — add to portfolio\n"
        "/removecoin <symbol|id> — remove from portfolio\n"
        "/setfiat <usd|inr> — switch currency\n"
        "/portfolio — show your portfolio\n"
        "/ta <symbol> <interval> — quick TA (e.g., /ta btc 15m)"
    ), parse_mode="Markdown")

@bot.message_handler(commands=['setfiat'])
def setfiat_cmd(message):
    try:
        _, fiat = message.text.split()
        fiat = fiat.lower()
        if fiat not in ("usd","inr"): raise ValueError()
        set_pref(message.from_user.id, "fiat", fiat)
        bot.reply_to(message, f"✅ Currency set to {fiat.upper()}")
    except Exception:
        bot.reply_to(message, "❌ Usage: /setfiat <usd|inr>")

@bot.message_handler(commands=['portfolio'])
def portfolio_cmd(message):
    show_portfolio(message.chat.id, message.from_user.id)

@bot.message_handler(commands=['addcoin'])
def addcoin_cmd(message):
    try:
        _, sym, amt = message.text.split()
        amt = float(amt)
        coin_id = resolve_coin_id(sym)
        if not coin_id:
            bot.reply_to(message, f"❌ Couldn't resolve coin: {sym}")
            return
        pf = user_portfolios.setdefault(message.from_user.id, {})
        pf[coin_id] = pf.get(coin_id, 0) + amt
        bot.reply_to(message, f"✅ Added {amt} {sym.upper()} ({coin_id}) to your portfolio.")
    except Exception:
        bot.reply_to(message, "❌ Usage: /addcoin <symbol|id> <amount>")

@bot.message_handler(commands=['removecoin'])
def removecoin_cmd(message):
    try:
        _, sym = message.text.split()
        coin_id = resolve_coin_id(sym) or sym.lower()
        pf = user_portfolios.setdefault(message.from_user.id, {})
        if coin_id in pf:
            del pf[coin_id]
            bot.reply_to(message, f"✅ Removed {sym.upper()} ({coin_id}) from portfolio.")
        else:
            bot.reply_to(message, f"❌ {sym.upper()} not found in your portfolio.")
    except Exception:
        bot.reply_to(message, "❌ Usage: /removecoin <symbol|id>")

@bot.message_handler(commands=['ta'])
def ta_quick_cmd(message):
    try:
        _, sym, interval = message.text.split()
        symbol = sym.upper()
        if not symbol.endswith("USDT"):
            symbol += "USDT"
        text = run_ta(symbol, interval)
        bot.reply_to(message, text, parse_mode="Markdown")
    except Exception:
        bot.reply_to(message, "❌ Usage: /ta <symbol> <interval> (1m,5m,15m,1h). Example: /ta btc 15m")

# --------------- Inline navigation ---------------
@bot.callback_query_handler(func=lambda c: True)
def on_button(c):
    if c.data == "portfolio":
        show_portfolio(c.message.chat.id, c.from_user.id)
    elif c.data == "prices":
        send_prices(c.message.chat.id, c.from_user.id)
    elif c.data == "movers":
        send_top_movers(c.message.chat.id)
    elif c.data == "settings":
        show_settings(c.message.chat.id, c.from_user.id)
    elif c.data == "about":
        bot.send_message(c.message.chat.id, "ℹ️ Tracks portfolio, prices, movers & gives simple TA signals. Educational only, not financial advice.")
    elif c.data == "ta_home":
        ta_home(c.message.chat.id)
    elif c.data.startswith("ta_coin_"):
        coin = c.data.replace("ta_coin_", "")
        ta_timeframe_menu(c.message.chat.id, coin)
    elif c.data.startswith("ta_run_"):
        _, symbol, interval = c.data.split("|")
        text = run_ta(symbol, interval)
        bot.send_message(c.message.chat.id, text, parse_mode="Markdown")

def ta_home(chat_id):
    mk = types.InlineKeyboardMarkup()
    mk.add(types.InlineKeyboardButton("BTC/USDT", callback_data="ta_coin_BTCUSDT"))
    mk.add(types.InlineKeyboardButton("ETH/USDT", callback_data="ta_coin_ETHUSDT"))
    mk.add(types.InlineKeyboardButton("SOL/USDT", callback_data="ta_coin_SOLUSDT"))
    bot.send_message(chat_id, "📉 *Technical Analysis*\nChoose a market:", parse_mode="Markdown", reply_markup=mk)

def ta_timeframe_menu(chat_id, symbol):
    mk = types.InlineKeyboardMarkup()
    for tf in ["1m","5m","15m","1h"]:
        mk.add(types.InlineKeyboardButton(tf, callback_data=f"ta_run_|{symbol}|{tf}"))
    bot.send_message(chat_id, f"Select timeframe for *{symbol}*:", parse_mode="Markdown", reply_markup=mk)

def run_ta(symbol: str, interval: str):
    try:
        closes, highs, lows = get_klines(symbol, interval, limit=300)
        last_price, rsi_v, e9v, e21v, macd_v, signal_v, summary = generate_signals_from_indicators(closes)
        rsi_txt = f"{rsi_v:.2f}" if rsi_v is not None else "N/A"
        e9_txt = f"{e9v:.2f}" if e9v is not None else "N/A"
        e21_txt = f"{e21v:.2f}" if e21v is not None else "N/A"
        macd_txt = f"{macd_v:.4f}" if macd_v is not None else "N/A"
        sig_txt = f"{signal_v:.4f}" if signal_v is not None else "N/A"
        text = (
            f"📉 *TA — {symbol} ({interval})*\n"
            f"Last price: **{last_price:.4f}**\n"
            f"RSI(14): **{rsi_txt}**\n"
            f"EMA(9): **{e9_txt}**  |  EMA(21): **{e21_txt}**\n"
            f"MACD: **{macd_txt}**  |  Signal: **{sig_txt}**\n\n"
            f"{summary}\n\n"
            "_Note: Signals are simplified and for education only._"
        )
        return text
    except Exception as e:
        return f"⚠️ TA error for {symbol} {interval}: {e}"

# --------------- Features: Portfolio / Prices / Movers ---------------
def show_portfolio(chat_id, user_id):
    pf = user_portfolios.get(user_id, {})
    if not pf:
        bot.send_message(chat_id, "📊 Your portfolio is empty. Add coins with:\n/addcoin btc 0.1\n/addcoin eth 1.5")
        return
    fiat = get_pref(user_id, "fiat", DEFAULT_FIAT)
    ids = ",".join(pf.keys())
    try:
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies={fiat}"
        prices = requests.get(url, timeout=15).json()
        total = 0.0
        lines = []
        for coin_id, amt in pf.items():
            p = prices.get(coin_id, {}).get(fiat)
            if p is None:
                lines.append(f"- {coin_id}: price unavailable")
                continue
            value = p * amt
            total += value
            lines.append(f"- {coin_id}: {amt} → {fmt_fiat(value, fiat)}")
        msg = "📊 *Your Portfolio*\n\n" + "\n".join(lines) + f"\n\n💰 *Total*: {fmt_fiat(total, fiat)}"
        bot.send_message(chat_id, msg, parse_mode="Markdown")
    except Exception as e:
        bot.send_message(chat_id, f"⚠️ Error fetching portfolio: {e}")

def send_prices(chat_id, user_id):
    fiat = get_pref(user_id, "fiat", DEFAULT_FIAT)
    try:
        url = f"https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana&vs_currencies={fiat}"
        res = requests.get(url, timeout=15).json()
        btc = res.get("bitcoin", {}).get(fiat)
        eth = res.get("ethereum", {}).get(fiat)
        sol = res.get("solana", {}).get(fiat)
        msg = ("📈 *Live Prices*\n\n"
               f"₿ BTC: {fmt_fiat(btc, fiat)}\n"
               f"Ξ ETH: {fmt_fiat(eth, fiat)}\n"
               f"◎ SOL: {fmt_fiat(sol, fiat)}")
        bot.send_message(chat_id, msg, parse_mode="Markdown")
    except Exception as e:
        bot.send_message(chat_id, f"⚠️ Error fetching prices: {e}")

def send_top_movers(chat_id):
    try:
        url = "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=50&page=1&sparkline=false&price_change_percentage=24h"
        coins = requests.get(url, timeout=20).json()
        coins = [c for c in coins if c.get("price_change_percentage_24h") is not None]
        top5 = sorted(coins, key=lambda c: c["price_change_percentage_24h"], reverse=True)[:5]
        bot5 = sorted(coins, key=lambda c: c["price_change_percentage_24h"])[:5]
        msg = "🚀 *Top Gainers (24h)*\n"
        for c in top5:
            msg += f"{c['name']} ({c['symbol'].upper()}): {c['price_change_percentage_24h']:.2f}%\n"
        msg += "\n🔻 *Top Losers (24h)*\n"
        for c in bot5:
            msg += f"{c['name']} ({c['symbol'].upper()}): {c['price_change_percentage_24h']:.2f}%\n"
        bot.send_message(chat_id, msg, parse_mode="Markdown")
    except Exception as e:
        bot.send_message(chat_id, f"⚠️ Error fetching movers: {e}")

def show_settings(chat_id, user_id):
    fiat = get_pref(user_id, "fiat", DEFAULT_FIAT)
    mk = types.InlineKeyboardMarkup()
    mk.add(types.InlineKeyboardButton("USD", callback_data="set_usd"))
    mk.add(types.InlineKeyboardButton("INR", callback_data="set_inr"))
    bot.send_message(chat_id, f"⚙️ *Settings*\nCurrent currency: {fiat.upper()}", parse_mode="Markdown", reply_markup=mk)

@bot.callback_query_handler(func=lambda c: c.data in ("set_usd","set_inr"))
def set_currency(c):
    new = "usd" if c.data == "set_usd" else "inr"
    set_pref(c.from_user.id, "fiat", new)
    bot.answer_callback_query(c.id, f"Currency set to {new.upper()}")
    show_settings(c.message.chat.id, c.from_user.id)

# --------------- START BOT ---------------
if __name__ == "__main__":
    bot.infinity_polling()
