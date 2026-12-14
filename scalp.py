"""
SCALPING EXPERIMENT (IG DEMO only, IG's smallest bet, its own separate £100 pot).
Our backtests said these textbook scalps LOSE after the spread; this runs them on real IG fills to see for sure.
It does NOT touch the main bankroll, so it can't shrink the tested strategies' bet sizes.

Runs inside the 20-second watcher (basket_bot.py watch). Builds 5-minute bars from IG's live prices
(seeded with Yahoo's recent 5-minute index data), so it costs none of IG's price-data allowance.

  RSI 30/70 (investing.co.uk)    : RSI(14) crosses up through 30 -> BUY; down through 70 -> SELL
  Stochastic 20/80 (investing)   : %K crosses above %D below 20 -> BUY; below %D above 80 -> SELL
  Each: target 1 x ATR(14), stop 1 x ATR(14), out after 20 minutes. US 500 and US Tech 100, 2:45pm-8:45pm UK.
  One open trade per market at a time.
"""
import csv
import datetime as dt
import json
import os
import time
from zoneinfo import ZoneInfo

import bot
import basket_bot as bb

LDN = ZoneInfo("Europe/London")
STATE = os.path.join(bot.HERE, "scalp_state.json")
LOG = os.path.join(bot.HERE, "scalp_trades.csv")
POT_GBP = 100
MARKETS = [("US 500", "^GSPC"), ("US Tech 100", "^NDX")]
HOURS = (dt.time(14, 45), dt.time(20, 45))
MAX_HOLD = dt.timedelta(minutes=20)
BAR = 300

_bars = {}     # market -> list of {"t","o","h","l","c"} (t = bar start, epoch seconds)
_seeded = set()


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"open": {}}


def save(st):
    with open(STATE, "w") as f:
        json.dump(st, f, indent=1, sort_keys=True)


def log(row):
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date_uk", "strategy", "market", "direction", "stake", "entry_time", "entry", "spread", "exit_time",
                        "exit", "points", "profit_gbp", "how_closed"])
        w.writerow(row)


def pot():
    total = POT_GBP
    if os.path.exists(LOG):
        with open(LOG) as f:
            total += sum(float(r["profit_gbp"]) for r in csv.DictReader(f) if r["profit_gbp"])
    return total


# ---------------------------------------------------------------- indicators

def rsi(c, n=14):
    if len(c) < n + 2:
        return None, None
    out = []
    g = l = 0.0
    for i in range(1, len(c)):
        ch = c[i] - c[i - 1]
        up, dn = max(ch, 0), max(-ch, 0)
        if i <= n:
            g += up / n
            l += dn / n
        else:
            g = (g * (n - 1) + up) / n
            l = (l * (n - 1) + dn) / n
        if i >= n:
            out.append(100 if l == 0 else 100 - 100 / (1 + g / l))
    return (out[-2], out[-1]) if len(out) >= 2 else (None, None)


