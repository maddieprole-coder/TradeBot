"""
IG trading bot - DEMO ACCOUNT ONLY.

  python bot.py test           Download 5-minute prices from your IG demo account and test the scalp strategy.
  python bot.py test --offline Re-test on the prices already downloaded.
  python bot.py run            Trade the 5-minute scalp strategy on your IG DEMO account.
  python bot.py swing          Run the daily US 500 RSI(2) swing check/trade on your IG DEMO account.
  python bot.py find US 500    Search IG for a market and show its code (epic).

This program only knows IG's demo address. It cannot trade a real-money account.
Nothing here is financial advice; a past test does not promise future results.
"""
import csv
import json
import datetime as dt
import os
import sys
import time

try:
    import requests
    from zoneinfo import ZoneInfo
    UK = ZoneInfo("Europe/London")
except Exception as e:  # missing requests or tzdata
    print("Something is not installed yet. Double-click '1 - Install (run once).bat' first.")
    print("Details:", e)
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))
LOGIN_FILE = os.path.join(HERE, "my_login.txt")
SETTINGS_FILE = os.path.join(HERE, "settings.txt")
STOP_FILE = os.path.join(HERE, "STOP.txt")
TRADE_LOG = os.path.join(HERE, "bot_trades.csv")
SWING_STATE = os.path.join(HERE, "swing_state.json")
BASE = "https://demo-api.ig.com/gateway/deal"  # demo only; there is no live address in this program
BAR = dt.timedelta(minutes=5)

LOGIN_TEMPLATE = """# Fill in your IG DEMO details after each = sign, then save this file (Ctrl+S) and close it.
# This file stays on your computer. Never send it to anyone.
IG_API_KEY=
IG_USERNAME=
IG_PASSWORD=
# Optional: your demo account ID (e.g. Z1ABC). Leave blank to use your default demo account.
IG_ACCOUNT_ID=
"""

DEFAULTS = {
    "EPIC": "IX.D.FTSE.DAILY.IP", "EXPIRY": "DFB", "CURRENCY": "GBP", "STAKE": "1",
    "TREND_BARS": "100", "FAST_BARS": "20", "ATR_BARS": "14",
    "STOP_ATR": "1.0", "TARGET_ATR": "1.0", "HOLD_BARS": "1",
    "MIN_RANGE_VS_SPREAD": "4", "SESSIONS": "08:15-11:30,14:30-16:00",
    "USE_TIME_FILTER": "yes", "USE_TREND_FILTER": "yes", "USE_VOLATILITY_FILTER": "yes",
    "MAX_TRADES_PER_DAY": "8", "DAILY_LOSS_LIMIT_POINTS": "40", "MAX_LOSSES_IN_A_ROW": "3", "DAILY_PROFIT_TARGET_POINTS": "0",
    "HISTORY_POINTS": "8000",
    # Swing mode defaults (US 500 daily RSI(2) upgraded)
    "SWING_EPIC": "IX.D.SPTRD.DAILY.IP",
    "SWING_RISK_GBP": "50",
    "SWING_MIN_STAKE": "0.5",
    "SWING_MAX_STAKE": "5.0",
    "SWING_STOP_ATR": "2.5",
    "SWING_RSI_MAX": "8",
    "SWING_MAX_HOLD_DAYS": "8",
}


# ---------------------------------------------------------------- files

def read_kv(path):
    out = {}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                out[k.strip().upper()] = v.strip()
    return out


def load_login():
    if os.environ.get("GITHUB_ACTIONS") or os.environ.get("IG_API_KEY"):
        d = {k: os.environ.get(k, "").strip() for k in ("IG_API_KEY", "IG_USERNAME", "IG_PASSWORD", "IG_ACCOUNT_ID")}
        missing = [k for k in ("IG_API_KEY", "IG_USERNAME", "IG_PASSWORD") if not d[k]]
        if missing:
            print("These GitHub secrets are missing:", ", ".join(missing))
            print("Add them in your repo: Settings > Secrets and variables > Actions > New repository secret.")
            sys.exit(1)
        return d
    if not os.path.exists(LOGIN_FILE):
        with open(LOGIN_FILE, "w", encoding="utf-8") as f:
            f.write(LOGIN_TEMPLATE)
        print("I've created my_login.txt. Fill in your IG DEMO API key, username and password, save it, then run this again.")
        if os.name == "nt":
            os.startfile(LOGIN_FILE)
        sys.exit(0)
    d = read_kv(LOGIN_FILE)
    missing = [k for k in ("IG_API_KEY", "IG_USERNAME", "IG_PASSWORD") if not d.get(k)]
    if missing:
        print("my_login.txt is missing:", ", ".join(missing), "- open it, fill these in, save, and run again.")
        if os.name == "nt":
            os.startfile(LOGIN_FILE)
        sys.exit(1)
    return d


