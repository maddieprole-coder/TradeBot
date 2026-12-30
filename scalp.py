"""
SCALPING EXPERIMENT (IG DEMO only, IG's smallest bet, its own separate £100 pot).
Our backtests said these textbook scalps LOSE after the spread; this runs them on real IG fills to see for sure.
It does NOT touch the main bankroll, so it can't shrink the tested strategies' bet sizes.

Runs inside the 20-second watcher (basket_bot.py watch). Builds 5-minute bars from IG's live prices
(seeded with Yahoo's recent 5-minute index data), so it costs none of IG's price-data allowance.

  RSI 30/70 (investing.co.uk)    : RSI(14) crosses up through 30 -> BUY; down through 70 -> SELL
  Stochastic 20/80 (investing)   : %K crosses above %D below 20 -> BUY; below %D above 80 -> SELL
  Each: target 1 x ATR(14), stop 1 x ATR(14), out after 20 minutes.
  Markets, each only in its busy hours (UK time) when spreads are tight - see MARKETS below.
  1-min momentum ('bandwagon'): a 1-minute bar moves 1.5x its usual size AND breaks the last 5 bars' high/low ->
                                   jump in that direction. Target = stop = 2x the usual 1-minute range, out after
                                   3 minutes. Max 30 a day. 2:35pm-8:45pm UK.
  One open trade per market per style (5-minute and 1-minute) at a time.
"""
import calendar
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
T = dt.time
# name, IG epic guess, IG search term, Yahoo symbol (seeds the bars), busy hours (UK) when it may open scalps
MARKETS = [("US 500", "IX.D.SPTRD.DAILY.IP", "US 500", "^GSPC", T(14, 40), T(21, 55)),
           ("US Tech 100", "IX.D.NASDAQ.CASH.IP", "US Tech 100", "^NDX", T(14, 40), T(21, 55)),
           ("Germany 40", "IX.D.DAX.DAILY.IP", "Germany 40", "^GDAXI", T(8, 10), T(16, 15)),
           ("France 40", "IX.D.CAC.DAILY.IP", "France 40", "^FCHI", T(8, 10), T(16, 15)),
           ("FTSE 100", "IX.D.FTSE.DAILY.IP", "FTSE 100", "^FTSE", T(8, 10), T(16, 15)),
           ("EUR/USD", "CS.D.EURUSD.TODAY.IP", "EUR/USD", "EURUSD=X", T(8, 0), T(17, 0)),
           ("GBP/USD", "CS.D.GBPUSD.TODAY.IP", "GBP/USD", "GBPUSD=X", T(8, 0), T(17, 0)),
           # ASIA NIGHT SESSION (tracked separately; switch off with ASIA_SCALP=0 in settings.txt). Hours wrap past midnight.
           ("Australia 200", "IX.D.ASX.MONTH1.IP", "Australia 200", "^AXJO", T(23, 5), T(5, 0))]
# GOTOBI (USD/JPY, EUR/JPY): only inside its own few minutes on gotobi days (see GOTOBI below). Never a classic scalp.
MARKETS += [("US Russell 2000", "IX.D.RUSSELL.DAILY.IP", "US Russell 2000", "^RUT", T(0, 0), T(0, 0)),  # trial only
            ("EU Stocks 50", "IX.D.STXE.DAILY.IP", "EU Stocks 50", "^STOXX50E", T(0, 0), T(0, 0)),  # trial only (16 Dec)
            ("Spain 35", "IX.D.IBEX.DAILY.IP", "Spain 35", "^IBEX", T(0, 0), T(0, 0)),  # trial only
            ("Gold", "CS.D.USCGC.TODAY.IP", "Spot Gold", "GC=F", T(0, 0), T(0, 0)),  # trial only (spot gold)
            ("Italy 40", "IX.D.MIB.DAILY.IP", "Italy 40", "FTSEMIB.MI", T(0, 0), T(0, 0)),  # 5-min ORB only
            ("USD/JPY", "CS.D.USDJPY.TODAY.IP", "USD/JPY", "JPY=X", T(0, 0), T(0, 0)),
            ("Wall Street", "IX.D.DOW.DAILY.IP", "Wall Street", "^DJI", T(0, 0), T(0, 0)),  # fast test only
            ("EUR/JPY", "CS.D.EURJPY.TODAY.IP", "EUR/JPY", "EURJPY=X", T(0, 0), T(0, 0))]
ASIA = {"Australia 200"}  # Japan 225 left out: IG's smallest bet needs ~£117 margin, more than the scalp pot
# Dropped after the 60-day history test: Gold (-1.95bp a trade) and EU Stocks 50 (-2.46bp a trade).
# Stops at 21:55: IG charges overnight funding on trades open at 22:00, and US futures pause 22:00-23:00.
# Widest spread allowed (points): about 1.5x the normal busy-hours spread. Wider than this = wait, don't trade.
MAX_SPREAD = {"US 500": 0.8, "US Tech 100": 2.0, "Germany 40": 2.5, "France 40": 2.0, "EU Stocks 50": 2.5,
              "FTSE 100": 1.6, "EUR/USD": 1.2, "GBP/USD": 2.0, "Gold": 1.3, "Australia 200": 1.6}


def asia_on():
    try:
        return bot.read_kv(bot.SETTINGS_FILE).get("ASIA_SCALP", "1").strip() != "0"
    except Exception:  # noqa: BLE001
        return True


def setting(key, default=""):
    try:
        return bot.read_kv(bot.SETTINGS_FILE).get(key, default).strip()
    except Exception:  # noqa: BLE001
        return default


def orb_mode():
    """SCALP_MODE=orb5 in settings.txt: the 5-minute opening-range breakout replaces the old scalp rules."""
    return setting("SCALP_MODE", "classic").lower() == "orb5"


def counted(r):
    """Does this closed scalp count towards the pot? Only trades opened after SCALP_START (a restart at £100),
    and on the restart day only the new 5-min ORB trades (the old scalps closed at the restart don't count)."""
    if r.get("strategy", "").startswith(FAST_PREFIX):  # the fast test scalp has its own pot (see fast_pot)
        return False
    if r.get("market") == "Gold":  # gold scalps removed on 15 Dec at the user's request: kept in the log, never counted
        return False
    start = setting("SCALP_START", "")
    if not start:
        return True
    opened = "%s %s" % (r.get("date_uk", "")[:10], r.get("entry_time", "00:00"))
    if opened < start:
        return False
    return not (r.get("date_uk", "")[:10] == start[:10] and is_classic(r.get("strategy", "")))


def is_classic(strategy):
    """The old fast scalps (switched off by the ORB restart). Everything else (ORB, Gotobi, Trial) is new."""
    return strategy.replace(" (Asia)", "") in ("RSI 30/70", "Stochastic 20/80", "1-min momentum")


def in_session(name, h0, h1, lt):
    """Inside the market's scalping hours on a trading day. Sessions that wrap past midnight belong to the next day."""
    if name in ASIA and not asia_on():
        return False
    t = lt.time()
    if h0 == h1:  # no classic scalping hours (e.g. the gotobi markets)
        return False
    if h0 < h1:
        return h0 <= t < h1 and lt.weekday() < 5
    if t >= h0:
        return lt.weekday() in (6, 0, 1, 2, 3)  # Sun-Thu evening = Mon-Fri session
    return t < h1 and lt.weekday() < 5
