"""CHECK OF THE TWO WEAK SPOTS SEEN SINCE 15 DEC, on 3 years of 1-minute prices after IG's spread (no trades).
  1. ORB scalps split by BUY and SELL (Germany 40 SELL lost 5 of 5 live), on the live exit (lock £1 at £3).
  2. The overnight basket market by market (Gold lost 5 of 7 live): buy at 23:00 UK if lower than 24 hours earlier,
     sell at 14:00 UK. Also 'every night' for comparison.
TRAIN before the split, TEST after. Writes results/weak-spots.txt"""
import datetime as dt
import math
import os
from zoneinfo import ZoneInfo

import scalp_be_test as B
import scalp_long_test as L
import scalp_research as R

LDN = ZoneInfo("Europe/London")
BASKET = {"usa500idxusd": ("US 500", 2.5), "usatechidxusd": ("US Tech 100", 2.5), "ussc2000idxusd": ("Russell 2000", 4.0),
          "xauusd": ("Gold", 2.0), "eurgbp": ("EUR/GBP", 1.5), "usdcad": ("USD/CAD", 1.5), "eurjpy": ("EUR/JPY", 1.5)}
lines = []
p = lines.append


def st(xs):
    if len(xs) < 2:
        return "%4d trades" % len(xs)
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) or 1e-9
    return "%4d avg %+6.2fbp t=%+5.2f win %2d%%" % (len(xs), m, m / sd * math.sqrt(len(xs)), 100 * sum(x > 0 for x in xs) / len(xs))


def orb_sides(inst, b):
    nm, sp, tz, o, c, stake, px = B.MK[inst]
    pct = 1.0 / stake / px
    days = R.by_day_minute(b, tz)
    for lab, N, mode, tm in B.LIVE[inst]:
        res = {1: [], -1: []}
        for d, mi in days.items():
            if d.weekday() >= 5:
                continue
            i0, ic = mi.get(o), mi.get(c)
            if i0 is None or ic is None or ic - i0 < 120:
                continue
            iN = i0 + N
            if b[iN]["t"] - b[i0]["t"] != dt.timedelta(minutes=N):
                continue
            hi, lo = max(x["h"] for x in b[i0:iN]), min(x["l"] for x in b[i0:iN])
            if mode == "orb":
                oo, cc = b[i0]["o"], b[iN - 1]["c"]
                if cc == oo:
                    continue
                side, ie = (1 if cc > oo else -1), iN
                stop = lo if side > 0 else hi
            else:
                ie = None
                for i in range(iN, ic - 5):
                    side = 1 if b[i]["c"] > hi else -1 if b[i]["c"] < lo else 0
                    if side:
                        ie = i + 1
                        break
                if ie is None:
                    continue
                stop = (hi + lo) / 2
            e = b[ie]["o"]
            risk = (e - stop) * side
            if risk <= 0:
                continue
            tgt = None if tm is None else e + side * tm * risk
            steps = [(e * (1 + side * 3 * pct), e * (1 + side * 1 * pct))]
            res[side].append((b[ie]["t"], R.bp(e, B.run(b, ie, side, stop, tgt, ic, steps), side) - sp))
        for side, s in ((1, "BUY "), (-1, "SELL")):
            tr = [r for t, r in res[side] if t < R.SPLIT]
            te = [r for t, r in res[side] if t >= R.SPLIT]
            p("   %-16s %s TRAIN %s | TEST %s" % (lab, s, st(tr), st(te)))


def basket(inst, b, cost):
    by = {}
    for x in b:
        lt = x["t"].astimezone(LDN)
        by[(lt.date(), lt.hour, lt.minute)] = x["c"]
    down, every = [], []
    for x in b:
        lt = x["t"].astimezone(LDN)
        if lt.hour != 23 or lt.minute != 0 or lt.weekday() not in (6, 0, 1, 2, 3):
            continue
        before = by.get((lt.date() - dt.timedelta(days=1), 23, 0)) or by.get((lt.date() - dt.timedelta(days=1), 22, 59))
        nxt = lt.date() + dt.timedelta(days=1)
        out = by.get((nxt, 14, 0)) or by.get((nxt, 13, 59))
        if out is None:
            continue
        r = (out / x["c"] - 1) * 1e4 - cost
        every.append((x["t"], r))
        if before and x["c"] < before:
            down.append((x["t"], r))
    for lab, res in (("after a fall (live rule)", down), ("every night", every)):
        tr = [r for t, r in res if t < R.SPLIT]
        te = [r for t, r in res if t >= R.SPLIT]
        p("   %-24s TRAIN %s | TEST %s" % (lab, st(tr), st(te)))


def main():
    p("CHECK OF THE WEAK SPOTS (1-minute prices, AFTER IG's spread). Made %s UTC. TRAIN before %s, TEST after."
      % (dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"), R.SPLIT.date()))
    p("")
    p("1. ORB SCALPS, BUY AND SELL APART (live exit: at £3 profit the stop locks £1)")
    for inst in B.LIVE:
        b = L.load(inst)
        if len(b) < 5000:
            p("%s: no data" % inst)
            continue
        p(B.MK[inst][0])
        orb_sides(inst, b)
        del b
    p("")
    p("2. OVERNIGHT BASKET, MARKET BY MARKET (buy 23:00 UK, sell 14:00 UK, cost = the bot's assumed spread)")
    for inst, (nm, cost) in BASKET.items():
        b = L.load(inst)
        if len(b) < 5000:
            p("%s: no data" % nm)
            continue
        p("%s (cost %.1fbp)" % (nm, cost))
        basket(inst, b, cost)
        del b
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    open("results/weak-spots.txt", "w").write(text + "\n")


if __name__ == "__main__":
    main()
