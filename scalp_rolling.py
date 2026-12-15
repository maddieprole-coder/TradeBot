"""
ROLLING OPENING-RANGE TEST - the 5-minute opening-range breakout, repeated through the day so the scalper trades
about 3 times an hour. Each W-minute window (20 = 3 an hour) starts a new "open": the first k minutes set the
direction, the stop goes at the other end of that bar, the target is R x the risk, and anything open is closed
at the end of the window. 3 years of 1-minute prices, after IG's spread. TRAIN before the split, TEST after.
Places no trades. Writes results/scalp-rolling.txt
"""
import datetime as dt
import os
import statistics as stats
import sys

import scalp_long_test as L
import scalp_research as R

SPLIT = dt.datetime(2025, 7, 1, tzinfo=dt.timezone.utc)


def rolling(b, cost, h0, h1, W, k, Rm):
    """Returns [(time, bp after cost)]. Windows start on the UK clock at multiples of W minutes."""
    out = []
    n = len(b)
    i = 0
    while i < n - W:
        x = b[i]
        u = x["uk"]
        mins = u.hour * 60 + u.minute
        if mins % W or not L.in_hours(u, h0, h1):
            i += 1
            continue
        end = i + W - 1
        if end >= n or (b[end]["t"] - x["t"]).total_seconds() != (W - 1) * 60 or not L.in_hours(b[end]["uk"], h0, h1):
            i += 1
            continue
        first = b[i:i + k]
        o, c = first[0]["o"], first[-1]["c"]
        if c != o:
            side = 1 if c > o else -1
            stop = min(y["l"] for y in first) if side > 0 else max(y["h"] for y in first)
            e = b[i + k]["o"]
            risk = (e - stop) * side
            if risk > e * cost / 1e4:  # skip if the price is already back at the stop
                r = R.exit_path(b, i + k, side, stop, e + side * Rm * risk, end)
                out.append((x["t"], r - cost))
        i += W
    return out


def day_bias(b, cost, inst, W, Rm, need_side):
    """Opening-bar direction = the bias for the WHOLE session. Every W minutes after the first bar, take a trade that
    way: stop at the last 5 minutes' low (high), target R x the risk, out at the end of the block.
    need_side: only when price is still beyond the opening bar's high (low) - the day is still going our way."""
    import scalp_articles as A
    out = []
    for s in A.sessions(b, inst):
        if len(s) < W + 10:
            continue
        o, c = s[0]["o"], s[4]["c"]
        if c == o:
            continue
        side = 1 if c > o else -1
        hi, lo = max(x["h"] for x in s[:5]), min(x["l"] for x in s[:5])
        for st in range(5, len(s) - W, W):
            e = s[st]["o"]
            if need_side and not ((e > hi) if side > 0 else (e < lo)):
                continue
            w = s[st - 5:st]
            stop = min(x["l"] for x in w) if side > 0 else max(x["h"] for x in w)
            risk = (e - stop) * side
            if risk <= e * cost / 1e4:
                continue
            r = R.exit_path(s, st, side, stop, e + side * Rm * risk, st + W - 1)
            out.append((s[st]["t"], r - cost))
    return out


def main():
    lines, picks = [], []
    p = lines.append
    p("ROLLING OPENING-RANGE TEST - the 5-min ORB repeated every W minutes (20 = 3 trades an hour), after IG's spread.")
    p("Made %s UTC. TRAIN before %s, TEST after (unseen). t over 2 = probably real.\n" % (dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"), SPLIT.date()))
    settings = [(W, k, Rm) for W in (20, 30, 60) for k in (3, 5) for Rm in (2, 5, 10)]
    todo = [("FAKE RANDOM PRICES (no pattern; cost 1bp)", None, 1.0, L.T(8, 0), L.T(16, 30))]
    only = sys.argv[1:]
    todo += [m for m in L.MARKETS if not only or m[1] in only]
    for name, inst, sp, h0, h1 in todo:
        b = R.fake(900) if inst is None else L.load(inst)
        if len(b) < 5000:
            p("%s: no data\n" % name)
            continue
        rows = []
        if inst in ("usa500idxusd", "usatechidxusd", "deuidxeur", "fraidxeur", "gbridxgbp", "eurusd", "gbpusd", "ausidxaud", None):
            for W in (20, 30):
                for Rm in (2, 5):
                    for need in (False, True):
                        res = day_bias(b, sp, inst, W, Rm, need)
                        tr = [r for t, r in res if t < SPLIT]
                        te = [r for t, r in res if t >= SPLIT]
                        if len(tr) > 30 and len(te) > 30:
                            rows.append(("DAY BIAS every %dm, target %dR%s" % (W, Rm, ", still beyond bar" if need else ""), tr, te))
        for W, k, Rm in settings:
            res = rolling(b, sp, h0, h1, W, k, Rm)
            tr = [r for t, r in res if t < SPLIT]
            te = [r for t, r in res if t >= SPLIT]
            if len(tr) > 30 and len(te) > 30:
                rows.append(("every %dm, first %dm bar, target %dR" % (W, k, Rm), tr, te))
        del b
        rows.sort(key=lambda r: -L.tstat(r[1]))
        p(name)
        for k_, tr, te in rows[:8]:
            ok = stats.mean(tr) > 0 and stats.mean(te) > 0 and L.tstat(te) >= 2
            p("   %-38s TRAIN %s | TEST %s%s" % (k_, R.fmt(tr), R.fmt(te), "  <- HELD UP" if ok else ""))
            if ok and inst:
                picks.append((name, k_, R.fmt(te)))
        p("")
    p("VERDICT - settings that won on TRAIN and again on the unseen TEST period (t over 2), after IG's spread:")
    for w in picks:
        p("   %-14s %-38s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-rolling.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