LOCK_AT_R, LOCK_KEEP_R = 3.0, 0.5  # 30 Dec, user: "switch to the 3R lock rule". R = entry to the first stop. When open profit
#   reaches 3R, the stop moves to +0.5R. Same on every market (the £ rule hit Germany often, the US almost never).
#   3-year test (results/scalp-be-test.txt): none £575, 3R lock 0.5R £542, £3 lock £1 £472, 1R lock 0.5R £226.
LOCKS = [(3, 1)]  # NOT USED since 30 Dec. 21 Dec, user: "at £3 it goes to £1". 3-year test: none £575, lock 0 £518, lock £1 £472, more steps £358 (worse). (open profit £ reached, profit £ locked by the stop)
BE_TRIGGER_GBP = 3.0  # (the first step, before 21 Dec 13:00 it locked £0) 21 Dec, user: once a scalp is £3 in profit, move its stop to the entry price (replaces the £2.50 close;
#                       test on 44 trades: £47.99 vs £44.02 holding vs ~£30 closing at £2.50)
TAKE_PROFIT_GBP = 2.5  # NOT USED since 21 Dec (kept for the record). (raised from £2, 17 Dec) 17 Dec, user: "any scalp in over £2 profit close" (any scalp, open profit at the closing price)
DAILY_LOSS_LIMIT = 10   # (raised from £5 on 15 Dec: "pile as much in as possible") £: the scalp pot's closed losses today reach this -> no more scalps until tomorrow
SPIKE_SKIP = 6          # a 1-minute move over 6x normal = news shock: don't jump on it (prices slip, spreads blow out)
MAX_MARGIN_PCT = 55   # skip a market if IG's smallest bet would tie up more than this % of the scalp pot
MAX_HOLD = dt.timedelta(minutes=20)
# 5-minute opening-range breakout (Zarattini & Aziz 2023; our 3-year test: positive in both halves on US Tech 100,
# Germany 40, France 40). Direction of the first 5-minute bar; stop at its other end; target 10x the risk; else out at the close.
NY = ZoneInfo("America/New_York")
ORB_NAME = "5-min ORB"
# 15 Dec 2026, ORB on 19 markets (3 years): US 500 lost before Jul 2025 (-1.75bp a trade) -> dropped.
# Italy 40 was positive in both periods (+1.1bp, +2.2bp), like Germany 40 / France 40 / US Tech 100 -> added.
# None of these reach t over 2 on its own: they stay on trial, judged by their real IG results.
ORB = {"Germany 40": (LDN, T(8, 0), T(16, 25)),  # France 40 removed 18 Dec (user): 3 losses in 3 days
       "US Tech 100": (NY, T(9, 30), T(15, 59))}  # Italy 40 removed 16 Dec (user: Europe = Germany and France only)
ORB_TARGET_R = 10
# 30 Dec, user ("go for it"): one side only. 3-year check (results/weak-spots.txt), avg bp early half / late half:
#   Germany 40 SELL: 5-min ORB +4.5/-0.3, 30-min ORB +0.4/0.0 (BUY +1.4/+1.9) -> BUY only. Live: 5 of 5 SELL lost.
#   US Tech 100 1-min ORB BUY: -0.6/+0.1 (SELL +4.5/+5.0) -> SELL only. Live: 1 win in 8.
ONE_SIDE = {"5-min ORB Germany 40": 1, "Germany 40 30-min ORB": 1, "US Tech 100 1-min ORB": -1}
ORB_LATE_MIN = 10  # if the bot wasn't watching within 10 minutes of the first bar closing, skip that market today
# GOTOBI (9-year test, 2018-2026, after IG's spread: USD/JPY +1.8bp a trade t=6.0, won 8 of 9 years; normal days ~0).
# On the 5th/10th/15th/20th/25th/30th and the month's last day (Tokyo business days only), Japanese firms buy dollars
# up to the 9:55 Tokyo price fix. Once the fix is done the buying stops and the yen usually gains for a few minutes.
# SELL at 9:55:00 Tokyo, out at 10:15 Tokyo. Most of the edge is in the first minute, so it must enter within seconds.
TOKYO = ZoneInfo("Asia/Tokyo")
GOTOBI_NAME = "Gotobi"
GOTOBI = {"USD/JPY", "EUR/JPY"}
GOTOBI_IN, GOTOBI_OUT = T(9, 55), T(10, 15)
GOTOBI_STOP_BP = 15     # stop 15bp away (the test: a 15bp stop kept the edge)
GOTOBI_LATE_S = 45      # later than 45 s after 9:55:00 Tokyo = skip (the edge halves by 9:56)
GOTOBI_MAX_SPREAD = {"USD/JPY": 2.0, "EUR/JPY": 3.0}  # points (pips); wider = skip
try:
    import holidays as _hol
    _JP = _hol.Japan(years=range(2025, 2031))
except Exception:  # noqa: BLE001 - weekends and the year-end break are still skipped
    _JP = {}
# TRIAL GROUP (15 Dec 2026): won in BOTH test periods after IG's spread, but not strongly enough to pass the strict
# test on its own. Smallest stake, labelled "Trial:", judged on real IG demo results after about 4 weeks.
#  key: (market, time zone, open, close, range minutes, mode, target R or None = hold to the close)
#  mode "orb": go the way of the first N minutes, stop at the other end of the range.
#  mode "break": wait for price to leave the first N-minute range, go that way, stop at the range middle.
TRIAL = {"US Tech 100 3-min ORB": ("US Tech 100", NY, T(9, 30), T(15, 59), 3, "orb", None),       # +6.2bp, then +2.4bp
         "Russell 15-min breakout": ("US Russell 2000", NY, T(9, 30), T(15, 59), 15, "break", None),  # +2.1bp, then +2.5bp
         # "Spain 35 5-min ORB" removed 16 Dec (user: Europe = Germany and France only)
         # 16 Dec 08:20, user: "I just want some scalp trades open". NOT tested on Europe (30-min ORB tested only on Russell)
         "Germany 40 30-min ORB": ("Germany 40", LDN, T(8, 0), T(16, 25), 30, "orb", None),
         # "France 40 30-min ORB" removed 18 Dec (user)
         "EU Stocks 50 30-min ORB": ("EU Stocks 50", LDN, T(8, 0), T(16, 25), 30, "orb", None),
         "EU Stocks 50 5-min ORB": ("EU Stocks 50", LDN, T(8, 0), T(16, 25), 5, "orb", 5),         # -0.1bp, then +2.8bp: user's small trial, 16 Dec
         # added 15 Dec 14:15 ("pile as much in as possible"): also positive in both periods, weaker / overlapping
         "US Tech 100 1-min ORB": ("US Tech 100", NY, T(9, 30), T(15, 59), 1, "orb", None),         # +4.4bp, then +1.9bp
         "US Tech 100 5-min breakout": ("US Tech 100", NY, T(9, 30), T(15, 59), 5, "break", 2),     # +0.2bp, then +2.1bp
         "Russell 30-min ORB": ("US Russell 2000", NY, T(9, 30), T(15, 59), 30, "orb", None),       # +1.1bp, then +2.6bp
         "US 500 15-min breakout": ("US 500", NY, T(9, 30), T(15, 59), 15, "break", 2)}             # +1.5bp, then +0.4bp
