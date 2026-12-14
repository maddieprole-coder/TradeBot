"""
SCALPING EXPERIMENT (IG DEMO only, IG's smallest bet, its own separate £100 pot).
Our backtests said these textbook scalps LOSE after the spread; this runs them on real IG fills to see for sure.
It does NOT touch the main bankroll, so it can't shrink the tested strategies' bet sizes.

Runs inside the 20-second watcher (basket_bot.py watch). Builds 5-minute bars from IG's live prices
(seeded with Yahoo's recent 5-minute index data), so it costs none of IG's price-data allowance.

  RSI 30/70 (investing.co.uk)    : RSI(14) crosses up through 30 -> BUY; down through 70 -> SELL
  Stochastic 20/80 (investing)   : %K crosses above %D below 20 -> BUY; below %D above 80 -> SELL
  Each: target 1 x ATR(14), stop 1 x ATR(14), out after 20 minutes. US 500 and US Tech 100, 2:45pm-8:45pm UK.
  1-min momentum ('bandwagon'): a 1-minute bar moves 1.5x its usual size AND breaks the last 5 bars' high/low ->
                                   jump in that direction. Target = stop = 2x the usual 1-minute range, out after
                                   3 minutes. Max 30 a day. 2:35pm-8:45pm UK.
  One open trade per market per style (5-minute and 1-minute) at a time.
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
MOM_HOURS = (dt.time(14, 35), dt.time(20, 45))
MOM_HOLD = dt.timedelta(minutes=3)
MOM_MAX_PER_DAY = 30

_bars = {}     # market or market+"|1m" -> list of {"t","o","h","l","c"} (t = bar start, epoch seconds)
_seeded = set()
LIVE = {}  # what each scalp strategy is looking at right now (for the live dashboard)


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

def seed(name, ysym, ig_mid, size=300):
    """Recent bars from Yahoo, rescaled to IG's price level, so indicators work straight away."""
    try:
        import yfinance as yf
        df = yf.download(ysym, period="5d" if size == 300 else "1d", interval="5m" if size == 300 else "1m",
                         progress=False, auto_adjust=False)
        if df is None or df.empty:
            return
        if df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        rows = [(int(t.timestamp()), float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"]))
                for t, r in df.iterrows() if r["Close"] == r["Close"]]
        if not rows:
            return
        k = ig_mid / rows[-1][4]
        key = name if size == 300 else name + "|1m"
        _bars[key] = [{"t": t - t % size, "o": o * k, "h": h * k, "l": l * k, "c": c * k} for t, o, h, l, c in rows[-120:]]
        print("  scalp: seeded %s with %d Yahoo %d-minute bars" % (key, len(_bars[key]), size // 60))
    except Exception as e:  # noqa: BLE001
        print("  scalp: couldn't seed %s from Yahoo (%s) - building bars from IG prices instead" % (name, str(e)[:60]))


def update(name, mid, now, size=300):
    """Add a live price. Returns True when a bar has just finished."""
    b = _bars.setdefault(name if size == 300 else name + "|1m", [])
    start = int(now) - int(now) % size
    if b and b[-1]["t"] == start:
        x = b[-1]
        x["h"], x["l"], x["c"] = max(x["h"], mid), min(x["l"], mid), mid
        return False
    b.append({"t": start, "o": mid, "h": mid, "l": mid, "c": mid})
    del b[:-200]
    return len(b) > 1


# ---------------------------------------------------------------- trading

def trades_today(strategy):
    if not os.path.exists(LOG):
        return 0
    today = dt.datetime.now(LDN).strftime("%Y-%m-%d")
    with open(LOG) as f:
        return sum(1 for r in csv.DictReader(f) if r["date_uk"] == today and r["strategy"] == strategy)


def tick(ig, dry=False):
    now = time.time()
    lt = dt.datetime.now(LDN)
    st = load()
    live = None
    for name, ysym in MARKETS:
        epic = bb.resolve(ig, bb.load_state(), name, *next((g, t) for n, g, t in bb.BASKET if n == name))
        sn = bb.snapshot(ig, epic)
        if not sn["bid"] or sn["status"] != "TRADEABLE":
            continue
        mid = (sn["bid"] + sn["offer"]) / 2
        if name not in _seeded:
            seed(name, ysym, mid, 300)
            seed(name, ysym, mid, 60)
            _seeded.add(name)
        closed5 = update(name, mid, now, 300)
        closed1 = update(name, mid, now, 60)
        try:
            look(name, sn, mid, lt, st)
        except Exception as e:  # noqa: BLE001 - the dashboard must never stop trading
            LIVE[name] = {"error": str(e)[:80]}
        for key in [k for k in st["open"] if k.split("|")[0] == name]:
            if live is None:
                live = {p["position"]["dealId"] for p in ig.req("GET", "/positions", 2).get("positions", [])}
            manage(ig, st, key, st["open"][key], sn, mid, dry, live)
        ok_day = lt.weekday() < 5 and pot() >= POT_GBP / 2
        # 5-minute reversal scalps
        if name not in st["open"] and closed5 and ok_day and HOURS[0] <= lt.time() < HOURS[1]:
            b = _bars[name][:-1]
            a = atr(b)
            sig = None
            r0, r1 = rsi([x["c"] for x in b])
            if a and r0 is not None:
                if r0 < 30 <= r1:
                    sig = ("RSI 30/70", "BUY")
                elif r0 > 70 >= r1:
                    sig = ("RSI 30/70", "SELL")
            s5 = stoch(b)
            if a and not sig and s5:
                k0, d0, k1, d1 = s5
                if k0 <= d0 and k1 > d1 and k1 < 20:
                    sig = ("Stochastic 20/80", "BUY")
                elif k0 >= d0 and k1 < d1 and k1 > 80:
                    sig = ("Stochastic 20/80", "SELL")
            if sig:
                enter(ig, st, name, name, epic, sig, sn, mid, a, MAX_HOLD, dry)
        # 1-minute momentum ('bandwagon')
        k1m = name + "|1m"
        if k1m not in st["open"] and closed1 and ok_day and MOM_HOURS[0] <= lt.time() < MOM_HOURS[1] \
                and trades_today("1-min momentum") < MOM_MAX_PER_DAY:
            b = _bars[k1m][:-1]
            if len(b) >= 22:
                last, prev = b[-1], b[-6:-1]
                usual = sum(abs(x["c"] - x["o"]) for x in b[-21:-1]) / 20
                rng = sum(x["h"] - x["l"] for x in b[-21:-1]) / 20
                move = last["c"] - last["o"]
                if usual > 0 and abs(move) > 1.5 * usual:
                    if move > 0 and last["c"] > max(x["h"] for x in prev):
                        enter(ig, st, name, k1m, epic, ("1-min momentum", "BUY"), sn, mid, 2 * rng, MOM_HOLD, dry)
                    elif move < 0 and last["c"] < min(x["l"] for x in prev):
                        enter(ig, st, name, k1m, epic, ("1-min momentum", "SELL"), sn, mid, 2 * rng, MOM_HOLD, dry)
    if not dry:
        save(st)


def look(name, sn, mid, lt, st):
    """Record what the scalp strategies see (prices, RSI, stochastic, momentum) for the dashboard."""
    b5, b1 = _bars.get(name, []), _bars.get(name + "|1m", [])
    r0, r1 = rsi([x["c"] for x in b5])
    s5 = stoch(b5)
    a = atr(b5)
    mom = None
    if len(b1) >= 22:
        usual = sum(abs(x["c"] - x["o"]) for x in b1[-21:-1]) / 20
        mom = abs(b1[-1]["c"] - b1[-1]["o"]) / usual if usual else None
    in5 = HOURS[0] <= lt.time() < HOURS[1] and lt.weekday() < 5
    in1 = MOM_HOURS[0] <= lt.time() < MOM_HOURS[1] and lt.weekday() < 5
    LIVE[name] = {
        "bid": sn["bid"], "offer": sn["offer"], "spread": round(sn["offer"] - sn["bid"], 2), "mid": round(mid, 2),
        "rsi": None if r1 is None else round(r1, 1), "stoch_k": None if not s5 else round(s5[2], 1),
        "stoch_d": None if not s5 else round(s5[3], 1), "atr5": None if a is None else round(a, 2),
        "mom_ratio": None if mom is None else round(mom, 2), "hours5": in5, "hours1": in1,
        "open5": name in st["open"], "open1": name + "|1m" in st["open"],
        "mins": [round(x["c"], 2) for x in b1[-60:]], "t": lt.strftime("%H:%M:%S"),
    }


def enter(ig, st, name, key, epic, sig, sn, mid, a, hold, dry):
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
    sp = sn["offer"] - sn["bid"]
    used = sum(p["size"] * p["entry"] * 0.05 for p in st["open"].values())
    bot.notify("%s %s (scalp: %s)" % (side, name, strat),
               bb.money_msg(sn["min"], res.get("level"), res.get("stopLevel"), sn["min"] * mid * sn["margin"], sn["min"] * d,
                            sp * sn["min"], pot(), used + sn["min"] * mid * sn["margin"], "target %s" % res.get("limitLevel"))
               .replace("Balance ", "Scalp pot "), "arrow_up" if side == "BUY" else "arrow_down")
    st["open"][key] = {"hold_s": hold.total_seconds(), "strategy": strat, "dealId": res["dealId"], "dir": side, "size": sn["min"], "entry": res.get("level") or mid,
                        "stop": res.get("stopLevel"), "limit": res.get("limitLevel"), "spread": sn["offer"] - sn["bid"],
                        "ts": time.time(), "time": dt.datetime.now(LDN).strftime("%H:%M")}


def manage(ig, st, key, pos, sn, mid, dry, live):
    name = key.split("|")[0]
    d = 1 if pos["dir"] == "BUY" else -1
    lvl = how = None
    if pos["dealId"] not in live:
        # IG closed it at the target or the stop: whichever is nearer the current price
        cands = [x for x in (pos.get("limit"), pos.get("stop")) if x]
        lvl = min(cands, key=lambda x: abs(x - mid)) if cands else mid
        how = "target hit" if lvl == pos.get("limit") else "stop hit"
    elif time.time() - pos["ts"] > pos.get("hold_s", MAX_HOLD.total_seconds()) and not dry:
        res = ig.close(pos["dealId"], pos["dir"], pos["size"])
        if res.get("dealStatus") != "ACCEPTED":
            return
        lvl, how = res.get("level"), "%d-minute time limit" % (pos.get("hold_s", 1200) // 60)
    if lvl is None:
        return
    pts = (float(lvl) - pos["entry"]) * d
    log([dt.datetime.now(LDN).strftime("%Y-%m-%d"), pos["strategy"], name, pos["dir"], pos["size"], pos["time"], pos["entry"],
         round(pos["spread"], 2), dt.datetime.now(LDN).strftime("%H:%M"), lvl, round(pts, 2), round(pts * pos["size"], 2), how])
    print("%s SCALP closed %s %s: %+.1f pts = %s (%s). Scalp pot now £%.2f"
          % (dt.datetime.now(LDN).strftime("%H:%M:%S"), name, pos["dir"], pts, bot.money(pts * pos["size"]), how, pot()))
    bot.notify("CLOSED %s %s" % (name, bot.money(pts * pos["size"])),
               "%+.1f pts (scalp: %s, %s)\nMargin of £%.2f returned to the scalp pot.\nResult after costs: %s (spread cost was £%.2f)\nScalp pot now £%.2f"
               % (pts, pos["strategy"], how, pos["size"] * pos["entry"] * 0.05, bot.money(pts * pos["size"]), pos["spread"] * pos["size"], pot()), "white_check_mark" if pts > 0 else "x")
    del st["open"][key]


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
        lines.append("  open: %s %s %s at %s since %s" % (p["strategy"], n.split("|")[0], p["dir"], p["entry"], p["time"]))
    return "\n".join(lines)
