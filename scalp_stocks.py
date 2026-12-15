"""
STOCKS IN PLAY + 5-MIN ORB - each morning pick the 5 UK and the 5 US shares that are "in play" (moving most),
then trade the 5-minute opening-range breakout on them. 3 years of 1-minute prices, after an IG-like spread.
TRAIN before the split, judged on the unseen TEST period. Places no trades. Writes results/scalp-stocks.txt

Idea from Zarattini, Barbon & Aziz (2024) "A profitable day trading strategy for the US equity market":
the 5-minute ORB works best on stocks with unusual volume in the first 5 minutes.

How "in play" is picked each day (all known by the end of the first 5-minute bar, before the trade):
  rel volume : first-5-minute volume / its average over the last 14 days (the paper's rule)
  gap        : biggest gap from yesterday's close to today's open
  ATR%       : most volatile over the last 14 days (average daily range / price)
  bar range  : biggest first 5-minute bar (range / price)
  random 5   : 5 picked at random (control: is picking better than luck?)
  all shares : every share, every day (control)
Trade: direction of the first 5-minute bar, entry at the open of minute 6.
  bar stop, hold   : stop at the other end of the first bar, else out at the close
  bar stop, 10R    : same, plus a target of 10x the risk
  ATR stop, hold   : stop 10% of the 14-day ATR away (the paper's rule), else out at the close
"""
import csv
import datetime as dt
import glob
import multiprocessing as mp
import os
import random
import statistics as stats
import sys
from zoneinfo import ZoneInfo

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
SPLIT = dt.date(2025, 7, 1)
NY, LDN = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")
MKT = {"US": (NY, 9 * 60 + 30, 16 * 60), "UK": (LDN, 8 * 60, 16 * 60 + 30)}
COSTS = (5, 10, 20)  # bp per round trip. IG share spread bets: roughly 0.1% (10bp) on big UK and US shares
TOP = 5
CHEAP = {"UK": 275.0, "US": 11.5}  # pence / dollars. IG spreads on these were 25-110bp on 15 Dec 2026
VARIANTS = ("bar stop, hold", "bar stop, 10R", "ATR stop, hold")


def bp(a, b, side):
    return (b - a) * side / a * 1e4


def run_path(bars, i, side, stop, target):
    e = bars[i][0]
    for o, h, l, c, v in bars[i:]:
        if (l <= stop) if side > 0 else (h >= stop):
            return bp(e, stop, side)
        if target is not None and ((h >= target) if side > 0 else (l <= target)):
            return bp(e, target, side)
    return bp(e, bars[-1][3], side)


def stock_days(days):
    """days: sorted list of (date, bars) with bars = session 1-minute (o,h,l,c,v). -> per-day records."""
    out = []
    v5hist, rng = [], []
    prev_close = None
    for d, bars in days:
        if len(bars) < 60:
            prev_close = bars[-1][3] if bars else prev_close
            continue
        f = bars[:5]
        o, c = f[0][0], f[-1][3]
        h, l = max(x[1] for x in f), min(x[2] for x in f)
        v5 = sum(x[4] for x in f)
        atr = stats.mean(rng[-14:]) if len(rng) >= 14 else None
        avgv5 = stats.mean(v5hist[-14:]) if len(v5hist) >= 14 else None
        rec = None
        if atr and avgv5 and avgv5 > 0 and prev_close and c != o and o > 0:
            side = 1 if c > o else -1
            e = bars[5][0]
            stop_bar = l if side > 0 else h
            res = {}
            risk = (e - stop_bar) * side
            if risk > 0:
                res["bar stop, hold"] = run_path(bars, 5, side, stop_bar, None)
                res["bar stop, 10R"] = run_path(bars, 5, side, stop_bar, e + side * 10 * risk)
            res["ATR stop, hold"] = run_path(bars, 5, side, e - side * 0.1 * atr, None)
            rec = {"d": d, "px": o, "side": side, "rvol": v5 / avgv5, "gap": abs(o / prev_close - 1), "atrp": atr / o, "barp": (h - l) / o,
                   "res": res}
        out.append(rec) if rec else None
        v5hist.append(v5)
        rng.append(max(x[1] for x in bars) - min(x[2] for x in bars))
        prev_close = bars[-1][3]
    return out


def load_stock(args):
    path, mkt = args
    tz, a, z = MKT[mkt]
    days, cur, curd = [], None, None
    try:
        with open(path) as fh:
            head = fh.readline().strip().split(",")
            if not all(k in head for k in ("timestamp", "open", "high", "low", "close")):
                return os.path.basename(path).split(".")[0], []  # empty or failed download
            ix = [head.index(k) for k in ("timestamp", "open", "high", "low", "close")]
            iv = head.index("volume") if "volume" in head else None
            for line in fh:
                p = line.rstrip().split(",")
                try:
                    t = dt.datetime.fromtimestamp(int(float(p[ix[0]])) / 1000, tz)
                    row = (float(p[ix[1]]), float(p[ix[2]]), float(p[ix[3]]), float(p[ix[4]]),
                           float(p[iv]) if iv is not None else 0.0)
                except (ValueError, IndexError):
                    continue
                m = t.hour * 60 + t.minute
                if not (a <= m < z) or t.weekday() >= 5 or row[1] <= 0:
                    continue
                if t.date() != curd:
                    if cur:
                        days.append((curd, cur))
                    cur, curd = [], t.date()
                cur.append(row)
        if cur:
            days.append((curd, cur))
    except OSError:
        return os.path.basename(path), []
    return os.path.basename(path).split(".")[0], stock_days(days)