class Settings:
    def __init__(self):
        d = dict(DEFAULTS)
        if os.path.exists(SETTINGS_FILE):
            d.update(read_kv(SETTINGS_FILE))
        yes = lambda k: d[k].lower() in ("yes", "y", "true", "1", "on")
        self.epic, self.expiry, self.currency = d["EPIC"], d["EXPIRY"], d["CURRENCY"]
        self.stake = float(d["STAKE"])
        self.trend_n, self.fast_n, self.atr_n = int(d["TREND_BARS"]), int(d["FAST_BARS"]), int(d["ATR_BARS"])
        self.stop_atr, self.target_atr = float(d["STOP_ATR"]), float(d["TARGET_ATR"])
        self.hold = max(1, int(d["HOLD_BARS"]))
        self.min_range = float(d["MIN_RANGE_VS_SPREAD"])
        self.sessions = []
        for part in d["SESSIONS"].split(","):
            a, b = part.strip().split("-")
            self.sessions.append((hm(a), hm(b)))
        self.use_time, self.use_trend, self.use_vol = yes("USE_TIME_FILTER"), yes("USE_TREND_FILTER"), yes("USE_VOLATILITY_FILTER")
        self.max_trades = int(d["MAX_TRADES_PER_DAY"])
        self.day_loss = float(d["DAILY_LOSS_LIMIT_POINTS"])
        self.max_streak = int(d["MAX_LOSSES_IN_A_ROW"])
        self.day_profit = float(d["DAILY_PROFIT_TARGET_POINTS"])
        self.history_points = int(d["HISTORY_POINTS"])
        # Swing settings
        self.swing_epic = d["SWING_EPIC"]
        self.swing_risk = float(d["SWING_RISK_GBP"])
        self.swing_min_stake = float(d["SWING_MIN_STAKE"])
        self.swing_max_stake = float(d["SWING_MAX_STAKE"])
        self.swing_stop_atr = float(d["SWING_STOP_ATR"])
        self.swing_rsi_max = float(d["SWING_RSI_MAX"])
        self.swing_max_hold = int(d["SWING_MAX_HOLD_DAYS"])


def hm(s):
    h, m = s.strip().split(":")
    return int(h) * 60 + int(m)


def cache_file(epic):
    return os.path.join(HERE, "prices_" + epic.replace(".", "_") + ".csv")


