#!/usr/bin/env python3
"""
Claude Gold Sniper (CGS) - free Telegram bot.

Every run it:
  1. downloads 15-minute gold candles (Yahoo Finance, gold futures GC=F, free, no key),
  2. runs the same rules as the TradingView indicator "Claude Gold Sniper" v4
     (SMC break + Elliott wave 2 + Fibonacci golden zone + SK zones + trend + RSI),
  3. sends NEW signals and trade results to your Telegram.

Only the Python standard library is used, so nothing needs installing.

Settings come from environment variables (set them in the GitHub workflow file):
  TELEGRAM_BOT_TOKEN  your bot token from @BotFather   (GitHub secret, required)
  TELEGRAM_CHAT_ID    optional - found automatically after you send your bot a message
  MONEY=20  ACCOUNT=Cent  RISK_PCT=1  SK_NEED=3

Commands:
  python3 cgs_bot.py          normal run (used by GitHub)
  python3 cgs_bot.py --dry    print signals for the last days, send nothing
  python3 cgs_bot.py --test   send a test message to Telegram

This is a learning tool, not financial advice. Always use the Stop. Practise on demo first.
"""
import base64
import hashlib
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------- settings
def env_float(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


MONEY = env_float("MONEY", 20)
ACCOUNT = (os.environ.get("ACCOUNT") or "Cent").strip().capitalize()
RISK_PCT = env_float("RISK_PCT", 1)
SK_NEED = int(env_float("SK_NEED", 3))  # 3 = all SK zones: tested best (fewer, cleaner trades)
SYMBOL = os.environ.get("SYMBOL") or "GC=F"

def env_on(name, default):
    return (os.environ.get(name) or default).strip().lower() in ("1", "true", "yes", "on")


# Timeframes the bot checks. session: "ok" = London or New York open,
# "best" = London and New York both open, "any" = any time.
def env_session(name, default):
    v = (os.environ.get(name) or default).strip().lower()
    return v if v in ("ok", "best", "any") else default


PROFILES = {
    "1h": dict(interval="60m", sec=60 * 60, range="60d", label="1h",
               session=env_session("SESSION_1H", "any")),
    "15m": dict(interval="15m", sec=15 * 60, range="30d", label="15m",
                session=env_session("SESSION_15M", "ok")),
    "5m": dict(interval="5m", sec=5 * 60, range="10d", label="5m quick",
               session=env_session("SESSION_5M", "best")),
}
TIMEFRAMES = [x.strip() for x in (os.environ.get("TIMEFRAMES") or "1h,15m,5m").split(",")
              if x.strip() in PROFILES]
MIN_RR = 1.5
SK_ON = True
USE_REV = True
EMA_LEN, FAST_LEN, RSI_LEN, SWING, ATR_LEN = 50, 9, 14, 5, 14
ATR_BUF, MAX_RISK, MAX_AGE = 0.3, 3.0, 150

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "state.json")
IST = ZoneInfo("Asia/Kolkata")
LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0 (cgs-gold-bot)"}


# ---------------------------------------------------------------- data
def fetch_bars(prof):
    """Closed candles of one timeframe, oldest first: list of (open_time_utc, o, h, l, c)."""
    sec = prof["sec"]
    sym = urllib.parse.quote(SYMBOL)
    last_err = None
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{sym}?interval={prof['interval']}&range={prof['range']}"
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.load(r)
                res = data["chart"]["result"][0]
                q = res["indicators"]["quote"][0]
                now = time.time()
                bars = []
                for i, t in enumerate(res["timestamp"]):
                    o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                    if None in (o, h, l, c):
                        continue
                    if t % sec != 0 or t + sec > now:
                        continue  # still-forming candle
                    bars.append((t, o, h, l, c))
                if len(bars) < 300:
                    raise RuntimeError(f"only {len(bars)} candles received")
                return bars
            except Exception as e:  # noqa: BLE001
                last_err = e
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"could not download gold prices: {last_err}")