def pick(recs_by_day, rule, rnd):
    """{date: [rec...]} -> list of (date, [results of the chosen shares])."""
    out = []
    for d in sorted(recs_by_day):
        rs = recs_by_day[d]
        if rule == "all shares":
            ch = rs
        elif rule == "random 5":
            ch = rnd.sample(rs, min(TOP, len(rs)))
        else:
            key = {"rel volume": "rvol", "gap": "gap", "ATR%": "atrp", "bar range": "barp"}[rule]
            pool = [r for r in rs if r["rvol"] >= 1] if rule == "rel volume" else rs
            ch = sorted(pool, key=lambda r: -r[key])[:TOP]
        if ch:
            out.append((d, ch))
    return out


def tstat(v):
    if len(v) < 3:
        return 0.0
    s = stats.stdev(v)
    return stats.mean(v) / (s / len(v) ** 0.5) if s else 0.0


def fmt(days_pl, n):
    if len(days_pl) < 3:
        return "%5d trades" % n
    return "%5d trades avg %+6.1fbp t=%+5.2f" % (n, stats.mean(days_pl), tstat(days_pl))


def report(name, recs, p, picks, cost_list=COSTS):
    by = {}
    for r in recs:
        by.setdefault(r["d"], []).append(r)
    p("%s  (%d shares with data, %d days)" % (name, len(set(r.get("sym") for r in recs)), len(by)))
    rnd = random.Random(1)
    for rule in ("rel volume", "gap", "ATR%", "bar range", "random 5", "all shares"):
        chosen = pick(by, rule, rnd)
        for var in VARIANTS:
            for cost in cost_list:
                tr, te, ntr, nte = [], [], 0, 0
                for d, ch in chosen:
                    v = [r["res"][var] - cost for r in ch if var in r["res"]]
                    if not v:
                        continue
                    (tr if d < SPLIT else te).append(stats.mean(v))  # one number a day: the day's average trade
                    if d < SPLIT:
                        ntr += len(v)
                    else:
                        nte += len(v)
                ok = (len(tr) > 30 and len(te) > 30 and stats.mean(tr) > 0 and stats.mean(te) > 0 and tstat(te) >= 2
                      and rule not in ("random 5", "all shares"))
                p("   %-11s %-15s cost %2dbp  TRAIN %s | TEST %s%s"
                  % (rule, var, cost, fmt(tr, ntr), fmt(te, nte), "  <- HELD UP" if ok else ""))
                if ok:
                    picks.append("%s: pick by %s, %s, cost %dbp  TEST %s" % (name, rule, var, cost, fmt(te, nte)))
        p("")


def fake(n_stocks=20, n_days=520, seed=4):
    """Random-walk shares (no pattern) in the same shape as real data."""
    rnd = random.Random(seed)
    recs = []
    start = dt.date(2024, 1, 1)
    for s in range(n_stocks):
        px, days = 50.0 + s, []
        d = start
        for _ in range(n_days):
            while d.weekday() >= 5:
                d += dt.timedelta(days=1)
            bars = []
            px *= 1 + rnd.gauss(0, 0.01)
            for _ in range(390):
                o = px
                px *= 1 + rnd.gauss(0, 0.0008)
                bars.append((o, max(o, px) * (1 + abs(rnd.gauss(0, 0.0002))), min(o, px) * (1 - abs(rnd.gauss(0, 0.0002))), px,
                             rnd.uniform(500, 1500)))
            days.append((d, bars))
            d += dt.timedelta(days=1)
        for r in stock_days(days):
            r["sym"] = s
            recs.append(r)
    return recs


def main():
    lines, picks = [], []
    p = lines.append
    p("STOCKS IN PLAY + 5-MIN ORB - top %d UK and top %d US shares each morning. Made %s UTC"
      % (TOP, TOP, dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")))
    p("t-stats use one number a day (the day's average trade). TRAIN before %s, TEST after (unseen).\n" % SPLIT)
    report("FAKE RANDOM SHARES (no pattern: must show about -cost)", fake(), p, [], (10,))
    jobs = [(f, "US") for f in sorted(glob.glob(os.path.join(DATA, "*ususd.csv")))]
    jobs += [(f, "UK") for f in sorted(glob.glob(os.path.join(DATA, "*gbgbx.csv")))]
    with mp.Pool(max(1, (os.cpu_count() or 2))) as pool:
        got = pool.map(load_stock, jobs, chunksize=1)
    for mkt, tag in (("US", "ususd"), ("UK", "gbgbx")):
        recs = []
        for sym, rs in got:
            if sym.endswith(tag):
                for r in rs:
                    r["sym"] = sym
                recs.extend(rs)
        p("%s shares with usable data: %d" % (mkt, len({r["sym"] for r in recs})))
        if recs:
            report(mkt + " SHARES", recs, p, picks)
            # CHEAP shares only: IG's smallest bet (UK £1/pt, US £0.24/pt per cent) at 20% margin fits under £55
            cap = CHEAP[mkt]
            cheap = [r for r in recs if r["px"] <= cap]
            p("%s CHEAP shares (price up to %s): %d shares" % (mkt, cap, len({r["sym"] for r in cheap})))
            if cheap:
                report(mkt + " CHEAP SHARES (smallest IG bet fits the £100 pot)", cheap, p, picks, (20, 30, 50))
    p("VERDICT - won on TRAIN and again on the unseen TEST period (t over 2), after the spread:")
    for w in picks:
        p("   " + w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-stocks.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