def save_bars(epic, bars):
    with open(cache_file(epic), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_utc", "open", "high", "low", "close", "spread"])
        for b in bars:
            w.writerow([b["t"].strftime("%Y-%m-%dT%H:%M:%S"), b["o"], b["h"], b["l"], b["c"], b["spread"]])


def load_bars(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            out.append({"t": dt.datetime.fromisoformat(r["time_utc"]).replace(tzinfo=dt.timezone.utc),
                        "o": float(r["open"]), "h": float(r["high"]), "l": float(r["low"]),
                        "c": float(r["close"]), "spread": float(r["spread"])})
    return out


# ---------------------------------------------------------------- IG connection

class IGError(Exception):
    pass


class IG:
    def __init__(self, login):
        self.login_d = login
        self.h = {"X-IG-API-KEY": login["IG_API_KEY"], "Accept": "application/json; charset=UTF-8",
                  "Content-Type": "application/json; charset=UTF-8"}

    def login(self):
        r = requests.post(BASE + "/session", headers=dict(self.h, Version="2"), timeout=20,
                          json={"identifier": self.login_d["IG_USERNAME"], "password": self.login_d["IG_PASSWORD"]})
        if not r.ok:
            where = "your GitHub secrets" if os.environ.get("GITHUB_ACTIONS") else "my_login.txt"
            hints = {
                "identifier": "IG_USERNAME isn't a valid IG username. Use your DEMO username, not your email, with no spaces or quotes.",
                "invalid-details": "IG doesn't recognise that username and password. Use your DEMO login, not your live one.",
                "apikey": "IG_API_KEY isn't valid. Check it was created for your DEMO account and copied in full.",
                "api-key": "IG_API_KEY isn't valid. Check it was created for your DEMO account and copied in full.",
            }
            hint = next((v for k, v in hints.items() if k in r.text.lower()), "Check the username, password and API key.")
            said = r.text[:200]
            if "<html" in r.text[:300].lower():  # a web page, not IG's API: IG's server is down or busy, not a bad login
                import re
                t = re.search(r"<title>(.*?)</title>", r.text, re.S | re.I)
                said = "HTTP %s, a web page%s" % (r.status_code, (": " + t.group(1).strip()[:100]) if t else "")
                hint = "IG's demo server sent a web page instead of an answer - usually IG is down or busy, not a bad login."
            raise IGError("IG refused the login. %s Fix it in %s. (IG said: %s)" % (hint, where, said))
        self.h["CST"], self.h["X-SECURITY-TOKEN"] = r.headers["CST"], r.headers["X-SECURITY-TOKEN"]
        info = r.json()
        want = self.login_d.get("IG_ACCOUNT_ID")
        if want and want != info.get("currentAccountId"):
            self.req("PUT", "/session", 1, json={"accountId": want, "defaultAccount": False})
            info["currentAccountId"] = want
        return info

    def req(self, method, path, version=1, headers=None, retry=True, **kw):
        h = dict(self.h, Version=str(version))
        h.update(headers or {})
        r = requests.request(method, BASE + path, headers=h, timeout=20, **kw)
        if r.status_code == 401 and retry:
            self.login()
            return self.req(method, path, version, headers, False, **kw)
        if r.status_code == 403 and "exceeded-api-key-allowance" in r.text and retry:
            print("  (IG says too many requests - waiting a minute)")
            time.sleep(61)
            return self.req(method, path, version, headers, False, **kw)
        if not r.ok:
            raise IGError("%s %s -> %s: %s" % (method, path, r.status_code, r.text[:300]))
        return r.json() if r.text else {}

    def prices(self, epic, max_points=None, start=None, quiet=False, resolution="MINUTE_5"):
        out, page = [], 1
        while True:
            q = {"resolution": resolution, "pageSize": 1000, "pageNumber": page}
            if start:
                q["from"] = start.strftime("%Y-%m-%dT%H:%M:%S")
                q["to"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            else:
                q["max"] = max_points
            d = self.req("GET", "/prices/" + epic, 3, params=q)
            for p in d.get("prices", []):
                b = to_bar(p)
                if b:
                    out.append(b)
            meta = d.get("metadata", {})
            pd_ = meta.get("pageData", {})
            if pd_.get("pageNumber", 1) >= pd_.get("totalPages", 1):
                allow = meta.get("allowance", {})
                if allow and not quiet:
                    print("  IG price-data allowance left this week: %s points" % allow.get("remainingAllowance"))
                break
            page += 1
        out.sort(key=lambda b: b["t"])
        return out

    def positions(self, epic):
        d = self.req("GET", "/positions", 2)
        return [p for p in d.get("positions", []) if p["market"]["epic"] == epic]

    def confirm(self, ref):
        for _ in range(5):
            try:
                return self.req("GET", "/confirms/" + ref, 1)
            except IGError:
                time.sleep(1)
        return {}

    def expiry(self, epic, default):
        """IG's expiry for a market: 'DFB' for daily bets, e.g. 'FEB-27' for futures (asked once, then remembered)."""
        cache = self.__dict__.setdefault("_expiries", {})
        if epic not in cache:
            try:
                cache[epic] = self.req("GET", "/markets/" + epic, 3).get("instrument", {}).get("expiry") or default
            except IGError:
                return default
        return cache[epic]

    def open(self, s, side, stop_d, limit_d=None, epic=None, stake=None, guaranteed=False):
        epic = epic or s.epic
        body = {
            "epic": epic,
            "expiry": self.expiry(epic, s.expiry) if epic != s.epic else s.expiry,
            "direction": side,
            "size": round(stake if stake is not None else s.stake, 2),
            "orderType": "MARKET",
            "currencyCode": s.currency,
            "forceOpen": True,
            "guaranteedStop": bool(guaranteed),
            "stopDistance": round(stop_d, 1),
        }
        if limit_d is not None:
            body["limitDistance"] = round(limit_d, 1)
        ref = self.req("POST", "/positions/otc", 2, json=body)["dealReference"]
        return self.confirm(ref)

    def amend(self, deal_id, stop_level, limit_level=None):
        """Move an open position's stop (and keep its target). Used for the break-even stop."""
        body = {"stopLevel": round(stop_level, 2), "trailingStop": False}
        if limit_level:
            body["limitLevel"] = round(limit_level, 2)
        ref = self.req("PUT", "/positions/otc/" + deal_id, 2, json=body)["dealReference"]
        return self.confirm(ref)

    def close(self, deal_id, side, size):
        body = {"dealId": deal_id, "direction": "SELL" if side == "BUY" else "BUY", "size": round(size, 2), "orderType": "MARKET"}
        ref = self.req("POST", "/positions/otc", 1, headers={"_method": "DELETE"}, json=body)["dealReference"]
        return self.confirm(ref)


def to_bar(p):
    def mid(x):
        b, a = x.get("bid"), x.get("ask")
        return None if b is None or a is None else ((b + a) / 2, a - b)
    o, h, l, c = (mid(p.get(k) or {}) for k in ("openPrice", "highPrice", "lowPrice", "closePrice"))
    if not all((o, h, l, c)):
        return None
    t = dt.datetime.fromisoformat(p["snapshotTimeUTC"]).replace(tzinfo=dt.timezone.utc)
    return {"t": t, "o": o[0], "h": h[0], "l": l[0], "c": c[0], "spread": c[1]}


# ---------------------------------------------------------------- daily US 500 swing execution

def _sma_last(vals, n):
    if len(vals) < n:
        return None
    return sum(vals[-n:]) / n


def _rsi_series(c, n=2):
    out = [None] * len(c)
    ag = al = 0.0
    for i in range(1, len(c)):
        ch = c[i] - c[i - 1]
        up, dn = max(ch, 0.0), max(-ch, 0.0)
        if i <= n:
            ag += up / n
            al += dn / n
            if i < n:
                continue
        else:
            ag = (ag * (n - 1) + up) / n
            al = (al * (n - 1) + dn) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def _atr_last(bars, n=14):
    if len(bars) < n + 1:
        return None
    a = None
    for i in range(1, len(bars)):
        pc = bars[i - 1]["c"]
        tr = max(bars[i]["h"] - bars[i]["l"], abs(bars[i]["h"] - pc), abs(bars[i]["l"] - pc))
        a = tr if a is None else (a * (n - 1) + tr) / n
    return a


def notify(title, msg, tags="chart_with_upwards_trend"):
    """Phone notification through ntfy (free app). Only if the NTFY_TOPIC secret is set. Never stops the bot."""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return
    try:
        requests.post("https://ntfy.sh/" + topic, data=msg.encode("utf-8"), timeout=10,
                      headers={"Title": title.encode("utf-8"), "Tags": tags})
    except Exception as e:  # noqa: BLE001
        print("  (notification failed: %s)" % str(e)[:80])


def yahoo_daily(sym):
    """Daily bars from Yahoo (used for signals only; orders always go to IG demo). Empty list if unavailable."""
    try:
        import yfinance as yf
        df = yf.download(sym, period="2y", interval="1d", progress=False, auto_adjust=False)
        if df is None or df.empty:
            return []
        if df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        return [{"t": t.to_pydatetime(), "o": float(r["Open"]), "h": float(r["High"]), "l": float(r["Low"]),
                 "c": float(r["Close"])} for t, r in df.iterrows() if r["Close"] == r["Close"]]
    except Exception as e:  # noqa: BLE001 - any Yahoo problem just means: use IG instead
        print("  (Yahoo unavailable: %s - using IG prices)" % str(e)[:80])
        return []


def basket_deal_ids():
    """Deal ids opened by basket_bot.py, so the swing manager never touches them."""
    try:
        with open(os.path.join(HERE, "strategy_state.json")) as f:
            return {x["dealId"] for x in json.load(f).get("open", [])}
    except (OSError, ValueError, KeyError):
        return set()


def cmd_swing():
    """Run once per day near the US close (~20:55 UK time): manage open US 500 swing trade or enter a new dip."""
    if os.path.exists(STOP_FILE):
        print("STOP.txt found - swing bot paused.")
        return

    s = Settings()
    ig = IG(load_login())
    info = ig.login()
    print("Connected to IG DEMO (%s). Checking daily swing setup on %s..." % (info.get("currentAccountId"), s.swing_epic))

    bars = yahoo_daily("^GSPC") if "SPTRD" in s.swing_epic else []
    if len(bars) >= 215:
        print("  Signals from Yahoo's S&P 500 daily prices (saves IG's weekly price-data allowance).")
    else:
        bars = ig.prices(s.swing_epic, max_points=260, resolution="DAY", quiet=True)
    if len(bars) < 215:
        print("Not enough daily bars (%d) to compute 200-SMA slope." % len(bars))
        return

    c = [b["c"] for b in bars]
    last_c = c[-1]
    prev_c = c[-2]
    s200_now = _sma_last(c, 200)
    s200_prev = _sma_last(c[:-10], 200)
    s5_now = _sma_last(c, 5)
    rsi2_now = _rsi_series(c, 2)[-1]
    atr14 = _atr_last(bars, 14)

    print("  Price: %.1f | 200-SMA: %.1f (10d ago: %.1f) | 5-SMA: %.1f | RSI(2): %.1f | ATR(14): %.1f"
          % (last_c, s200_now, s200_prev, s5_now, rsi2_now, atr14))

    basket_ids = basket_deal_ids()
    open_pos = [p for p in ig.positions(s.swing_epic) if p["position"]["dealId"] not in basket_ids]

    # 1. Manage existing position (exit on close > 5-SMA or max hold days)
    if open_pos:
        for p in open_pos:
            pos = p["position"]
            deal_id = pos["dealId"]
            side = pos["direction"]
            size = float(pos["size"])
            entry = float(pos["level"])
            created_raw = pos.get("createdDateUTC", "")
            held_days = 0
            if created_raw:
                try:
                    created_dt = dt.datetime.fromisoformat(created_raw.replace("Z", "")).replace(tzinfo=dt.timezone.utc)
                    held_days = (dt.datetime.now(dt.timezone.utc) - created_dt).days
                except ValueError:
                    held_days = 0

            if side == "BUY" and (last_c > s5_now or held_days >= s.swing_max_hold):
                reason = "close > 5-SMA" if last_c > s5_now else "max hold (%dd)" % held_days
                res = ig.close(deal_id, side, size)
                exit_px = res.get("level") or last_c
                pts = exit_px - entry
                print("CLOSED SWING BUY (%s): %+.1f pts (%s) at %.1f." % (reason, pts, money(pts * size), exit_px))
                notify("CLOSED US 500 swing %s" % money(pts * size), "%+.1f pts at %.1f (%s)" % (pts, exit_px, reason),
                       "white_check_mark" if pts > 0 else "x")
                log_trade([dt.datetime.now(UK).strftime("%Y-%m-%d %H:%M"), "SWING_BUY", size, entry, exit_px, round(pts, 1), reason])
            else:
                print("Holding open SWING BUY at %.1f (size £%g/pt, held %dd). Waiting for close > %.1f (5-SMA)."
                      % (entry, size, held_days, s5_now))
        return

    # 2. Check entry conditions: upward-sloping 200-SMA + RSI(2) < threshold + down day
    uptrend = (last_c > s200_now) and (s200_now > s200_prev)
    oversold = (rsi2_now is not None) and (rsi2_now < s.swing_rsi_max) and (last_c < prev_c)

    if not uptrend:
        print("No entry: US 500 is not in a rising 200-SMA uptrend.")
        return
    if not oversold:
        print("No entry: RSI(2) %.1f is not oversold (< %g on a down day)." % (rsi2_now, s.swing_rsi_max))
        return

    # 3. Calculate ATR catastrophe stop and volatility-normalized £/pt stake
    stop_dist = max(10.0, s.swing_stop_atr * atr14)
    raw_stake = s.swing_risk / stop_dist
    stake = max(s.swing_min_stake, min(s.swing_max_stake, round(raw_stake, 2)))
    try:  # small-account mode: IG's minimum bet x the compounding bankroll scale (see basket_bot.py)
        import basket_bot
        if basket_bot.paused():
            print("No entry: bankroll below the safety level - paused.")
            return
        stake = round(s.swing_min_stake * basket_bot.scale(), 2)
        print("  Bankroll £%.2f -> stake £%.2f/pt" % (basket_bot.bankroll(), stake))
    except ImportError:
        pass

    res = ig.open(s, "BUY", stop_d=stop_dist, limit_d=None, epic=s.swing_epic, stake=stake)
    if res.get("dealStatus") == "ACCEPTED":
        notify("BUY US 500 (swing RSI 2)", "£%.2f/pt at %s, stop %s" % (stake, res.get("level", last_c), res.get("stopLevel")), "arrow_up")
        print("OPENED SWING BUY on %s: £%.2f/pt at %.1f | Stop distance: %.1f pts (level %s) | Risk: ~%s."
              % (s.swing_epic, stake, res.get("level", last_c), stop_dist, res.get("stopLevel"), money(stake * stop_dist)))
    else:
        print("IG rejected swing order:", res.get("reason", res))


# ---------------------------------------------------------------- the 5m scalp strategy (shared by test and live)

def indicators(bars, s):
    def ema(n):
        k, e, out = 2 / (n + 1), None, []
        for b in bars:
            e = b["c"] if e is None else e + k * (b["c"] - e)
            out.append(e)
        return out
    atr, a = [], None
    for i, b in enumerate(bars):
        pc = bars[i - 1]["c"] if i else b["c"]
        tr = max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc))
        a = tr if a is None else (a * (s.atr_n - 1) + tr) / s.atr_n
        atr.append(a)
    return {"fast": ema(s.fast_n), "trend": ema(s.trend_n), "atr": atr}


def in_session(t_utc, s):
    loc = t_utc.astimezone(UK)
    if loc.weekday() >= 5:
        return False
    m = loc.hour * 60 + loc.minute
    return any(a <= m <= b for a, b in s.sessions)


def signal(bars, i, ind, s):
    if i < max(s.trend_n, s.fast_n, s.atr_n) + 2:
        return None
    c, pc = bars[i]["c"], bars[i - 1]["c"]
    f, pf = ind["fast"][i], ind["fast"][i - 1]
    side = "BUY" if (pc < pf and c > f) else "SELL" if (pc > pf and c < f) else None
    if not side:
        return None
    if s.use_trend and ((side == "BUY" and c < ind["trend"][i]) or (side == "SELL" and c > ind["trend"][i])):
        return None
    if s.use_time and not in_session(bars[i]["t"] + BAR, s):
        return None
    if s.use_vol and ind["atr"][i] < s.min_range * bars[i]["spread"]:
        return None
    return side


class DayGuard:
    def __init__(self, s):
        self.s, self.day, self.n, self.pnl, self.streak = s, None, 0, 0.0, 0

    def roll(self, t_utc):
        d = t_utc.astimezone(UK).date()
        if d != self.day:
            self.day, self.n, self.pnl, self.streak = d, 0, 0.0, 0

    def blocked(self):
        s = self.s
        if self.n >= s.max_trades:
            return "max %d trades today reached" % s.max_trades
        if self.pnl <= -s.day_loss:
            return "daily loss limit (%.0f points) reached" % s.day_loss
        if self.streak >= s.max_streak:
            return "%d losses in a row" % self.streak
        if s.day_profit > 0 and self.pnl >= s.day_profit:
            return "daily profit target (%+.0f points) reached - finished in the green" % s.day_profit
        return None

    def record(self, pts):
        self.n += 1
        self.pnl += pts
        self.streak = self.streak + 1 if pts < 0 else 0


# ---------------------------------------------------------------- backtest (5m)

def backtest(bars, s):
    ind, guard, trades, i = indicators(bars, s), DayGuard(s), [], 0
    while i < len(bars) - 1:
        guard.roll(bars[i]["t"] + BAR)
        side = signal(bars, i, ind, s)
        j = i + 1
        if not side or guard.blocked() or bars[j]["t"] - bars[i]["t"] != BAR:
            i += 1
            continue
        d = 1 if side == "BUY" else -1
        entry = bars[j]["o"]
        stop = entry - d * s.stop_atr * ind["atr"][i]
        target = entry + d * s.target_atr * ind["atr"][i]
        exit_px, k = None, j
        for k in range(j, min(j + s.hold, len(bars))):
            b = bars[k]
            hit_stop = b["l"] <= stop if d == 1 else b["h"] >= stop
            hit_tgt = b["h"] >= target if d == 1 else b["l"] <= target
            if hit_stop:
                exit_px = stop
                break
            if hit_tgt:
                exit_px = target
                break
        if exit_px is None:
            exit_px = bars[k]["c"]
        pts = d * (exit_px - entry) - bars[j]["spread"]
        trades.append({"t": bars[j]["t"], "pts": pts, "day": guard.day})
        guard.record(pts)
        i = k + 1
    return trades


def summary(trades):
    n = len(trades)
    if not n:
        return None
    pts = [t["pts"] for t in trades]
    w = [p for p in pts if p > 0]
    l = [p for p in pts if p <= 0]
    eq = peak = dd = 0.0
    for p in pts:
        eq += p
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    aw = sum(w) / len(w) if w else 0.0
    al = sum(l) / len(l) if l else 0.0
    days = {}
    for t in trades:
        days[t.get("day")] = days.get(t.get("day"), 0.0) + t["pts"]
    return {"n": n, "win": len(w) / n, "aw": aw, "al": al, "per": sum(pts) / n, "total": sum(pts), "dd": dd,
            "need": (-al / (aw - al)) if w and l else None,
            "green": sum(1 for v in days.values() if v > 0) / len(days), "days": len(days)}


def cmd_test(offline):
    s = Settings()
    path = cache_file(s.epic)
    bars = load_bars(path)
    if not offline:
        ig = IG(load_login())
        print("Logging in to IG demo...")
        ig.login()
        if bars:
            print("Fetching new prices since %s..." % bars[-1]["t"].strftime("%d %b %H:%M"))
            new = ig.prices(s.epic, start=bars[-1]["t"])
        else:
            print("Downloading the last %d five-minute bars for %s (first time only)..." % (s.history_points, s.epic))
            new = ig.prices(s.epic, max_points=s.history_points)
        merged = {b["t"]: b for b in bars}
        merged.update({b["t"]: b for b in new})
        bars = sorted(merged.values(), key=lambda b: b["t"])
        save_bars(s.epic, bars)
    if len(bars) < 500:
        print("Not enough price history yet (%d bars). Run the test again next week to collect more." % len(bars))
        return
    days = len({b["t"].astimezone(UK).date() for b in bars})
    print("\nTesting on %d five-minute bars over %d trading days (%s to %s).\n" % (
        len(bars), days, bars[0]["t"].astimezone(UK).strftime("%d %b %Y"), bars[-1]["t"].astimezone(UK).strftime("%d %b %Y")))

    def variant(**kw):
        v = Settings()
        for k, val in kw.items():
            setattr(v, k, val)
        return v

    rows = [("All filters on", variant()),
            ("No filters at all", variant(use_time=False, use_trend=False, use_vol=False)),
            ("Without time filter", variant(use_time=False)),
            ("Without trend filter", variant(use_trend=False)),
            ("Without volatility filter", variant(use_vol=False))]
    print("%-26s %6s %6s %8s %9s %10s %12s" % ("Version", "Trades", "Win %", "Avg win", "Avg loss", "Pts/trade", "Total at £%g" % s.stake))
    print("-" * 84)
    for name, v in rows:
        m = summary(backtest(bars, v))
        if not m:
            print("%-26s %6d" % (name, 0))
            continue
        print("%-26s %6d %5.0f%% %8.1f %9.1f %10.2f %12s" % (
            name, m["n"], m["win"] * 100, m["aw"], m["al"], m["per"], money(m["total"] * s.stake)))

    mine = summary(backtest(bars, s))
    half = len(bars) // 2
    first, second = summary(backtest(bars[:half], s)), summary(backtest(bars[half:], s))
    print("\nYour settings, split in two halves to check it isn't luck:")
    for name, m in (("First half", first), ("Second half", second)):
        print("  %-12s %s" % (name, "no trades" if not m else "%d trades, %.0f%% wins, %+.2f points per trade" % (m["n"], m["win"] * 100, m["per"])))


def money(x):
    return ("-£%.2f" if x < 0 else "£%.2f") % abs(x)


# ---------------------------------------------------------------- live 5m demo trading

def now_uk():
    return dt.datetime.now(UK).strftime("%H:%M:%S")


def log_trade(row):
    new = not os.path.exists(TRADE_LOG)
    with open(TRADE_LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date_time_uk", "direction", "stake", "entry", "exit", "points", "how_closed"])
        w.writerow(row)


def session_window(s):
    loc = dt.datetime.now(UK)
    m = loc.hour * 60 + loc.minute
    if loc.weekday() >= 5:
        return None
    for a, b in s.sessions:
        if m <= b:
            return a, b, a - m
    return None


def uk_minutes():
    loc = dt.datetime.now(UK)
    return loc.hour * 60 + loc.minute


def cmd_run(session_mode=False):
    s = Settings()
    end_m = None
    if session_mode:
        w = session_window(s)
        if not w:
            print("No trading session left today (UK time %s). Nothing to do." % dt.datetime.now(UK).strftime("%a %H:%M"))
            return
        if w[2] > 75:
            print("Next session starts in %d minutes; a later scheduled run will handle it." % w[2])
            return
        end_m = w[1] + 5 * s.hold + 1
        print("Running for the session %02d:%02d-%02d:%02d UK time." % (w[0] // 60, w[0] % 60, w[1] // 60, w[1] % 60))
    ig = IG(load_login())
    info = ig.login()
    print("Connected to IG DEMO, account %s. Market: %s, stake £%g per point." % (info.get("currentAccountId"), s.epic, s.stake))
    print("Limits: %d trades/day, stop for the day after %.0f points lost or %d losses in a row." % (s.max_trades, s.day_loss, s.max_streak))
    print("To stop the bot: press Ctrl+C, or create a file called STOP.txt in this folder.\n")
    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)

    bars = {b["t"]: b for b in ig.prices(s.epic, max_points=max(s.trend_n, s.fast_n) * 2 + 20)}
    guard = DayGuard(s)
    guard.roll(dt.datetime.now(dt.timezone.utc))
    if os.path.exists(TRADE_LOG):
        today = dt.datetime.now(UK).strftime("%Y-%m-%d")
        with open(TRADE_LOG, newline="") as f:
            for r in csv.DictReader(f):
                if r["date_time_uk"].startswith(today):
                    guard.record(float(r["points"]))
        if guard.n:
            print("Earlier today: %d trades, %+.1f points." % (guard.n, guard.pnl))
    mine = None
    last_done = None

    while True:
        if os.path.exists(STOP_FILE):
            print(now_uk(), "STOP.txt found.")
            break
        if end_m is not None and uk_minutes() > end_m:
            print(now_uk(), "Session over.")
            break
        nxt = (time.time() // 300 + 1) * 300 + 8
        time.sleep(max(1, nxt - time.time()))
        try:
            for b in ig.prices(s.epic, max_points=3, quiet=True):
                bars[b["t"]] = b
            now = dt.datetime.now(dt.timezone.utc)
            closed = sorted((b for b in bars.values() if b["t"] + BAR <= now), key=lambda b: b["t"])[-400:]
            bars = {b["t"]: b for b in closed}
            if not closed or closed[-1]["t"] == last_done:
                continue
            last_done = closed[-1]["t"]
            guard.roll(last_done + BAR)
            if mine is None:
                print(now_uk(), "Watching... last price %.1f" % closed[-1]["c"], end="\n" if session_mode else "\r")

            if mine:
                open_now = {p["position"]["dealId"]: p for p in ig.positions(s.epic)}
                d = 1 if mine["side"] == "BUY" else -1
                if mine["deal_id"] not in open_now:
                    last = closed[-1]["c"]
                    hit = "target" if abs(last - mine["limit"]) < abs(last - mine["stop"]) else "stop"
                    exit_px = mine["limit"] if hit == "target" else mine["stop"]
                    finish(guard, mine, exit_px, d, s, "hit " + hit + " (approx.)")
                    mine = None
                elif sum(1 for b in closed if b["t"] > mine["bar_t"]) >= s.hold:
                    c = ig.close(mine["deal_id"], mine["side"], s.stake)
                    exit_px = c.get("level") or closed[-1]["c"]
                    finish(guard, mine, exit_px, d, s, "time exit")
                    mine = None

            if mine is None:
                ind = indicators(closed, s)
                side = signal(closed, len(closed) - 1, ind, s)
                why = guard.blocked()
                if side and why:
                    print(now_uk(), "Signal %s skipped: %s." % (side, why))
                elif side and ig.positions(s.epic):
                    print(now_uk(), "Signal %s skipped: you already have a position in this market." % side)
                elif side:
                    a = ind["atr"][-1]
                    c = ig.open(s, side, s.stop_atr * a, s.target_atr * a)
                    if c.get("dealStatus") == "ACCEPTED":
                        d = 1 if side == "BUY" else -1
                        mine = {"deal_id": c["dealId"], "side": side, "entry": c["level"], "bar_t": closed[-1]["t"],
                                "stop": c.get("stopLevel") or c["level"] - d * s.stop_atr * a,
                                "limit": c.get("limitLevel") or c["level"] + d * s.target_atr * a}
                        print(now_uk(), "OPENED %s £%g/pt at %s (stop %s, target %s)." % (side, s.stake, c["level"], mine["stop"], mine["limit"]))
                    else:
                        print(now_uk(), "IG rejected the order:", c.get("reason", c))
        except IGError as e:
            print(now_uk(), "IG problem, will retry next bar:", e)
        except requests.RequestException as e:
            print(now_uk(), "Connection problem, will retry next bar:", e)

    if mine and session_mode:
        try:
            if any(p["position"]["dealId"] == mine["deal_id"] for p in ig.positions(s.epic)):
                c = ig.close(mine["deal_id"], mine["side"], s.stake)
                finish(guard, mine, c.get("level") or mine["entry"], 1 if mine["side"] == "BUY" else -1, s, "session end")
        except (IGError, requests.RequestException) as e:
            print("Could not close the open position:", e)
    elif mine:
        print("Leaving your open position at IG. It still has its stop and target.")
    print("Bot stopped.")


def finish(guard, mine, exit_px, d, s, how):
    pts = d * (exit_px - mine["entry"])
    guard.record(pts)
    print(now_uk(), "CLOSED %s: %+.1f points (%s), %s. Today: %d trades, %+.1f points." % (
        mine["side"], pts, money(pts * s.stake), how, guard.n, guard.pnl))
    log_trade([dt.datetime.now(UK).strftime("%Y-%m-%d %H:%M"), mine["side"], s.stake, mine["entry"], exit_px, round(pts, 1), how])


# ---------------------------------------------------------------- find a market

def cmd_find(term):
    ig = IG(load_login())
    ig.login()
    d = ig.req("GET", "/markets", 1, params={"searchTerm": term})
    print("%-28s %-8s %s" % ("EPIC (put in settings.txt)", "EXPIRY", "NAME"))
    for m in d.get("markets", [])[:25]:
        print("%-28s %-8s %s" % (m.get("epic"), m.get("expiry"), m.get("instrumentName")))


if __name__ == "__main__":
    args = sys.argv[1:]
    try:
        if args[:1] == ["test"]:
            cmd_test("--offline" in args)
        elif args[:1] == ["run"]:
            cmd_run("--session" in args)
        elif args[:1] == ["find"]:
            cmd_find(" ".join(args[1:]) or "FTSE")
        elif args[:1] == ["swing"]:
            cmd_swing()
        else:
            print(__doc__)
    except IGError as e:
        print("\nIG problem:", e)
    except KeyboardInterrupt:
        print("\nStopped. Any open position stays at IG with its stop and target.")