TRIAL_GOLD = "Trial: Gold squeeze"  # 5-min Bollinger squeeze breakout, UK 08:00-12:00 and 13:30-17:00 (+1.5bp, then +2.8bp)
MARGIN_USE = 0.9  # 16 Dec: back inside the pot (user: 'stick to the £100'): open scalps use at most 90% of it
MARGIN_OVER_POT = {"Gold"}  # demo only: the user chose to allow spot gold's ~£183 smallest-bet margin (more than the pot)
BAR = 300
MOM_HOLD = dt.timedelta(minutes=3)
MOM_MAX_PER_DAY = 60

_bars = {}     # market or market+"|1m" -> list of {"t","o","h","l","c"} (t = bar start, epoch seconds)
_seeded = set()
_epics = {}
_skip = {}     # market -> reason it can't be scalped today (e.g. smallest bet too big for the pot)
LIVE = {}  # what each scalp strategy is looking at right now (for the live dashboard)


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"open": {}}


# FAST TEST SCALP (21 Dec, user: "an exciting test scalp that will open and close a lot, in a separate thing").
# Not a tested edge: a live experiment. Its own £100 pot (margin too), no phone alerts.
# Rule: if the price moved `move` points or more in the last minute, go with it. Stop and target `stop` points.
# Out after FAST_HOLD at the latest. One trade per market at a time. Stops for the day after FAST_MAX trades or a £FAST_LOSS loss.
FAST_PREFIX = "Fast:"
FAST_ON = False  # 21 Dec, user: stop the fast test; its tab became the "Was £2.50 right?" check
PRETEND_ON = False  # 21 Dec, user: "you can remove pretend now" (pretend.py and its log are kept)
# market: (UK start, UK end, move pts, stop pts, £/pt, widest spread). Moves are about 3bp a minute.
FAST = {"US Tech 100": (T(8, 0), T(20, 55), 8.0, 10.0, 0.02, 2.0),
        "Germany 40": (T(8, 0), T(16, 25), 8.0, 10.0, 0.04, 2.5),
        "US 500": (T(14, 30), T(20, 55), 2.0, 3.0, 0.04, 0.8),
        "US Russell 2000": (T(14, 30), T(20, 55), 1.0, 1.5, 0.04, 0.5),
        # added 21 Dec 10:35 (user: "there are more markets out there"). France 40 and Gold left out: the user removed them.
        "FTSE 100": (T(8, 0), T(16, 25), 3.0, 4.0, 0.04, 1.6),
        "EU Stocks 50": (T(8, 0), T(16, 25), 2.5, 4.0, 0.04, 2.0),
        "Wall Street": (T(14, 30), T(20, 55), 15.0, 20.0, 0.02, 3.5),
        "EUR/USD": (T(8, 0), T(17, 0), 3.0, 4.0, 0.04, 1.2),
        "GBP/USD": (T(8, 0), T(17, 0), 3.0, 5.0, 0.04, 2.0),
        "USD/JPY": (T(8, 0), T(17, 0), 4.0, 5.0, 0.04, 1.5)}
FAST_HOLD = dt.timedelta(minutes=3)
FAST_MAX, FAST_LOSS = 150, 10.0


def fast_rows(today_only=False):
    if not os.path.exists(LOG):
        return []
    today = dt.datetime.now(LDN).strftime("%Y-%m-%d")
    with open(LOG) as f:
        return [r for r in csv.DictReader(f) if r["profit_gbp"] and r["strategy"].startswith(FAST_PREFIX)
                and (not today_only or r["date_uk"] == today)]


def fast_pot():
    return POT_GBP + sum(float(r["profit_gbp"]) for r in fast_rows())


def fast_window(name):
    if not FAST_ON or name not in FAST:
        return False
    a, b = FAST[name][:2]
    loc = dt.datetime.now(LDN)
    return loc.weekday() < 5 and a <= loc.time() < b


def fast_step(ig, st, name, epic, sn, mid, dry):
    move_min, stop_d, size, max_sp = FAST[name][2:]
    allr = st.setdefault("fast", {})
    if "day" in allr:  # the first version kept one record for US Tech 100 only
        allr.clear()
    rec = allr.setdefault(name, {})
    today = dt.datetime.now(LDN).strftime("%Y-%m-%d")
    if rec.get("day") != today:
        rec.clear()
        rec.update(day=today, n=0, hist=[])
    now = time.time()
    rec["hist"] = [h for h in rec["hist"] if now - h[0] <= 75] + [[now, mid]]
    key = name + "|fast"
    if key in st["open"] or not fast_window(name) or now - rec.get("last", 0) < 60:
        return
    old = [h for h in rec["hist"] if 50 <= now - h[0] <= 75]
    if not old:
        return
    move = mid - old[0][1]
    if abs(move) < move_min:
        return
    rows = fast_rows(True)
    if len(rows) >= FAST_MAX or sum(float(r["profit_gbp"]) for r in rows) <= -FAST_LOSS:
        if not rec.get("stopped"):
            rec["stopped"] = True
            print("  fast test: done for today (%d trades or the £%g loss limit)" % (len(rows), FAST_LOSS))
        return
    if sn["offer"] - sn["bid"] > max_sp:
        return
    used = sum(p["size"] * p["entry"] * p.get("mf", 0.05) for p in st["open"].values() if p["strategy"].startswith(FAST_PREFIX))
    if used + size * mid * sn["margin"] > fast_pot() * MARGIN_USE:
        return  # the fast pot's own money is all in use
    side = "BUY" if move > 0 else "SELL"
    stop_d = max(stop_d, sn.get("min_stop", 0) * 1.1)  # IG refuses a stop nearer than its minimum (Germany 40, 21 Dec)
    rec["last"], rec["n"] = now, rec["n"] + 1
    enter(ig, st, name, key, epic, ("Fast: %s 1-min momentum" % name, side), sn, mid, None, FAST_HOLD, dry, stop_d, stop_d,
          size=max(size, sn["min"]))


# "WAS £2.50 RIGHT?" (21 Dec, user): after a trade is closed early (the £2.50 rule, or by hand on IG), keep following
# the price as if it were still open, until its own stop, target or time limit. Then log both results side by side.
TP_LOG = os.path.join(bot.HERE, "tp_review.csv")
TP_COLS = ["date_uk", "strategy", "market", "direction", "stake", "entry", "closed_at", "taken_exit", "taken_gbp",
           "held_until", "held_exit", "held_gbp", "held_how", "verdict", "difference_gbp"]


def shadow_start(st, key, pos, lvl, how):
    st.setdefault("shadow", {})["%s|%d" % (key, pos["ts"])] = dict(
        market=key.split("|")[0], strategy=pos["strategy"], dir=pos["dir"], size=pos["size"], entry=pos["entry"],
        stop=pos.get("stop"), limit=pos.get("limit"), end=pos["ts"] + pos.get("hold_s", MAX_HOLD.total_seconds()),
        taken=float(lvl), how=how, closed=dt.datetime.now(LDN).strftime("%H:%M"), day=dt.datetime.now(LDN).strftime("%Y-%m-%d"))
    print("  £2.50 check: now following %s %s as if still open" % (key.split("|")[0], pos["dir"]))