# ---------------------------------------------------------------- indicators (same maths as TradingView)
def sma_seeded(values, n, alpha):
    out = [None] * len(values)
    prev = None
    window = []
    for i, v in enumerate(values):
        if v is None:
            continue
        if prev is None:
            window.append(v)
            if len(window) == n:
                prev = sum(window) / n
                out[i] = prev
        else:
            prev = alpha * v + (1 - alpha) * prev
            out[i] = prev
    return out


def ema(values, n):
    return sma_seeded(values, n, 2 / (n + 1))


def rma(values, n):
    return sma_seeded(values, n, 1 / n)


def rsi(closes, n):
    ups, dns = [None], [None]
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        ups.append(max(ch, 0.0))
        dns.append(max(-ch, 0.0))
    up, dn = rma(ups, n), rma(dns, n)
    out = []
    for u, d in zip(up, dn):
        if u is None or d is None:
            out.append(None)
        elif d == 0:
            out.append(100.0)
        elif u == 0:
            out.append(0.0)
        else:
            out.append(100 - 100 / (1 + u / d))
    return out


def atr(highs, lows, closes, n):
    tr = []
    for i in range(len(closes)):
        if i == 0:
            tr.append(highs[i] - lows[i])
        else:
            pc = closes[i - 1]
            tr.append(max(highs[i] - lows[i], abs(highs[i] - pc), abs(lows[i] - pc)))
    return rma(tr, n)


def in_session(t, tz, start_h, end_h):
    local = datetime.fromtimestamp(t, tz)
    return start_h <= local.hour < end_h


# ---------------------------------------------------------------- the CGS rules
def lot_for(stop_dist):
    per_lot = 0.01 if ACCOUNT == "Cent" else 1.0
    risk_money = MONEY * RISK_PCT / 100
    return math.floor(risk_money / (stop_dist * per_lot)) / 100


def gt(a, b):
    return a is not None and b is not None and a > b


