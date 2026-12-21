"""3-YEAR TEST OF THE EXIT RULES on the live scalps (no trades). For every scalp the bot runs now, on 3 years of
1-minute prices after IG's spread, three exits:
  none      : the scalp's own stop / target / close only
  BE at £3  : at £3 open profit, stop to the entry price
  £3 lock £1: at £3, stop to +£1
  steps     : at £3 lock £1, at £6 lock £3, at £10 lock £6
£ levels are turned into a % move with today's bet size and price for each market. TRAIN before the split,
TEST after. Writes results/scalp-be-test.txt"""
import datetime as dt
import math
import os
from zoneinfo import ZoneInfo

import scalp_long_test as L
import scalp_research as R

NY, LDN = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")
# inst: (name, spread bp, tz, open, close, £/pt now, price now)
MK = {"usatechidxusd": ("US Tech 100", 0.46, NY, (9, 30), (15, 59), 0.01, 27000),
      "usa500idxusd": ("US 500", 0.71, NY, (9, 30), (15, 59), 0.04, 7100),
      "ussc2000idxusd": ("Russell 2000", 1.3, NY, (9, 30), (15, 59), 0.04, 2640),
      "deuidxeur": ("Germany 40", 0.59, LDN, (8, 0), (16, 25), 0.05, 25600),
      "eusidxeur": ("EU Stocks 50", 2.0, LDN, (8, 0), (16, 25), 0.04, 6150)}
# market: [(label, N minutes, mode, target R or None)]
LIVE = {"usatechidxusd": [("1-min ORB", 1, "orb", None), ("3-min ORB", 3, "orb", None), ("5-min ORB", 5, "orb", 10),
                          ("5-min breakout", 5, "break", 2)],
        "usa500idxusd": [("15-min breakout", 15, "break", 2)],
        "ussc2000idxusd": [("15-min breakout", 15, "break", None), ("30-min ORB", 30, "orb", None)],
        "deuidxeur": [("5-min ORB", 5, "orb", 10), ("30-min ORB", 30, "orb", None)],
        "eusidxeur": [("5-min ORB", 5, "orb", 5), ("30-min ORB", 30, "orb", None)]}
EXITS = ("none", "BE at £3", "£3 lock £1", "steps") + tuple("%gR lock %gR" % (a, z) for a in (1, 1.5, 2, 3) for z in (0, 0.25, 0.5))
# steps in £: (profit reached, profit locked)
STEPS = {"none": [], "BE at £3": [(3, 0)], "£3 lock £1": [(3, 1)], "steps": [(3, 1), (6, 3), (10, 6)]}


def run(b, i, side, stop, tgt, last, steps):
    """Returns the exit price. steps: [(price reached, new stop)], in order. A new stop applies from the next bar."""
    k = 0
    for j in range(i, last + 1):
        x = b[j]
        if (x["l"] <= stop) if side > 0 else (x["h"] >= stop):
            return stop
        if tgt is not None and ((x["h"] >= tgt) if side > 0 else (x["l"] <= tgt)):
            return tgt
        while k < len(steps) and ((x["h"] >= steps[k][0]) if side > 0 else (x["l"] <= steps[k][0])):
            stop = steps[k][1]
            k += 1
    return b[last]["c"]


def trades(b, tz, o_hm, c_hm, N, mode, tm, sp, pct):
    days = R.by_day_minute(b, tz)
    out = {k: [] for k in EXITS}
    for d, mi in days.items():
        if d.weekday() >= 5:
            continue
        i0, ic = mi.get(o_hm), mi.get(c_hm)
        if i0 is None or ic is None or ic - i0 < 120:
            continue
        iN = i0 + N
        if b[iN]["t"] - b[i0]["t"] != dt.timedelta(minutes=N):
            continue
        hi, lo = max(x["h"] for x in b[i0:iN]), min(x["l"] for x in b[i0:iN])
        if mode == "orb":
            o, c = b[i0]["o"], b[iN - 1]["c"]
            if c == o:
                continue
            side, ie = (1 if c > o else -1), iN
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
        for k in EXITS:
            if k.endswith("R"):  # R = the trade's own risk (entry to first stop)
                a, z = (float(v) for v in k.replace("R", "").split(" lock "))
                st = [(e + side * a * risk, e + side * z * risk)]
            else:
                st = [(e * (1 + side * a * pct), e * (1 + side * z * pct)) for a, z in STEPS[k]]
            out[k].append((b[ie]["t"], R.bp(e, run(b, ie, side, stop, tgt, ic, st), side) - sp))
    return out


def stats(xs):
    if len(xs) < 2:
        return 0.0, 0.0, len(xs)
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) or 1e-9
    return m, m / sd * math.sqrt(len(xs)), len(xs)


def main():
    lines = ["3-YEAR TEST OF THE EXIT RULES on the live scalps (1-minute prices, AFTER IG's spread). Made %s UTC"
             % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
             "bp = 0.01%% of the price per trade. TRAIN before %s, TEST after. £ levels use today's bet size and price." % R.SPLIT.date(), ""]
    p = lines.append
    tot = {k: {"TRAIN": [], "TEST": []} for k in EXITS}
    gbp = {k: 0.0 for k in EXITS}
    for inst, strats in LIVE.items():
        nm, sp, tz, o, c, stake, px = MK[inst]
        b = L.load(inst)
        if len(b) < 5000:
            p("%s: no data" % nm)
            continue
        pct = 1.0 / stake / px  # a £1 move as a fraction of the price
        p("%s (spread %.2fbp; £3 = %.2f%% move)" % (nm, sp, 3 * pct * 100))
        for lab, N, mode, tm in strats:
            res = trades(b, tz, o, c, N, mode, tm, sp, pct)
            for k in EXITS:
                tr = [r for t, r in res[k] if t < R.SPLIT]
                te = [r for t, r in res[k] if t >= R.SPLIT]
                tot[k]["TRAIN"] += tr
                tot[k]["TEST"] += te
                gbp[k] += sum(res[k][i][1] / 1e4 * px * stake for i in range(len(res[k])))
                m1, t1, n1 = stats(tr)
                m2, t2, n2 = stats(te)
                p("   %-16s %-11s TRAIN %4d avg %+6.2fbp t=%+5.2f | TEST %4d avg %+6.2fbp t=%+5.2f"
                  % (lab, k, n1, m1, t1, n2, m2, t2))
        p("")
        del b
    p("ALL LIVE SCALPS TOGETHER")
    for k in EXITS:
        m1, t1, n1 = stats(tot[k]["TRAIN"])
        m2, t2, n2 = stats(tot[k]["TEST"])
        p("   %-11s TRAIN %5d avg %+6.2fbp t=%+5.2f | TEST %5d avg %+6.2fbp t=%+5.2f | about £%+.0f over 3 years at today's bets"
          % (k, n1, m1, t1, n2, m2, t2, gbp[k]))
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    open("results/scalp-be-test.txt", "w").write(text + "\n")


if __name__ == "__main__":
    main()