def shadow_step(st, name, sn, mid):
    for k, v in list(st.get("shadow", {}).items()):
        if v["market"] != name:
            continue
        d = 1 if v["dir"] == "BUY" else -1
        px = sn["bid"] if d > 0 else sn["offer"]  # the price it would close at
        out = how = None
        if v.get("stop") and (px - v["stop"]) * d <= 0:
            out, how = v["stop"], "its stop"
        elif v.get("limit") and (px - v["limit"]) * d >= 0:
            out, how = v["limit"], "its target"
        elif time.time() >= v["end"]:
            out, how = px, "its time limit"
        if out is None:
            continue
        taken = (v["taken"] - v["entry"]) * d * v["size"]
        held = (out - v["entry"]) * d * v["size"]
        verdict = "right" if taken >= held else "wrong"
        new = not os.path.exists(TP_LOG)
        with open(TP_LOG, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(TP_COLS)
            w.writerow([v["day"], v["strategy"], v["market"], v["dir"], v["size"], v["entry"], v["closed"], v["taken"],
                        round(taken, 2), dt.datetime.now(LDN).strftime("%H:%M"), round(out, 2), round(held, 2), how,
                        verdict, round(taken - held, 2)])
        print("  £2.50 check %s: taking it was %s (took %s, holding to %s gave %s)"
              % (name, verdict.upper(), bot.money(taken), how, bot.money(held)))
        del st["shadow"][k]


ADOPT = os.path.join(bot.HERE, "scalp_adopt.json")


def adopt(st):
    """Give back scalps the bot lost track of (and closes it did not log), listed by hand in scalp_adopt.json. Each only once."""
    try:
        with open(ADOPT) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return
    done = st.setdefault("adopted", [])
    for key, pos in d.get("open", {}).items():
        if pos["dealId"] not in done:
            st["open"][key] = pos
            done.append(pos["dealId"])
            print("  scalp: took back %s %s (%s)" % (key.split("|")[0], pos["dir"], pos["strategy"]))
    for rid, fx in d.get("fix", {}).items():
        if rid not in done and os.path.exists(LOG):
            with open(LOG) as f:
                rows = list(csv.reader(f))
            hit = [i for i, r in enumerate(rows) if r[:3] == fx["match"][:3] and r[5] == fx["match"][3]]
            if hit:
                rows[hit[-1]] = fx["row"]
                with open(LOG, "w", newline="") as f:
                    csv.writer(f).writerows(rows)
                print("  scalp: corrected the log for %s: %s" % (rid, bot.money(fx["row"][11])))
            done.append(rid)
    for rid, row in d.get("closed", {}).items():
        if rid not in done:
            log(row)
            done.append(rid)
            print("  scalp: logged the missed close %s: %s" % (rid, bot.money(row[11])))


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


def pot(asia=False, before=None):
    """Scalp pot: £100 plus closed scalp results. The day session and Asia nights are separate pots.
    before='YYYY-MM-DD' counts only trades closed before that day (the pot at the start of the day)."""
    total = POT_GBP
    if os.path.exists(LOG):
        with open(LOG) as f:
            total += sum(float(r["profit_gbp"]) for r in csv.DictReader(f)
                         if r["profit_gbp"] and counted(r) and r["strategy"].endswith("(Asia)") == asia and (before is None or r["date_uk"][:10] < before))
    return total


def start_pot(asia=False):
    """The pot at the start of today: bets for the whole day are sized from this."""
    return pot(asia, dt.datetime.now(LDN).strftime("%Y-%m-%d"))


def exact_stake(sn, asia=False):
    """Compounding: IG's smallest bet x (start-of-day pot / £100)."""
    return sn["min"] * start_pot(asia) / POT_GBP


def stake_for(sn, asia=False, name=""):
    """The exact stake in IG's 1p steps, with the penny carry (see basket_bot.carry_peek)."""
    return bb.carry_peek(("asia|" if asia else "scalp|") + name, exact_stake(sn, asia), sn["min"])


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

def today_pl(asia=False):
    if not os.path.exists(LOG):
        return 0.0
    today = dt.datetime.now(LDN).strftime("%Y-%m-%d")
    with open(LOG) as f:
        return sum(float(r["profit_gbp"]) for r in csv.DictReader(f)
                   if r["date_uk"] == today and r["profit_gbp"] and counted(r) and r["strategy"].endswith("(Asia)") == asia)


def trades_today(strategy):
    if not os.path.exists(LOG):
        return 0
    today = dt.datetime.now(LDN).strftime("%Y-%m-%d")
    with open(LOG) as f:
        return sum(1 for r in csv.DictReader(f) if r["date_uk"] == today and r["strategy"] == strategy)


def snaps(ig, epics):
    """Prices for several markets in ONE request (IG limits requests per minute)."""
    out = {}
    try:
        d = ig.req("GET", "/markets", 2, params={"epics": ",".join(epics)})
        for m in d.get("marketDetails", []):
            sn, rules, ins = m.get("snapshot", {}), m.get("dealingRules", {}), m.get("instrument", {})
            mf = ins.get("marginFactor")
            mf = float(mf) / 100 if mf and ins.get("marginFactorUnit", "PERCENTAGE") == "PERCENTAGE" else 0.05
            ms = rules.get("minNormalStopOrLimitDistance") or {}
            out[ins.get("epic")] = {"bid": sn.get("bid"), "offer": sn.get("offer"), "pct": sn.get("percentageChange"),
                                    "status": sn.get("marketStatus"), "min": float((rules.get("minDealSize") or {}).get("value") or 0.5),
                                    "margin": mf, "min_stop": float(ms.get("value") or 0) if ms.get("unit", "POINTS") == "POINTS" else 0}
    except bot.IGError as e:
        if "allowance" in str(e):
            raise
    for e in epics:  # anything the batch missed: one at a time
        if e not in out:
            out[e] = bb.snapshot(ig, e)
    return out


def tick(ig, dry=False):
    now = time.time()
    lt = dt.datetime.now(LDN)
    st = load()
    if not dry:
        adopt(st)
    live = None
    active = [m for m in MARKETS if (in_session(m[0], m[4], m[5], lt) and not orb_mode())
              or any(k.split("|")[0] == m[0] for k in st["open"]) or (orb_mode() and orb_window(m[0])) or gotobi_window(m[0])
              or (orb_mode() and trial_window(m[0])) or fast_window(m[0])
              or any(v["market"] == m[0] for v in st.get("shadow", {}).values())]
    if orb_mode():
        for key, pos in st["open"].items():  # switching to the 5-min ORB: close the old scalps now
            if is_classic(pos["strategy"]) and pos.get("hold_s") != 0:
                pos["hold_s"], pos["close_reason"] = 0, "closed at the 5-min ORB restart"
                print("  scalp: closing the old %s scalp on %s (switching to the 5-min ORB)" % (pos["strategy"], key.split("|")[0]))
    for name in [n for n in LIVE if n not in {m[0] for m in active}]:
        del LIVE[name]
    if lt.strftime("%Y-%m-%d") != _skip.get("_day"):
        _skip.clear()
        _skip["_day"] = lt.strftime("%Y-%m-%d")
    for m in active:
        if m[0] not in _epics:
            _epics[m[0]] = bb.resolve(ig, {"epics": {}}, m[0], m[1], m[2])
    pretend, extra = None, []
    try:
        if not PRETEND_ON:
            raise StopIteration  # the Pretend experiment is off (user, 21 Dec)
        import pretend
        extra = [m for m in pretend.EXTRA if in_session(m[0], m[4], m[5], lt)
                 or any(p["market"] == m[0] for p in pretend.load()["open"].values())]
        for m in extra:
            if m[0] not in _epics:
                _epics[m[0]] = bb.resolve(ig, {"epics": {}}, m[0], m[1], m[2])
    except StopIteration:
        pass
    except Exception as e:  # noqa: BLE001 - pretend trading must never stop real trading
        print("  (pretend hiccup: %s)" % str(e)[:100])
        pretend, extra = None, []
    epics = [_epics[m[0]] for m in active + extra if _epics.get(m[0])]
    sns = snaps(ig, list(dict.fromkeys(epics))) if epics else {}
    prices = {}
    for name, guess, term, ysym, h0, h1 in active:
        epic = _epics.get(name)
        sn = sns.get(epic)
        if not sn or not sn["bid"] or sn["status"] != "TRADEABLE":
            continue
        mid = (sn["bid"] + sn["offer"]) / 2
        if name not in _seeded:
            seed(name, ysym, mid, 300)
            seed(name, ysym, mid, 60)
            _seeded.add(name)
        closed5 = update(name, mid, now, 300)
        closed1 = update(name, mid, now, 60)
        try:
            look(name, sn, mid, lt, st, h0, h1)
        except Exception as e:  # noqa: BLE001 - the dashboard must never stop trading
            LIVE[name] = {"error": str(e)[:80]}
        if in_session(name, h0, h1, lt):
            prices[name] = sn
        for key in [k for k in st["open"] if k.split("|")[0] == name]:
            if live is None:
                live = {p["position"]["dealId"] for p in ig.req("GET", "/positions", 2).get("positions", [])}
            manage(ig, st, key, st["open"][key], sn, mid, dry, live)
        try:
            shadow_step(st, name, sn, mid)
        except (OSError, KeyError, ValueError, TypeError) as e:
            print("  (£2.50 check hiccup on %s: %s)" % (name, str(e)[:100]))
        if orb_mode() and name in ORB:
            try:
                orb_step(ig, st, name, _epics.get(name), sn, mid, dry)
            except (bot.IGError, OSError, KeyError, ValueError) as e:
                print("  (5-min ORB hiccup on %s: %s)" % (name, str(e)[:100]))
        if orb_mode():
            try:
                for tk, cfg in TRIAL.items():
                    if cfg[0] == name:
                        trial_step(ig, st, tk, cfg, _epics.get(name), sn, mid, dry)
                # Gold squeeze / walk-the-band removed 15 Dec 14:45 at the user's request (gold_squeeze / gold_walk kept below)
            except (bot.IGError, OSError, KeyError, ValueError) as e:
                print("  (trial hiccup on %s: %s)" % (name, str(e)[:100]))
        if name in FAST:
            try:
                fast_step(ig, st, name, _epics.get(name), sn, mid, dry)
            except (bot.IGError, OSError, KeyError, ValueError) as e:
                print("  (fast test hiccup on %s: %s)" % (name, str(e)[:100]))
        if name in GOTOBI:
            try:
                gotobi_step(ig, st, name, _epics.get(name), sn, mid, dry)
            except (bot.IGError, OSError, KeyError, ValueError) as e:
                print("  (gotobi hiccup on %s: %s)" % (name, str(e)[:100]))
        need = sn["min"] * mid * sn["margin"]
        if need > pot(name in ASIA) * MAX_MARGIN_PCT / 100:
            if name not in _skip:
                _skip[name] = "smallest bet £%s/pt needs £%.0f margin - too big for the scalp pot" % (sn["min"], need)
                print("  scalp: skipping %s today (%s)" % (name, _skip[name]))
            continue
        busy = in_session(name, h0, h1, lt) and sn["offer"] - sn["bid"] <= MAX_SPREAD.get(name, 9e9)
        ok_day = not orb_mode() and busy and pot(name in ASIA) >= POT_GBP / 2 and today_pl(name in ASIA) > -DAILY_LOSS_LIMIT
        # 5-minute reversal scalps
        if name not in st["open"] and closed5 and ok_day:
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
        if k1m not in st["open"] and closed1 and ok_day and trades_today("1-min momentum") < MOM_MAX_PER_DAY:
            b = _bars[k1m][:-1]
            if len(b) >= 22:
                last, prev = b[-1], b[-6:-1]
                usual = sum(abs(x["c"] - x["o"]) for x in b[-21:-1]) / 20
                rng = sum(x["h"] - x["l"] for x in b[-21:-1]) / 20
                move = last["c"] - last["o"]
                if usual > 0 and 1.5 * usual < abs(move) <= SPIKE_SKIP * usual:
                    if move > 0 and last["c"] > max(x["h"] for x in prev):
                        enter(ig, st, name, k1m, epic, ("1-min momentum", "BUY"), sn, mid, 2 * rng, MOM_HOLD, dry)
                    elif move < 0 and last["c"] < min(x["l"] for x in prev):
                        enter(ig, st, name, k1m, epic, ("1-min momentum", "SELL"), sn, mid, 2 * rng, MOM_HOLD, dry)
    if pretend:
        try:
            for name, guess, term, ysym, h0, h1 in extra:
                sn = sns.get(_epics.get(name))
                if not sn or not sn["bid"] or sn["status"] != "TRADEABLE":
                    continue
                mid = (sn["bid"] + sn["offer"]) / 2
                if name not in _seeded:
                    seed(name, ysym, mid, 300)
                    seed(name, ysym, mid, 60)
                    _seeded.add(name)
                update(name, mid, now, 300)
                update(name, mid, now, 60)
                prices[name] = sn
            pretend.step(prices, lt)
        except Exception as e:  # noqa: BLE001
            print("  (pretend hiccup: %s)" % str(e)[:100])
    if not dry:
        save(st)


def orb_window(name):
    """From a minute before the open until the close, on weekdays (in that market's own time zone)."""
    if name not in ORB:
        return False
    tz, a, z = ORB[name]
    loc = dt.datetime.now(tz)
    start = (dt.datetime.combine(loc.date(), a) - dt.timedelta(minutes=1)).time()
    return loc.weekday() < 5 and start <= loc.time() < z


def orb_step(ig, st, name, epic, sn, mid, dry):
    tz, t_open, t_close = ORB[name]
    loc = dt.datetime.now(tz)
    rec = st.setdefault("orb", {}).get(name)
    if not rec or rec.get("day") != loc.date().isoformat():
        rec = st["orb"][name] = {"day": loc.date().isoformat(), "done": False}
    if rec["done"] or loc.weekday() >= 5:
        return
    open_dt = dt.datetime.combine(loc.date(), t_open, tz)
    bar_end = open_dt + dt.timedelta(minutes=5)
    if open_dt <= loc < bar_end:  # our own record of the first bar, in case IG's price history isn't available
        rec.setdefault("o", mid)
        rec["h"], rec["l"], rec["c"] = max(rec.get("h", mid), mid), min(rec.get("l", mid), mid), mid
        LIVE.setdefault(name, {})["orb"] = "building the first 5-minute bar"
        return
    if loc < bar_end:
        return
    rec["done"] = True
    if loc > bar_end + dt.timedelta(minutes=ORB_LATE_MIN):
        print("  5-min ORB %s: missed today's open (the bot wasn't watching) - no trade" % name)
        return
    bar = None
    try:
        for b in ig.prices(epic, max_points=3, resolution="MINUTE_5", quiet=True):
            if b["t"] == open_dt.astimezone(dt.timezone.utc):
                bar = b
    except bot.IGError:
        pass
    src = "IG's 5-minute bar"
    if bar is None and rec.get("o") is not None:
        bar, src = {"o": rec["o"], "h": rec["h"], "l": rec["l"], "c": rec["c"]}, "our 20-second prices"
    if bar is None:
        print("  5-min ORB %s: no first-bar prices - no trade today" % name)
        return
    if bar["c"] == bar["o"]:
        print("  5-min ORB %s: first bar closed flat - no trade today" % name)
        return
    side = 1 if bar["c"] > bar["o"] else -1
    if ONE_SIDE.get("5-min ORB " + name, side) != side:
        print("  5-min ORB %s: first bar %s - this market trades %s only (3-year check) - no trade today"
              % (name, "UP" if side > 0 else "DOWN", "BUY" if side < 0 else "SELL"))
        return
    stop_lvl = bar["l"] if side > 0 else bar["h"]
    stop_d = (mid - stop_lvl) * side
    sp = sn["offer"] - sn["bid"]
    if stop_d <= sp:
        print("  5-min ORB %s: price is already back through the first bar (%s) - no trade" % (name, src))
        return
    stop_d = max(stop_d, sn.get("min_stop", 0))
    if today_pl() <= -DAILY_LOSS_LIMIT or pot() < POT_GBP / 2:
        print("  5-min ORB %s: skipped - scalp pot's daily loss limit / safety level" % name)
        return
    hold = dt.datetime.combine(loc.date(), t_close, tz) - loc
    print("  5-min ORB %s: first bar %s %.1f -> %.1f (%s): %s, stop at %.1f, target %dx the risk, out at %s"
          % (name, "UP" if side > 0 else "DOWN", bar["o"], bar["c"], src, "BUY" if side > 0 else "SELL", stop_lvl, ORB_TARGET_R,
             t_close.strftime("%H:%M")))
    enter(ig, st, name, name + "|orb", epic, (ORB_NAME, "BUY" if side > 0 else "SELL"), sn, mid, None, hold, dry,
          stop_d=stop_d, limit_d=ORB_TARGET_R * stop_d)
    if name + "|orb" in st["open"]:
        st["open"][name + "|orb"]["close_reason"] = "%s session close" % t_close.strftime("%H:%M")


def trial_window(name):
    for cfg in TRIAL.values():
        if cfg[0] == name:
            loc = dt.datetime.now(cfg[1])
            start = (dt.datetime.combine(loc.date(), cfg[2]) - dt.timedelta(minutes=1)).time()
            if loc.weekday() < 5 and start <= loc.time() < cfg[3]:
                return True
    return False


def gold_hours(lt):
    m = lt.hour * 60 + lt.minute
    return lt.weekday() < 5 and (8 * 60 <= m < 12 * 60 or 13 * 60 + 30 <= m < 17 * 60)


def trial_step(ig, st, key, cfg, epic, sn, mid, dry):
    name, tz, t_open, t_close, n_min, mode, tgt_r = cfg
    loc = dt.datetime.now(tz)
    rec = st.setdefault("trial", {}).get(key)
    if not rec or rec.get("day") != loc.date().isoformat():
        rec = st["trial"][key] = {"day": loc.date().isoformat(), "done": False}
        o5 = st.get("orb", {}).get(name) or st.get("trial", {}).get(name + " 5-min ORB") or {}  # added mid-range (16 Dec): start from the 5-min record
        if o5.get("day") == rec["day"] and o5.get("o") is not None:
            rec.update(o=o5["o"], h=o5["h"], l=o5["l"], c=o5["c"])
    if rec["done"] or loc.weekday() >= 5:
        return
    open_dt = dt.datetime.combine(loc.date(), t_open, tz)
    rng_end = open_dt + dt.timedelta(minutes=n_min)
    close_dt = dt.datetime.combine(loc.date(), t_close, tz)
    if loc < open_dt:
        return
    if loc < rng_end:  # build the opening range from our 20-second prices
        rec.setdefault("o", mid)
        rec["h"], rec["l"], rec["c"] = max(rec.get("h", mid), mid), min(rec.get("l", mid), mid), mid
        return
    if rec.get("o") is None:
        rec["done"] = True
        print("  Trial %s: the bot wasn't watching at the open - no trade today" % key)
        return
    if loc >= close_dt - dt.timedelta(minutes=30):
        rec["done"] = True
        return
    sp = sn["offer"] - sn["bid"]
    if mode == "orb":
        rec["done"] = True
        if loc > rng_end + dt.timedelta(minutes=3) or rec["c"] == rec["o"]:
            print("  Trial %s: too late or a flat range - no trade today" % key)
            return
        side = 1 if rec["c"] > rec["o"] else -1
        if ONE_SIDE.get(key, side) != side:
            print("  Trial %s: range %s - this one trades %s only (3-year check) - no trade today"
                  % (key, "UP" if side > 0 else "DOWN", "BUY" if side < 0 else "SELL"))
            return
        stop_lvl = rec["l"] if side > 0 else rec["h"]
    else:  # break: wait for price to leave the range
        side = 1 if mid > rec["h"] else -1 if mid < rec["l"] else 0
        if not side:
            return
        rec["done"] = True
        stop_lvl = (rec["h"] + rec["l"]) / 2
    stop_d = (mid - stop_lvl) * side
    if stop_d <= sp:
        print("  Trial %s: price already back through the range - no trade" % key)
        return
    stop_d = max(stop_d, sn.get("min_stop", 0))
    if today_pl() <= -DAILY_LOSS_LIMIT or pot() < POT_GBP / 2:
        print("  Trial %s: skipped - scalp pot's daily loss limit / safety level" % key)
        return
    print("  Trial %s: %s, stop %.1f pts, %s" % (key, "BUY" if side > 0 else "SELL", stop_d,
                                              "target %dx the risk" % tgt_r if tgt_r else "hold to the close"))
    k = name + "|trial|" + key
    enter(ig, st, name, k, epic, ("Trial: " + key, "BUY" if side > 0 else "SELL"), sn, mid, None, close_dt - loc, dry,
          stop_d=stop_d, limit_d=(tgt_r or 20) * stop_d)
    if k in st["open"]:
        st["open"][k]["close_reason"] = "%s session close" % t_close.strftime("%H:%M")


def gold_squeeze(ig, st, epic, sn, mid, dry):
    """Bollinger(20, 2) on 5-minute bars: bands the narrowest of the last 100 bars, then a close outside -> go with it.
    Stop at the middle band, target 2x the risk, out after 60 minutes."""
    k = "Gold|trial|squeeze"
    if k in st["open"]:
        return
    b = _bars.get("Gold", [])[:-1]  # finished bars
    if len(b) < 121:
        return
    c = [x["c"] for x in b]
    widths = []
    for i in range(len(c) - 101, len(c)):
        w = c[i - 19:i + 1]
        m = sum(w) / 20
        widths.append(4 * (sum((v - m) ** 2 for v in w) / 20) ** 0.5)
    w = c[-20:]
    m = sum(w) / 20
    sd = (sum((v - m) ** 2 for v in w) / 20) ** 0.5
    up, dn = m + 2 * sd, m - 2 * sd
    out = 1 if c[-1] > up else -1 if c[-1] < dn else 0
    LIVE.setdefault("Gold", {})["squeeze"] = "band width %.2f (narrowest of last 100: %.2f)" % (widths[-2], min(widths[:-1]))
    if not out or widths[-2] > min(widths[:-1]) * 1.001:
        return
    stop_d = (mid - m) * out
    if stop_d <= sn["offer"] - sn["bid"]:
        return
    if today_pl() <= -DAILY_LOSS_LIMIT or pot() < POT_GBP / 2:
        return
    print("  Trial Gold squeeze: bands at their narrowest, close %s the band - %s" % ("above" if out > 0 else "below",
                                                                                    "BUY" if out > 0 else "SELL"))
    enter(ig, st, "Gold", k, epic, (TRIAL_GOLD.replace("Trial: ", "Trial: "), "BUY" if out > 0 else "SELL"), sn, mid, None,
          dt.timedelta(minutes=60), dry, stop_d=max(stop_d, sn.get("min_stop", 0)), limit_d=2 * stop_d)
    if k in st["open"]:
        st["open"][k]["close_reason"] = "60-minute time limit"


def gold_walk(ig, st, epic, sn, mid, dry):
    """Bollinger(20, 2) on 1-minute bars: 3 closes in a row outside the same band -> go with the trend.
    Stop at the middle band, out after 12 minutes. (Test: +1.1bp, then +2.1bp a trade, ~1 a week.)"""
    k = "Gold|trial|walk"
    if k in st["open"]:
        return
    c = [x["c"] for x in _bars.get("Gold|1m", [])[:-1]]
    if len(c) < 23:
        return
    outs = []
    for j in (-3, -2, -1):
        w = c[len(c) + j - 19:len(c) + j + 1]
        m = sum(w) / 20
        sd = (sum((v - m) ** 2 for v in w) / 20) ** 0.5
        outs.append(1 if c[j] > m + 2 * sd else -1 if c[j] < m - 2 * sd else 0)
    if not outs[-1] or len(set(outs)) != 1:
        return
    side = outs[-1]
    stop_d = (mid - m) * side
    if stop_d <= sn["offer"] - sn["bid"] or today_pl() <= -DAILY_LOSS_LIMIT or pot() < POT_GBP / 2:
        return
    print("  Trial Gold walk the band: 3 closes %s the band - %s" % ("above" if side > 0 else "below", "BUY" if side > 0 else "SELL"))
    enter(ig, st, "Gold", k, epic, ("Trial: Gold walk the band", "BUY" if side > 0 else "SELL"), sn, mid, None,
          dt.timedelta(minutes=12), dry, stop_d=max(stop_d, sn.get("min_stop", 0)), limit_d=20 * stop_d)
    if k in st["open"]:
        st["open"][k]["close_reason"] = "12-minute time limit"


def gotobi_day(d):
    """A gotobi day: the 5th/10th/15th/20th/25th/30th or the month's last day, if it is a Tokyo business day."""
    if d.weekday() >= 5 or (d.month, d.day) in ((12, 31), (1, 1), (1, 2), (1, 3)) or d in _JP:
        return False
    return d.day % 5 == 0 or d.day == calendar.monthrange(d.year, d.month)[1]


def gotobi_window(name):
    if name not in GOTOBI:
        return False
    loc = dt.datetime.now(TOKYO)
    return gotobi_day(loc.date()) and T(9, 52) <= loc.time() < T(10, 20)


def gotobi_wait():
    """Seconds until the next 9:55:00 Tokyo fix if it is less than 25 s away on a gotobi day, else None.
    The watcher sleeps exactly that long, so the SELL goes in at the fix and not up to 20 s late."""
    loc = dt.datetime.now(TOKYO)
    if not gotobi_day(loc.date()):
        return None
    s = (dt.datetime.combine(loc.date(), GOTOBI_IN, TOKYO) - loc).total_seconds()
    return s if 0 < s <= 25 else None


def gotobi_step(ig, st, name, epic, sn, mid, dry):
    loc = dt.datetime.now(TOKYO)
    rec = st.setdefault("gotobi", {}).get(name)
    if not rec or rec.get("day") != loc.date().isoformat():
        rec = st["gotobi"][name] = {"day": loc.date().isoformat(), "done": False}
    if rec["done"] or not gotobi_day(loc.date()):
        return
    fix = dt.datetime.combine(loc.date(), GOTOBI_IN, TOKYO)
    if loc < fix:
        LIVE.setdefault(name, {})["gotobi"] = "waiting for the 9:55 Tokyo fix (%d s)" % (fix - loc).total_seconds()
        return
    rec["done"] = True
    late = (loc - fix).total_seconds()
    if late > GOTOBI_LATE_S:
        print("  Gotobi %s: %d s after the fix - too late, no trade today" % (name, late))
        return
    sp = sn["offer"] - sn["bid"]
    if sp > GOTOBI_MAX_SPREAD.get(name, 9e9):
        print("  Gotobi %s: spread %.1f is too wide (max %.1f) - no trade today" % (name, sp, GOTOBI_MAX_SPREAD[name]))
        return
    if today_pl() <= -DAILY_LOSS_LIMIT or pot() < POT_GBP / 2:
        print("  Gotobi %s: skipped - scalp pot's daily loss limit / safety level" % name)
        return
    stop_d = max(mid * GOTOBI_STOP_BP / 1e4, sn.get("min_stop", 0), sp * 3)
    hold = dt.datetime.combine(loc.date(), GOTOBI_OUT, TOKYO) - loc
    print("  Gotobi %s: the 9:55 Tokyo fix is done (%d s ago) - SELL, stop %.1f pts, out at 10:15 Tokyo" % (name, late, stop_d))
    enter(ig, st, name, name + "|gotobi", epic, (GOTOBI_NAME, "SELL"), sn, mid, None, hold, dry,
          stop_d=stop_d, limit_d=4 * stop_d)
    if name + "|gotobi" in st["open"]:
        st["open"][name + "|gotobi"]["close_reason"] = "10:15 Tokyo exit"


def look(name, sn, mid, lt, st, h0, h1):
    """Record what the scalp strategies see (prices, RSI, stochastic, momentum) for the dashboard."""
    b5, b1 = _bars.get(name, []), _bars.get(name + "|1m", [])
    r0, r1 = rsi([x["c"] for x in b5])
    s5 = stoch(b5)
    a = atr(b5)
    mom = None
    if len(b1) >= 22:
        usual = sum(abs(x["c"] - x["o"]) for x in b1[-22:-2]) / 20
        mom = abs(b1[-2]["c"] - b1[-2]["o"]) / usual if usual else None  # the last FINISHED minute (what the signal uses)
    in5 = in1 = in_session(name, h0, h1, lt)
    LIVE[name] = {
        "bid": sn["bid"], "offer": sn["offer"], "spread": round(sn["offer"] - sn["bid"], 2), "mid": round(mid, 2),
        "rsi": None if r1 is None else round(r1, 1), "stoch_k": None if not s5 else round(s5[2], 1),
        "stoch_d": None if not s5 else round(s5[3], 1), "atr5": None if a is None else round(a, 2),
        "mom_ratio": None if mom is None else round(mom, 2), "hours5": in5, "hours1": in1,
        "open5": name in st["open"], "open1": name + "|1m" in st["open"],
        "mins": [round(x["c"], 4) for x in b1[-30:]], "t": lt.strftime("%H:%M:%S"),
        "hours": "%s-%s" % (h0.strftime("%H:%M"), h1.strftime("%H:%M")), "skip": _skip.get(name),
        "max_spread": MAX_SPREAD.get(name),
    }


def enter(ig, st, name, key, epic, sig, sn, mid, a, hold, dry, stop_d=None, limit_d=None, size=None):
    strat, side = sig
    if name in ASIA:
        strat += " (Asia)"  # its own rows in the tracker and its own calendar
    d = round(max(a, (sn["offer"] - sn["bid"]) * 3, sn.get("min_stop", 0)), 1) if stop_d is None else round(stop_d, 1)
    tgt_d = d if limit_d is None else round(limit_d, 1)
    asia = name in ASIA
    fast = strat.startswith(FAST_PREFIX)
    size = size or stake_for(sn, asia, name)
    used = sum(p["size"] * p["entry"] * p.get("mf", 0.05) for p in st["open"].values() if not p["strategy"].startswith(FAST_PREFIX))
    if not fast and used + size * mid * sn["margin"] > pot(asia) * MARGIN_USE and name not in MARGIN_OVER_POT:
        print("  scalp: %s signal skipped - not enough free money in the scalp pot" % name)
        return
    print("%s SCALP %s %s %s £%s/pt at ~%.1f, stop %.1f pts, target %.1f pts (spread %.2f)"
          % (dt.datetime.now(LDN).strftime("%H:%M:%S"), strat, name, side, size, mid, d, tgt_d, sn["offer"] - sn["bid"]))
    if dry:
        return
    res = ig.open(bb.Order(), side, stop_d=d, limit_d=tgt_d, epic=epic, stake=size)
    if res.get("dealStatus") != "ACCEPTED":
        print("  IG rejected it: %s" % res.get("reason", res))
        return
    if not fast:
        bb.carry_commit(("asia|" if asia else "scalp|") + name, exact_stake(sn, asia), sn["min"], size)
    sp = sn["offer"] - sn["bid"]
    fast or bot.notify("%s %s (scalp: %s)" % (side, name, strat),
               bb.money_msg(size, res.get("level"), res.get("stopLevel"), size * mid * sn["margin"], size * d,
                            sp * size, pot(asia), used + size * mid * sn["margin"], "target %s" % res.get("limitLevel"))
               .replace("Balance ", "Scalp pot "), "arrow_up" if side == "BUY" else "arrow_down")
    st["open"][key] = {"hold_s": hold.total_seconds(), "strategy": strat, "dealId": res["dealId"], "dir": side, "size": size, "entry": res.get("level") or mid,
                        "stop": res.get("stopLevel"), "limit": res.get("limitLevel"), "spread": sn["offer"] - sn["bid"], "mf": sn["margin"],
                        "ts": time.time(), "time": dt.datetime.now(LDN).strftime("%H:%M")}


def manage(ig, st, key, pos, sn, mid, dry, live):
    name = key.split("|")[0]
    d = 1 if pos["dir"] == "BUY" else -1
    lvl = how = None
    if pos["dealId"] not in live:
        # IG closed it at the target or the stop: whichever is nearer the current price
        cands = [x for x in (pos.get("limit"), pos.get("stop")) if x]
        lvl = min(cands, key=lambda x: abs(x - mid)) if cands else mid
        how = "target hit" if lvl == pos.get("limit") else (("locked-profit stop hit (+£%g)" % pos["lock"]) if pos.get("lock") else "stop at entry hit" if pos.get("be") else "stop hit")
        if cands and abs(lvl - mid) > max(3 * pos.get("spread", 1), 0.25 * abs(pos["entry"] - (pos.get("stop") or pos["entry"]))):
            lvl, how = mid, "closed on IG, not by the bot (price at the time)"  # e.g. closed by hand: neither level is near
    elif time.time() - pos["ts"] > pos.get("hold_s", MAX_HOLD.total_seconds()) and not dry:
        res = ig.close(pos["dealId"], pos["dir"], pos["size"])
        if res.get("dealStatus") != "ACCEPTED":
            return
        lvl, how = res.get("level"), pos.get("close_reason") or "%d-minute time limit" % (pos.get("hold_s", 1200) // 60)
    elif not dry and sn.get("bid") and not pos.get("be"):
        if not pos.get("risk") and pos.get("stop"):
            pos["risk"] = abs(pos["entry"] - pos["stop"])  # R: set once, from the first stop
        r = pos.get("risk") or 0
        move = ((sn["bid"] if d > 0 else sn["offer"]) - pos["entry"]) * d
        if r > 0 and move >= LOCK_AT_R * r:
            stop = round(pos["entry"] + d * LOCK_KEEP_R * r, 2)
            lock = round(LOCK_KEEP_R * r * pos["size"], 2)
            try:
                res = ig.amend(pos["dealId"], stop, pos.get("limit"))
            except bot.IGError as e:
                res = {"reason": str(e)[:120]}
            if res.get("dealStatus") == "ACCEPTED":
                pos["stop"], pos["be"], pos["lock"] = stop, True, lock
                print("%s SCALP %s %s: profit reached 3x the risk (£%.2f) - stop moved to %s (locks +£%g)"
                      % (dt.datetime.now(LDN).strftime("%H:%M:%S"), name, pos["dir"], move * pos["size"], stop, lock))
                pos["strategy"].startswith(FAST_PREFIX) or bot.notify("PROFIT LOCKED %s" % name, "Profit reached 3x the risk (£%.2f): the stop is now at %s.\n"
                                                                         "This trade now ends with at least +£%g." % (move * pos["size"], stop, lock), "lock")
            else:
                pos["be_fail"] = pos.get("be_fail", 0) + 1
                if pos["be_fail"] in (1, 10):
                    print("  scalp: IG would not move the stop on %s: %s" % (name, res.get("reason", res)))
    if lvl is None:
        return
    pts = (float(lvl) - pos["entry"]) * d
    log([dt.datetime.now(LDN).strftime("%Y-%m-%d"), pos["strategy"], name, pos["dir"], pos["size"], pos["time"], pos["entry"],
         round(pos["spread"], 2), dt.datetime.now(LDN).strftime("%H:%M"), lvl, round(pts, 2), round(pts * pos["size"], 2), how])
    fast = pos["strategy"].startswith(FAST_PREFIX)
    print("%s SCALP closed %s %s: %+.1f pts = %s (%s). %s now £%.2f"
          % (dt.datetime.now(LDN).strftime("%H:%M:%S"), name, pos["dir"], pts, bot.money(pts * pos["size"]), how,
             "Fast test pot" if fast else "Scalp pot", fast_pot() if fast else pot(name in ASIA)))
    fast or bot.notify("CLOSED %s %s" % (name, bot.money(pts * pos["size"])),
               "%+.1f pts (scalp: %s, %s)\nMargin of £%.2f returned to the scalp pot.\nResult after costs: %s (spread cost was £%.2f)\nScalp pot now £%.2f"
               % (pts, pos["strategy"], how, pos["size"] * pos["entry"] * pos.get("mf", 0.05), bot.money(pts * pos["size"]), pos["spread"] * pos["size"], pot(name in ASIA)), "white_check_mark" if pts > 0 else "x")
    if not dry and pts > 0 and (how.startswith("over £") or how.startswith("closed on IG")):
        shadow_start(st, key, pos, lvl, how)
    del st["open"][key]


def summary():
    lines = ["SCALPING (separate £%d pots, bets compound from the start-of-day pot): day pot now £%.2f (bets sized from £%.2f), Asia pot £%.2f" % (POT_GBP, pot(), start_pot(), pot(True))]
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