def atr(b, n=14):
    if len(b) < n + 1:
        return None
    tr = [max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"])) for i in range(1, len(b))]
    return sum(tr[-n:]) / n


def stoch(b, n=14):
    if len(b) < 2 * n + 6:
        return None
    raw = []
    for i in range(len(b) - (n + 5), len(b)):
        w = b[i - n + 1:i + 1]
        hh, ll = max(x["h"] for x in w), min(x["l"] for x in w)
        raw.append(50.0 if hh == ll else (b[i]["c"] - ll) / (hh - ll) * 100)
    k = [sum(raw[i - 2:i + 1]) / 3 for i in range(2, len(raw))]
    d = [sum(k[i - 2:i + 1]) / 3 for i in range(2, len(k))]
    return k[-2], d[-2], k[-1], d[-1]


# ---------------------------------------------------------------- bars

def seed(name, ysym, ig_mid):
    """Recent 5-minute bars from Yahoo, rescaled to IG's price level, so indicators work straight away."""
    try:
        import yfinance as yf
        df = yf.download(ysym, period="5d", interval="5m", progress=False, auto_adjust=False)
        if df is None or df.empty:
            return
        if df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        rows = [(int(t.timestamp()), float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"]))
                for t, r in df.iterrows() if r["Close"] == r["Close"]]
        if not rows:
            return
        k = ig_mid / rows[-1][4]
        _bars[name] = [{"t": t - t % BAR, "o": o * k, "h": h * k, "l": l * k, "c": c * k} for t, o, h, l, c in rows[-120:]]
        print("  scalp: seeded %s with %d Yahoo 5-minute bars" % (name, len(_bars[name])))
    except Exception as e:  # noqa: BLE001
        print("  scalp: couldn't seed %s from Yahoo (%s) - building bars from IG prices instead" % (name, str(e)[:60]))


def update(name, mid, now):
    """Add a live price. Returns True when a 5-minute bar has just finished."""
    b = _bars.setdefault(name, [])
    start = int(now) - int(now) % BAR
    if b and b[-1]["t"] == start:
        x = b[-1]
        x["h"], x["l"], x["c"] = max(x["h"], mid), min(x["l"], mid), mid
        return False
    b.append({"t": start, "o": mid, "h": mid, "l": mid, "c": mid})
    del b[:-200]
    return len(b) > 1


# ---------------------------------------------------------------- trading

def tick(ig, dry=False):
    now = time.time()
    lt = dt.datetime.now(LDN)
    st = load()
    for name, ysym in MARKETS:
        epic = bb.resolve(ig, bb.load_state(), name, *next((g, t) for n, g, t in bb.BASKET if n == name))
        sn = bb.snapshot(ig, epic)
        if not sn["bid"] or sn["status"] != "TRADEABLE":
            continue
        mid = (sn["bid"] + sn["offer"]) / 2
        if name not in _seeded:
            seed(name, ysym, mid)
            _seeded.add(name)
        closed_bar = update(name, mid, now)
        pos = st["open"].get(name)
        if pos:
            manage(ig, st, name, pos, sn, mid, dry)
            continue
        if not closed_bar or not (HOURS[0] <= lt.time() < HOURS[1]) or lt.weekday() >= 5 or pot() < POT_GBP / 2:
            continue
        b = _bars[name][:-1]  # finished bars only
        a = atr(b)
        if not a:
            continue
        sig = None
        r0, r1 = rsi([x["c"] for x in b])
        if r0 is not None:
            if r0 < 30 <= r1:
                sig = ("RSI 30/70", "BUY")
            elif r0 > 70 >= r1:
                sig = ("RSI 30/70", "SELL")
        s = stoch(b)
        if not sig and s:
            k0, d0, k1, d1 = s
            if k0 <= d0 and k1 > d1 and k1 < 20:
                sig = ("Stochastic 20/80", "BUY")
            elif k0 >= d0 and k1 < d1 and k1 > 80:
                sig = ("Stochastic 20/80", "SELL")
        if sig:
            enter(ig, st, name, epic, sig, sn, mid, a, dry)
    if not dry:
        save(st)


def enter(ig, st, name, epic, sig, sn, mid, a, dry):
    strat, side = sig
    d = round(max(a, (sn["offer"] - sn["bid"]) * 3), 1)
    print("%s SCALP %s %s %s £%s/pt at ~%.1f, target/stop %.1f pts (spread %.2f)"
          % (dt.datetime.now(LDN).strftime("%H:%M:%S"), strat, name, side, sn["min"], mid, d, sn["offer"] - sn["bid"]))
    if dry:
        return
    res = ig.open(bb.Order(), side, stop_d=d, limit_d=d, epic=epic, stake=sn["min"])
    if res.get("dealStatus") != "ACCEPTED":
        print("  IG rejected it: %s" % res.get("reason", res))
        return
    st["open"][name] = {"strategy": strat, "dealId": res["dealId"], "dir": side, "size": sn["min"], "entry": res.get("level") or mid,
                        "stop": res.get("stopLevel"), "limit": res.get("limitLevel"), "spread": sn["offer"] - sn["bid"],
                        "ts": time.time(), "time": dt.datetime.now(LDN).strftime("%H:%M")}


def manage(ig, st, name, pos, sn, mid, dry):
    live = {p["position"]["dealId"] for p in ig.req("GET", "/positions", 2).get("positions", [])}
    d = 1 if pos["dir"] == "BUY" else -1
    lvl = how = None
    if pos["dealId"] not in live:
        # IG closed it at the target or the stop: whichever is nearer the current price
        cands = [x for x in (pos.get("limit"), pos.get("stop")) if x]
        lvl = min(cands, key=lambda x: abs(x - mid)) if cands else mid
        how = "target hit" if lvl == pos.get("limit") else "stop hit"
    elif time.time() - pos["ts"] > MAX_HOLD.total_seconds() and not dry:
        res = ig.close(pos["dealId"], pos["dir"], pos["size"])
        if res.get("dealStatus") != "ACCEPTED":
            return
        lvl, how = res.get("level"), "20-minute time limit"
    if lvl is None:
        return
    pts = (float(lvl) - pos["entry"]) * d
    log([dt.datetime.now(LDN).strftime("%Y-%m-%d"), pos["strategy"], name, pos["dir"], pos["size"], pos["time"], pos["entry"],
         round(pos["spread"], 2), dt.datetime.now(LDN).strftime("%H:%M"), lvl, round(pts, 2), round(pts * pos["size"], 2), how])
    print("%s SCALP closed %s %s: %+.1f pts = %s (%s). Scalp pot now £%.2f"
          % (dt.datetime.now(LDN).strftime("%H:%M:%S"), name, pos["dir"], pts, bot.money(pts * pos["size"]), how, pot()))
    del st["open"][name]


def summary():
    lines = ["SCALPING EXPERIMENT (separate £%d pot, IG's smallest bet): pot now £%.2f" % (POT_GBP, pot())]
    if os.path.exists(LOG):
        with open(LOG) as f:
            rows = [r for r in csv.DictReader(f) if r["profit_gbp"]]
        by = {}
        for r in rows:
            by.setdefault(r["strategy"], []).append(float(r["profit_gbp"]))
        for k, v in by.items():
            lines.append("  %-18s %3d trades, %3.0f%% wins, total %s" % (k, len(v), sum(1 for x in v if x > 0) / len(v) * 100, bot.money(sum(v))))
    for n, p in load().get("open", {}).items():
        lines.append("  open: %s %s %s at %s since %s" % (p["strategy"], n, p["dir"], p["entry"], p["time"]))
    return "\n".join(lines)