def run_rules(bars, session="ok"):
    """Replays the indicator bar by bar. Returns (events, status of the last bar)."""
    T = [b[0] for b in bars]
    O = [b[1] for b in bars]
    H = [b[2] for b in bars]
    L = [b[3] for b in bars]
    C = [b[4] for b in bars]
    slow, fast = ema(C, EMA_LEN), ema(C, FAST_LEN)
    rs, at = rsi(C, RSI_LEN), atr(H, L, C, ATR_LEN)

    s = dict(lastHill=None, lastHillBar=None, hillLow=None, hillUsed=False,
             lastValley=None, lastValleyBar=None, valleyHigh=None, valleyUsed=False,
             upFvgT=None, upFvgB=None, upFvgAt=None, dnFvgT=None, dnFvgB=None, dnFvgAt=None,
             lastBearH=None, lastBearL=None, lastBearBar=None,
             lastBullH=None, lastBullL=None, lastBullBar=None)
    b = dict(state=0, w1s=None, w1sBar=None, w1e=None, w1eBar=None, w2=None, w2Bar=None,
             bos=None, bosAt=None, bc=False, obT=None, obB=None, fvgT=None, fvgB=None)
    sl_ = dict(b)  # sell story
    trade = dict(dir=0, ent=None, sl=None, tp=None, tp2=None, lot=None, entryBar=None)
    events = []
    status = {}

    for i in range(len(bars)):
        hi, lo, cl, op = H[i], L[i], C[i], O[i]
        # ---- hills and valleys (pivots confirmed SWING bars later)
        if i >= 2 * SWING:
            c = i - SWING
            left_h = H[c - SWING:c]
            right_h = H[c + 1:i + 1]
            if all(H[c] > x for x in left_h) and all(H[c] >= x for x in right_h):
                s["lastHill"], s["lastHillBar"], s["hillLow"], s["hillUsed"] = H[c], c, L[c], False
            left_l = L[c - SWING:c]
            right_l = L[c + 1:i + 1]
            if all(L[c] < x for x in left_l) and all(L[c] <= x for x in right_l):
                s["lastValley"], s["lastValleyBar"], s["valleyHigh"], s["valleyUsed"] = L[c], c, H[c], False
        # ---- SMC break of structure
        bos_up = (not s["hillUsed"]) and s["lastHill"] is not None and cl > s["lastHill"]
        bos_dn = (not s["valleyUsed"]) and s["lastValley"] is not None and cl < s["lastValley"]
        if bos_up:
            s["hillUsed"] = True
        if bos_dn:
            s["valleyUsed"] = True
        # ---- SK fair value gaps
        if i >= 2 and lo > H[i - 2]:
            s["upFvgT"], s["upFvgB"], s["upFvgAt"] = lo, H[i - 2], i - 1
        if i >= 2 and hi < L[i - 2]:
            s["dnFvgT"], s["dnFvgB"], s["dnFvgAt"] = L[i - 2], hi, i - 1

        # ---- BUY story
        if bos_up and s["lastValley"] is not None and s["lastValley"] < hi:
            use_bear = s["lastBearBar"] is not None and s["lastBearBar"] >= s["lastValleyBar"]
            b.update(state=1, w1s=s["lastValley"], w1sBar=s["lastValleyBar"], w1e=hi, w1eBar=i,
                     w2=None, w2Bar=None, bos=s["lastHill"], bosAt=i, bc=False,
                     obT=s["lastBearH"] if use_bear else s["valleyHigh"],
                     obB=s["lastBearL"] if use_bear else s["lastValley"], fvgT=None, fvgB=None)
            if s["upFvgAt"] is not None and s["upFvgAt"] >= s["lastValleyBar"]:
                b["fvgT"], b["fvgB"] = s["upFvgT"], s["upFvgB"]
            sl_["state"] = 0
        elif b["state"] == 1:
            if not b["bc"] and i <= b["bosAt"] + 3 and cl > b["bos"]:
                b["bc"] = True
            if hi > b["w1e"]:
                b["w1e"], b["w1eBar"], b["w2"], b["w2Bar"] = hi, i, None, None
                if s["upFvgAt"] is not None and s["upFvgAt"] >= b["w1sBar"]:
                    b["fvgT"], b["fvgB"] = s["upFvgT"], s["upFvgB"]
            elif b["w2"] is None or lo < b["w2"]:
                b["w2"], b["w2Bar"] = lo, i
            if lo <= b["w1s"] or i - b["bosAt"] > MAX_AGE:
                b["state"] = 0
        # ---- SELL story
        if bos_dn and s["lastHill"] is not None and s["lastHill"] > lo:
            use_bull = s["lastBullBar"] is not None and s["lastBullBar"] >= s["lastHillBar"]
            sl_.update(state=1, w1s=s["lastHill"], w1sBar=s["lastHillBar"], w1e=lo, w1eBar=i,
                       w2=None, w2Bar=None, bos=s["lastValley"], bosAt=i, bc=False,
                       obT=s["lastBullH"] if use_bull else s["lastHill"],
                       obB=s["lastBullL"] if use_bull else s["hillLow"], fvgT=None, fvgB=None)
            if s["dnFvgAt"] is not None and s["dnFvgAt"] >= s["lastHillBar"]:
                sl_["fvgT"], sl_["fvgB"] = s["dnFvgT"], s["dnFvgB"]
            b["state"] = 0
        elif sl_["state"] == 1:
            if not sl_["bc"] and i <= sl_["bosAt"] + 3 and cl < sl_["bos"]:
                sl_["bc"] = True
            if lo < sl_["w1e"]:
                sl_["w1e"], sl_["w1eBar"], sl_["w2"], sl_["w2Bar"] = lo, i, None, None
                if s["dnFvgAt"] is not None and s["dnFvgAt"] >= sl_["w1sBar"]:
                    sl_["fvgT"], sl_["fvgB"] = s["dnFvgT"], s["dnFvgB"]
            elif sl_["w2"] is None or hi > sl_["w2"]:
                sl_["w2"], sl_["w2Bar"] = hi, i
            if hi >= sl_["w1s"] or i - sl_["bosAt"] > MAX_AGE:
                sl_["state"] = 0
        # ---- remember last down / up candle (order blocks)
        if cl < op:
            s["lastBearH"], s["lastBearL"], s["lastBearBar"] = hi, lo, i
        if cl > op:
            s["lastBullH"], s["lastBullL"], s["lastBullBar"] = hi, lo, i

        # ---- Fibonacci + SK + the 6 checks
        a = at[i]
        b_on, s_on = b["state"] == 1, sl_["state"] == 1
        bF50 = bF78 = sF50 = sF78 = None
        if b["w1e"] is not None and b["w1s"] is not None:
            ln = b["w1e"] - b["w1s"]
            bF50, bF78 = b["w1e"] - 0.5 * ln, b["w1e"] - 0.786 * ln
        if sl_["w1e"] is not None and sl_["w1s"] is not None:
            ln = sl_["w1s"] - sl_["w1e"]
            sF50, sF78 = sl_["w1e"] + 0.5 * ln, sl_["w1e"] + 0.786 * ln
        bw2, sw2 = b["w2"], sl_["w2"]
        b_fvg = b_on and bw2 is not None and b["fvgT"] is not None and bw2 <= b["fvgT"]
        b_ob = (b_on and bw2 is not None and b["obT"] is not None and a is not None
                and bw2 <= b["obT"] and bw2 >= b["obB"] - 0.5 * a)
        s_fvg = s_on and sw2 is not None and sl_["fvgB"] is not None and sw2 >= sl_["fvgB"]
        s_ob = (s_on and sw2 is not None and sl_["obB"] is not None and a is not None
                and sw2 >= sl_["obB"] and sw2 <= sl_["obT"] + 0.5 * a)
        b_sk = int(b_on and b["bc"]) + int(b_fvg) + int(b_ob)
        s_sk = int(s_on and sl_["bc"]) + int(s_fvg) + int(s_ob)

        trend_up = i >= 3 and gt(slow[i], slow[i - 3])
        trend_dn = i >= 3 and gt(slow[i - 3], slow[i])
        r = rs[i]
        b_checks = [trend_up, b_on,
                    b_on and bw2 is not None and bF50 is not None and bF78 <= bw2 <= bF50,
                    b_on and bw2 is not None and bw2 > b["w1s"],
                    (not SK_ON) or b_sk >= SK_NEED,
                    r is not None and r > 50]
        s_checks = [trend_dn, s_on,
                    s_on and sw2 is not None and sF50 is not None and sF50 <= sw2 <= sF78,
                    s_on and sw2 is not None and sw2 < sl_["w1s"],
                    (not SK_ON) or s_sk >= SK_NEED,
                    r is not None and r < 50]

        t = T[i]
        in_london = in_session(t, LONDON, 8, 17)
        in_ny = in_session(t, NEW_YORK, 8, 12)
        time_ok = (session == "any" or (session == "ok" and (in_london or in_ny))
                   or (session == "best" and in_london and in_ny))
        cross_up = i >= 1 and gt(cl, fast[i]) and fast[i - 1] is not None and C[i - 1] <= fast[i - 1]
        cross_dn = i >= 1 and fast[i] is not None and cl < fast[i] and gt(C[i - 1], fast[i - 1])
        buy_sig = all(b_checks) and cross_up and cl > op and time_ok
        sell_sig = all(s_checks) and cross_dn and cl < op and time_ok

        # ---- A) is the open trade finished?
        if trade["dir"] != 0 and i > trade["entryBar"]:
            d = trade["dir"]
            hit_stop = hi >= trade["sl"] if d == -1 else lo <= trade["sl"]
            hit_tgt = lo <= trade["tp"] if d == -1 else hi >= trade["tp"]
            rev = USE_REV and ((d == 1 and bos_dn) or (d == -1 and bos_up))
            if hit_stop or hit_tgt or rev:
                win = False if hit_stop else True if hit_tgt else (cl - trade["ent"]) * d > 0
                px = trade["sl"] if hit_stop else trade["tp"] if hit_tgt else cl
                kind = "LOSS" if hit_stop else "WIN" if hit_tgt else "EXIT"
                events.append(dict(t=t, kind=kind, dir=d, win=win, price=px, entry=trade["ent"]))
                trade["dir"] = 0

        # ---- B) new signal?
        if trade["dir"] == 0 and (buy_sig or sell_sig) and a is not None:
            d = 1 if buy_sig else -1
            st = b if d == 1 else sl_
            ln = abs(st["w1e"] - st["w1s"])
            e = cl
            stop = st["w2"] - d * a * ATR_BUF
            risk = abs(e - stop)
            t1 = st["w2"] + d * 1.0 * ln
            t2 = st["w2"] + d * 1.618 * ln
            reward = d * (t1 - e)
            if risk > 0 and risk <= MAX_RISK * a and reward >= MIN_RR * risk:
                lot = lot_for(risk)
                trade.update(dir=d, ent=e, sl=stop, tp=t1, tp2=t2, lot=lot, entryBar=i)
                sk_n = b_sk if d == 1 else s_sk
                events.append(dict(t=t, kind="BUY" if d == 1 else "SELL", dir=d, entry=e, sl=stop,
                                   tp=t1, tp2=t2, lot=lot, sk=sk_n,
                                   bc=(b if d == 1 else sl_)["bc"],
                                   fvg=b_fvg if d == 1 else s_fvg, ob=b_ob if d == 1 else s_ob))
                if d == 1:
                    b["state"] = 0
                else:
                    sl_["state"] = 0

        if i == len(bars) - 1:
            status = dict(t=t, close=cl, trend="UP" if trend_up else "DOWN" if trend_dn else "SIDEWAYS",
                          time_ok=in_london or in_ny, buy=sum(map(bool, b_checks)),
                          sell=sum(map(bool, s_checks)), in_trade=trade["dir"])
    return events, status


