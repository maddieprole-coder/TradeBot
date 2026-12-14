"""
PRETEND SCALPER - lots of action, no orders, no risk.
Looser rules on more markets, using IG's real live prices (it buys at the offer and sells at the bid, so it pays the
real spread). It NEVER sends anything to IG: every trade is imaginary and logged in pretend_trades.csv.
Its own pretend £100 pot. Shown on the dashboard's Pretend tab next to the real scalper so the two can be compared.

  Fast momentum   : a finished 1-minute bar moved more than its usual size -> go with it.
                    Target = stop = max(1.5 x avg 1-min range, 2 spreads); out after 2 minutes.
  Quick RSI 40/60 : 5-minute RSI crosses up through 40 -> BUY, down through 60 -> SELL.
                    Target = stop = max(0.7 x ATR, 2 spreads); out after 15 minutes.
  Fade the spike  : a finished 1-minute bar moved more than 2.5x usual -> bet it snaps back.
                    Target = stop = max(1 x avg 1-min range, 2 spreads); out after 3 minutes.
Runs inside the scalper's 20-second loop (scalp.tick) and costs no extra IG requests.
"""
import csv
import datetime as dt
import json
import os
import time

import bot
import scalp

LOG = os.path.join(bot.HERE, "pretend_trades.csv")
STATE = os.path.join(bot.HERE, "pretend_state.json")
POT_GBP = 100
T = dt.time
# extra markets only the pretend scalper watches: name, IG epic, search term, Yahoo, hours (UK)
EXTRA = [("Gold", "MT.D.GC.Month1.IP", "Gold", "GC=F", T(13, 30), T(21, 55)),
         ("EU Stocks 50", "IX.D.STXE.CASH.IP", "EU Stocks 50", "^STOXX50E", T(8, 10), T(16, 15)),
         ("Oil - US Crude", "EN.D.CL.Month2.IP", "Oil - US Crude", "CL=F", T(13, 30), T(19, 30)),
         ("Japan 225", "IX.D.NIKKEI.DAILY.IP", "Japan 225", "^N225", T(0, 0), T(5, 30))]
FEED = []          # recent pretend events for the dashboard
_seen = {}         # bar key -> start time of the last finished bar already looked at


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"open": {}}


def save(st):
    with open(STATE, "w") as f:
        json.dump(st, f, indent=1, sort_keys=True)


def pot():
    total = POT_GBP
    if os.path.exists(LOG):
        with open(LOG) as f:
            total += sum(float(r["profit_gbp"]) for r in csv.DictReader(f) if r["profit_gbp"])
    return total


def note(msg):
    FEED.append(dt.datetime.now(scalp.LDN).strftime("%H:%M:%S ") + msg)
    del FEED[:-40]


def _finished(key):
    """The bar that has just finished for this key, once (None if nothing new)."""
    b = scalp._bars.get(key, [])
    if len(b) < 3:
        return None
    if _seen.get(key) == b[-2]["t"]:
        return None
    first = key not in _seen
    _seen[key] = b[-2]["t"]
    return None if first else b[:-1]


def _open(st, name, strat, side, sn, d, hold_s):
    key = name + "|" + strat
    if key in st["open"]:
        return
    px = sn["offer"] if side == "BUY" else sn["bid"]
    d = max(d, 2 * (sn["offer"] - sn["bid"]))
    tgt, stp = (px + d, px - d) if side == "BUY" else (px - d, px + d)
    st["open"][key] = {"market": name, "strategy": strat, "dir": side, "size": sn["min"], "entry": px, "target": round(tgt, 2),
                       "stop": round(stp, 2), "spread": sn["offer"] - sn["bid"], "ts": time.time(), "hold_s": hold_s,
                       "time": dt.datetime.now(scalp.LDN).strftime("%H:%M:%S")}
    note("%s %s %s at %.2f (target %.2f, stop %.2f)" % (strat, name, side, px, tgt, stp))


def _manage(st, key, p, sn):
    exit_px = sn["bid"] if p["dir"] == "BUY" else sn["offer"]
    up = p["dir"] == "BUY"
    how = None
    if (exit_px >= p["target"]) if up else (exit_px <= p["target"]):
        how = "target hit"
    elif (exit_px <= p["stop"]) if up else (exit_px >= p["stop"]):
        how = "stop hit"
    elif time.time() - p["ts"] > p["hold_s"]:
        how = "%d-min time limit" % (p["hold_s"] // 60)
    if not how:
        return
    pts = (exit_px - p["entry"]) * (1 if up else -1)
    gbp = round(pts * p["size"], 2)
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date_uk", "strategy", "market", "direction", "stake", "entry_time", "entry", "spread", "exit_time",
                        "exit", "points", "profit_gbp", "how_closed"])
        now = dt.datetime.now(scalp.LDN)
        w.writerow([now.strftime("%Y-%m-%d"), p["strategy"], p["market"], p["dir"], p["size"], p["time"], p["entry"],
                    round(p["spread"], 2), now.strftime("%H:%M:%S"), exit_px, round(pts, 2), gbp, how])
    note("%s %s closed %+.2f pts = %s£%.2f (%s)" % (p["strategy"], p["market"], pts, "+" if gbp >= 0 else "-", abs(gbp), how))
    del st["open"][key]


