"""
MORE SCALPS AT THE US OPEN - several opening-range breakouts per day on the US indices. 3 years of 1-minute
prices, after IG's spread. TRAIN before the split, judged on the unseen TEST period. Places no trades.
Writes results/scalp-us-open.txt

  N-min ORB      : first N minutes (N = 1, 3, 5, 15, 30) set the direction; stop at the other end of that range;
                   target 2R / 5R or hold to 16:00 New York
  breakout entry : wait for price to break out of the first N-minute range (high or low), then go that way;
                   stop at the range middle; target 2R or hold to the close
  stop & reverse : 5-min ORB; if the stop is hit, go the other way with a stop at the new range end; up to 3 flips
"""
import datetime as dt
import os
from zoneinfo import ZoneInfo

import scalp_long_test as L
import scalp_research as R

NY = ZoneInfo("America/New_York")
MK = {"usatechidxusd": ("US Tech 100", 0.46), "usa500idxusd": ("US 500", 0.71), "usa30idxusd": ("Wall Street", 0.55),
      "ussc2000idxusd": ("Russell 2000", 1.3)}


def sessions(b):
    days = R.by_day_minute(b, NY)
    for d, mi in days.items():
        if d.weekday() >= 5:
            continue
        i0, ic = mi.get((9, 30)), mi.get((15, 59))
        if i0 is None or ic is None or ic - i0 < 380:
            continue
        yield d, i0, ic


def orb_n(b, cost):
    res = {}
    for N in (1, 3, 5, 15, 30):
        for tm in (None, 2, 5):
            xs = []
            for d, i0, ic in sessions(b):
                iN = i0 + N
                o, c = b[i0]["o"], b[iN - 1]["c"]
                if c == o:
                    continue
                hi, lo = max(x["h"] for x in b[i0:iN]), min(x["l"] for x in b[i0:iN])
                side = 1 if c > o else -1
                e = b[iN]["o"]
                stop = lo if side > 0 else hi
                risk = (e - stop) * side
                if risk <= 0:
                    continue
                xs.append((b[iN]["t"], R.exit_path(b, iN, side, stop, None if tm is None else e + side * tm * risk, ic) - cost))
            res["%2d-min ORB, %s" % (N, "hold" if tm is None else "target %dR" % tm)] = xs
    return res


def breakout(b, cost):
    res = {}
    for N in (5, 15, 30):
        for tm in (None, 2):
            xs = []
            for d, i0, ic in sessions(b):
                iN = i0 + N
                hi, lo = max(x["h"] for x in b[i0:iN]), min(x["l"] for x in b[i0:iN])
                mid = (hi + lo) / 2
                for i in range(iN, ic - 5):
                    side = 1 if b[i]["c"] > hi else -1 if b[i]["c"] < lo else 0
                    if side:
                        e = b[i + 1]["o"]
                        risk = (e - mid) * side
                        if risk > 0:
                            xs.append((b[i]["t"], R.exit_path(b, i + 1, side, mid, None if tm is None else e + side * tm * risk, ic) - cost))
                        break
            res["%2d-min range breakout, stop mid, %s" % (N, "hold" if tm is None else "target 2R")] = xs
    return res


def stop_reverse(b, cost):
    xs, per_trade = [], []
    for d, i0, ic in sessions(b):
        i5 = i0 + 5
        o, c = b[i0]["o"], b[i5 - 1]["c"]
        if c == o:
            continue
        hi, lo = max(x["h"] for x in b[i0:i5]), min(x["l"] for x in b[i0:i5])
        side = 1 if c > o else -1
        i, flips, day = i5, 0, 0.0
        while i < ic and flips <= 3:
            e = b[i]["o"]
            stop = lo if side > 0 else hi
            if (e - stop) * side <= 0:
                break
            hit = None
            for j in range(i, ic + 1):
                if (b[j]["l"] <= stop) if side > 0 else (b[j]["h"] >= stop):
                    hit = j
                    break
            if hit is None:
                r = R.bp(e, b[ic]["c"], side) - cost
                per_trade.append((b[i]["t"], r))
                day += r
                break
            r = R.bp(e, stop, side) - cost
            per_trade.append((b[i]["t"], r))
            day += r
            # flip: new range = from the open to now
            hi, lo = max(x["h"] for x in b[i0:hit + 1]), min(x["l"] for x in b[i0:hit + 1])
            side, i, flips = -side, hit + 1, flips + 1
        xs.append((b[i5]["t"], day))
    return {"stop & reverse (per day, up to 4 trades)": xs, "stop & reverse (per trade)": per_trade}


def main():
    lines, picks = [], []
    p = lines.append
    p("MORE SCALPS AT THE US OPEN - 3 years of 1-minute prices, AFTER IG's spread. Made %s UTC"
      % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("TRAIN before %s, TEST after (unseen). Held up = positive on TRAIN (t 1.5+) and positive with t 2+ on TEST.\n" % R.SPLIT.date())
    for k, (nm, sp) in MK.items():
        b = L.load(k)
        if len(b) < 5000:
            p("%s: no data\n" % nm)
            continue
        res = {}
        res.update(orb_n(b, sp))
        res.update(breakout(b, sp))
        res.update(stop_reverse(b, sp))
        R.judge("%s (spread %.2fbp) - top 6 of %d" % (nm, sp, len(res)), res, p, picks)
        # also the full list for the ORB lengths, so nothing is hidden
        for key in sorted(res):
            tr = [r for t, r in res[key] if t < R.SPLIT]
            te = [r for t, r in res[key] if t >= R.SPLIT]
            p("      %-46s TRAIN %s | TEST %s" % (key, R.fmt(tr), R.fmt(te)))
        p("")
        del b
    p("VERDICT - held up (after IG's spread):")
    for w in picks:
        p("   %-36s %-46s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-us-open.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