# ---------------------------------------------------------------- messages
def p(x):
    return f"{x:,.2f}"


def ist(t, sec=15 * 60):
    return datetime.fromtimestamp(t + sec, IST).strftime("%a %d %b %H:%M IST")


def lot_text(l):
    return f"{l:.2f}" if l >= 0.01 else "too risky - skip"


def message_for(ev, prof):
    sec, tf = prof["sec"], prof["label"]
    when = ist(ev["t"], sec)
    if ev["kind"] in ("BUY", "SELL"):
        d = ev["dir"]
        word = "BUY" if d == 1 else "SELL"
        head = f"{'🟢' if d == 1 else '🔴'} CGS {word} GOLD ({tf})"
        stop_d = abs(ev["entry"] - ev["sl"])
        tgt_d = abs(ev["tp"] - ev["entry"])
        zones = " ".join(n for n, ok in (("BC", ev["bc"]), ("FVG", ev["fvg"]), ("OB", ev["ob"])) if ok)
        stars = "⭐" * ev["sk"] if ev["sk"] else "-"
        return (
            f"{head}\n"
            f"Candle closed: {when}\n\n"
            f"Stop:   ${stop_d:.2f} {'below' if d == 1 else 'above'} your entry\n"
            f"Target: ${tgt_d:.2f} {'above' if d == 1 else 'below'} your entry\n"
            f"Lot:    {lot_text(ev['lot'])} ({ACCOUNT}, {RISK_PCT:g}% of ${MONEY:g})\n"
            f"SK:     {stars} {zones}\n\n"
            f"Futures prices (GC=F): entry {p(ev['entry'])}, stop {p(ev['sl'])}, "
            f"target {p(ev['tp'])}, big target {p(ev['tp2'])}\n\n"
            "How to use: Exness gold price is different from futures. "
            "Open the trade at the Exness price, then set Stop and Target using the $ distances above.\n"
            "Skip it if big US news is due in the next 30 minutes."
        )
    d = "BUY" if ev["dir"] == 1 else "SELL"
    if ev["kind"] == "WIN":
        return f"✔ CGS {d} ({tf}) hit the TARGET (win)\n{when}"
    if ev["kind"] == "LOSS":
        return f"✖ CGS {d} ({tf}) hit the STOP (small loss)\n{when}"
    word = "in profit" if ev["win"] else "at a small loss"
    return (f"↩ CGS EXIT EARLY ({tf}): price broke the other way.\n"
            f"Close your {d} trade now ({word}).\n{when}")