def step(prices, lt):
    """prices: market name -> IG snapshot (bid/offer/min). Called every 20 seconds by scalp.tick."""
    st = load()
    for key, p in list(st["open"].items()):
        sn = prices.get(p["market"])
        if sn and sn.get("bid"):
            _manage(st, key, p, sn)
    for name, sn in prices.items():
        if not sn.get("bid") or not sn.get("offer"):
            continue
        b1 = _finished(name + "|1m")
        if b1 and len(b1) >= 22:
            last = b1[-1]
            usual = sum(abs(x["c"] - x["o"]) for x in b1[-21:-1]) / 20
            rng = sum(x["h"] - x["l"] for x in b1[-21:-1]) / 20
            move = last["c"] - last["o"]
            if usual > 0 and abs(move) > 2.5 * usual:
                _open(st, name, "Fade the spike", "SELL" if move > 0 else "BUY", sn, rng, 180)
            elif usual > 0 and abs(move) > usual:
                _open(st, name, "Fast momentum", "BUY" if move > 0 else "SELL", sn, 1.5 * rng, 120)
        b5 = _finished(name)
        if b5 and len(b5) >= 20:
            r0, r1 = scalp.rsi([x["c"] for x in b5])
            a = scalp.atr(b5)
            if r0 is not None and a:
                if r0 < 40 <= r1:
                    _open(st, name, "Quick RSI 40/60", "BUY", sn, 0.7 * a, 900)
                elif r0 > 60 >= r1:
                    _open(st, name, "Quick RSI 40/60", "SELL", sn, 0.7 * a, 900)
    save(st)


def summary():
    rows = []
    if os.path.exists(LOG):
        with open(LOG) as f:
            rows = list(csv.DictReader(f))
    by = {}
    for r in rows:
        by.setdefault(r["strategy"], []).append(float(r["profit_gbp"]))
    out = ["PRETEND SCALPER (no real orders): pot £%.2f" % pot()]
    for k, v in sorted(by.items()):
        out.append("  %-17s %4d trades, %3.0f%% wins, total %s" % (k, len(v), 100 * sum(x > 0 for x in v) / len(v), bot.money(sum(v))))
    return "\n".join(out)


def promotion(min_trades=300, min_weeks=4):
    """Each pretend strategy against the 5 promotion tests (decided before seeing results)."""
    import math
    import statistics as stats
    rows = []
    if os.path.exists(LOG):
        with open(LOG) as f:
            rows = [r for r in csv.DictReader(f) if r["profit_gbp"]]
    real = []
    if os.path.exists(scalp.LOG):
        with open(scalp.LOG) as f:
            real = [r for r in csv.DictReader(f) if r["profit_gbp"]]
    out = []
    for strat in sorted({r["strategy"] for r in rows}):
        xs = [r for r in rows if r["strategy"] == strat]
        v = [float(r["profit_gbp"]) for r in xs]
        n, tot = len(v), sum(v)
        days = sorted({r["date_uk"] for r in xs})
        span = (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days + 1
        sd = stats.pstdev(v) if n > 1 else 0
        t = stats.mean(v) / (sd / math.sqrt(n)) if sd else 0.0
        h = n // 2
        h1, h2 = (sum(v[:h]), sum(v[h:])) if n >= 2 else (0.0, 0.0)
        weeks = {}
        for r in xs:
            wk = dt.date.fromisoformat(r["date_uk"]).isocalendar()[:2]
            weeks[wk] = weeks.get(wk, 0) + float(r["profit_gbp"])
        wk_pos = sum(x > 0 for x in weeks.values())
        by_m, by_d = {}, {}
        for r in xs:
            by_m[r["market"]] = by_m.get(r["market"], 0) + float(r["profit_gbp"])
            by_d[r["date_uk"]] = by_d.get(r["date_uk"], 0) + float(r["profit_gbp"])
        top_m = max(by_m.values()) / tot if tot > 0 else None
        top_d = max(by_d.values()) / tot if tot > 0 else None
        real_tot = sum(float(r["profit_gbp"]) for r in real if days[0] <= r["date_uk"] <= days[-1])
        tests = [
            ("Enough trades", n >= min_trades and span >= 7 * min_weeks, "%d of %d trades, %d of %d days" % (n, min_trades, span, 7 * min_weeks)),
            ("Profit, not luck", tot > 0 and t >= 2, "%s, t=%+.2f (needs 2)" % (bot.money(tot), t)),
            ("Steady", h1 > 0 and h2 > 0 and wk_pos * 2 > len(weeks), "halves %s / %s, %d of %d weeks up" % (bot.money(h1), bot.money(h2), wk_pos, len(weeks))),
            ("Not one market or day", top_m is not None and top_m <= 0.6 and top_d <= 0.4,
             "best market %s, best day %s of the profit" % ("-" if top_m is None else "%.0f%%" % (100 * top_m), "-" if top_d is None else "%.0f%%" % (100 * top_d))),
            ("Beats the real scalper", tot > real_tot, "%s vs real %s over the same days" % (bot.money(tot), bot.money(real_tot))),
        ]
        out.append({"strategy": strat, "trades": n, "total": round(tot, 2), "t": round(t, 2),
                    "tests": [{"name": a, "ok": bool(b), "detail": c} for a, b, c in tests],
                    "passed": sum(1 for _, b, _ in tests if b)})
    return out