# ---------------------------------------------------------------- telegram
def tg(method, token, params=None):
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params or {}).encode()
    req = urllib.request.Request(url, data=data, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def find_chat_id(token):
    res = tg("getUpdates", token).get("result", [])
    print(f"Telegram updates waiting for the bot: {len(res)}")
    for upd in reversed(res):
        for key in ("message", "edited_message", "channel_post", "my_chat_member"):
            chat = (upd.get(key) or {}).get("chat", {})
            if "id" in chat:
                return str(chat["id"])
    return None


KEYBOARD = json.dumps({"keyboard": [[{"text": "5m ON"}, {"text": "5m OFF"}], [{"text": "Status"}]],
                       "resize_keyboard": True, "is_persistent": True})
COMMANDS = json.dumps([{"command": "5m_on", "description": "Start 5m quick signals"},
                       {"command": "5m_off", "description": "Stop 5m quick signals"},
                       {"command": "status", "description": "What is ON now"}])


def read_commands(token, chat_id, state):
    """Return the switch words you sent the bot since the last check (oldest first)."""
    params = {"timeout": 0, "allowed_updates": json.dumps(["message"])}
    if "upd" in state:
        params["offset"] = state["upd"] + 1
    try:
        res = tg("getUpdates", token, params).get("result", [])
    except Exception as e:  # noqa: BLE001
        print("could not read Telegram commands:", e)
        return []
    words = []
    for upd in res:
        state["upd"] = max(state.get("upd", 0), upd["update_id"])
        msg = upd.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(chat_id):
            continue  # only you can switch your bot
        w = (msg.get("text") or "").strip().lower().lstrip("/").replace("_", " ").split("@")[0]
        if w in ("5m on", "5m off", "status", "start", "help"):
            words.append(w)
    return words


def bot_name(token):
    try:
        return "@" + tg("getMe", token)["result"]["username"]
    except Exception:  # noqa: BLE001
        return "your bot"


def _pad(token, n):
    out = b""
    i = 0
    while len(out) < n:
        out += hashlib.sha256(f"{token}:{i}".encode()).digest()
        i += 1
    return out[:n]


def seal(token, text):
    """Hide the chat id in the public repo. Only the bot token can read it back."""
    raw = text.encode()
    return base64.urlsafe_b64encode(bytes(a ^ b for a, b in zip(raw, _pad(token, len(raw))))).decode()


def unseal(token, text):
    try:
        raw = base64.urlsafe_b64decode(text.encode())
        return bytes(a ^ b for a, b in zip(raw, _pad(token, len(raw)))).decode()
    except Exception:  # noqa: BLE001
        return ""


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(st):
    with open(STATE_FILE, "w") as f:
        json.dump(st, f, indent=2, sort_keys=True)
        f.write("\n")


# ---------------------------------------------------------------- main
HELLO = 5  # change this to send the "bot is ON" message again


def main():
    dry = "--dry" in sys.argv
    test = "--test" in sys.argv
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    state = load_state()

    if dry:
        for name in TIMEFRAMES:
            prof = PROFILES[name]
            bars = fetch_bars(prof)
            events, status = run_rules(bars, prof["session"])
            print("=" * 60)
            print(f"{name}: {len(bars)} candles, last closed {ist(bars[-1][0], prof['sec'])}, "
                  f"close {p(bars[-1][4])}, hours: {prof['session']}")
            for ev in events[-6:]:
                print("-" * 50)
                print(message_for(ev, prof))
            print("-" * 50, "\nstatus:", status)
        return

    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is missing. Add it in GitHub: Settings > Secrets and variables > Actions.")

    if "chat_id" in state:  # older version kept it in plain text
        state["chat"] = seal(token, str(state.pop("chat_id")))
        save_state(state)
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip() or unseal(token, state.get("chat", ""))
    if not chat_id:
        chat_id = find_chat_id(token)
        if not chat_id:
            sys.exit(f"No chat found. The saved token belongs to {bot_name(token)}. "
                     "Open Telegram, search exactly that name, press START or send it 'hi', then run again.")
        state["chat"] = seal(token, str(chat_id))
        save_state(state)

    def send(text):
        tg("sendMessage", token, {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true",
                                  "reply_markup": KEYBOARD})

    if test:
        send("✅ CGS gold bot test message. If you can read this, Telegram is set up correctly.")
        print("test message sent")
        return

    if state.get("cmds") != 1:
        try:
            tg("setMyCommands", token, {"commands": COMMANDS})
            state["cmds"] = 1
        except Exception as e:  # noqa: BLE001
            print("could not set the command menu:", e)

    # ---- your ON/OFF buttons in Telegram
    m5_allowed = "5m" in TIMEFRAMES
    for w in read_commands(token, chat_id, state):
        if w == "5m on":
            if not m5_allowed:
                send("5m quick signals are switched off in GitHub (TIMEFRAMES setting), so I cannot start them.")
            elif state.get("m5", False):
                send("5m quick signals are already ON.")
            else:
                state["m5"] = True
                state.pop("last_t_5m", None)  # start fresh: no old signals
                send("✅ 5m quick signals are ON. I start watching from now.")
        elif w == "5m off":
            state["m5"] = False
            send("⏸ 5m quick signals are OFF. You still get 1h and 15m signals.\n"
                 "Tap '5m ON' to start them again. Open 5m trades: watch them yourself.")
        else:
            m5 = "ON" if (m5_allowed and state.get("m5", False)) else "OFF"
            send(f"CGS gold bot status\n1h signals: ON (any time) - the best tested\n15m signals: ON (12:30-23:15 IST)\n5m quick signals: {m5} (any time)\n"
                 "Checked every 5 minutes, Mon-Fri. Buttons: 5m ON / 5m OFF / Status.\n"
                 "Your button works at the next check (about 5 minutes).")
    save_state(state)

    if "last_t" in state and "last_t_15m" not in state:
        state["last_t_15m"] = state.pop("last_t")  # older version kept one timeframe
    if state.get("hello") != HELLO:
        send("✅ CGS gold bot is ON.\n"
             "Checking gold every 5 minutes, all day, Mon-Fri.\n"
             "NEW: 1h signals, any time - these tested best over 2.4 years.\n"
             "NEW: a signal now needs all 3 SK zones (BC + FVG + OB). Fewer signals, about 1 in 2 won in tests.\n"
             "15m signals: 12:30-23:15 IST (London/New York).\n"
             "5m quick signals are now OFF (they did not test well). Tap '5m ON' if you still want them.\n"
             "I message you when a BUY or SELL appears, and when a trade ends.\n"
             "Use the buttons below: 5m ON / 5m OFF / Status (answer within about 5 minutes).\n"
             "Learning tool only. Always use the Stop.")
        state["hello"] = HELLO
        save_state(state)

    now = time.time()
    for name in TIMEFRAMES:
        prof = PROFILES[name]
        key = f"last_t_{name}"
        if name == "5m" and not state.get("m5", False):
            print("5m: switched OFF in Telegram")
            continue
        try:
            bars = fetch_bars(prof)
        except RuntimeError as e:
            print(f"{name}: {e}")
            continue
        events, status = run_rules(bars, prof["session"])
        last_bar = bars[-1][0]
        if key not in state:
            # first run of this timeframe: start from now, do not send old signals
            state[key] = last_bar
            save_state(state)
            print(f"{name}: started, watching from {ist(last_bar, prof['sec'])}")
            continue
        # state[key] = time of the newest candle we already sent a message for
        since = max(state[key], last_bar - 3 * 24 * 3600)
        new = [ev for ev in events if ev["t"] > since]
        late_after = 3 * prof["sec"] / 60
        for ev in new:
            text = message_for(ev, prof)
            age_min = int((now - (ev["t"] + prof["sec"])) / 60)
            if ev["kind"] in ("BUY", "SELL") and age_min > late_after:
                text = (f"⚠ LATE signal ({age_min} minutes old). Price has moved. "
                        "Only enter if Exness price is still close to where it was.\n\n" + text)
            send(text)
            print(f"{name}: sent", ev["kind"], ist(ev["t"], prof["sec"]))
        if new:
            state[key] = max(ev["t"] for ev in new)
            save_state(state)
        print(f"{name}: checked up to {ist(last_bar, prof['sec'])}; {len(new)} new message(s); {status}")


if __name__ == "__main__":
    main()
