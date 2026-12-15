"""
SECONDS SCALPING TEST - in and out within seconds, on every price tick (Dukascopy, millisecond timestamps).
Asks: is there ANY pattern a few seconds ahead, and does it survive (a) the delay of a real order from our bot to IG
and back, and (b) IG's spread? Places no trades. Writes results/scalp-tick-test.txt

Ideas, checked at every tick (one trade at a time):
  ticks-follow k : the last k price changes all went the same way -> follow
  ticks-fade k   : the same, faded
  jump-follow    : the price moved more than 3x its usual 1-second move in the last second -> follow
  jump-fade      : the same, faded
Held for H seconds. Delay = time from the signal to our order being filled (0 = impossible, 0.25 s = very good
retail, 1 s = typical for our bot). Prices are mid prices; cost = IG's spread, paid once per trade.
Fair test: settings judged on the first half of the period, then checked on the second half.
"""
import bisect
import datetime as dt
import glob
import math
import os
import random
import statistics as stats
import sys

import scalp_long_test as L

DATA = os.environ.get("DATA_DIR", "ticks")
DELAYS = (0.0, 0.25, 1.0)
HOLDS = (2, 5, 15, 30)
MARKETS = [("EUR/USD", "eurusd", 0.65, L.T(8, 0), L.T(17, 0)), ("US 500", "usa500idxusd", 0.71, L.T(14, 40), L.T(21, 0)),
           ("US Tech 100", "usatechidxusd", 0.46, L.T(14, 40), L.T(21, 0)), ("Germany 40", "deuidxeur", 0.59, L.T(8, 10), L.T(16, 15))]


def load(inst, h0, h1):
    ts, mid = [], []
    for path in sorted(glob.glob(os.path.join(DATA, inst + "*.csv"))):
        with open(path) as f:
            head = [h.strip() for h in f.readline().split(",")]
            it, ia, ib = head.index("timestamp"), head.index("askPrice"), head.index("bidPrice")
            for line in f:
                p = line.split(",")
                try:
                    t, a, b = int(float(p[it])) / 1000.0, float(p[ia]), float(p[ib])
                except (ValueError, IndexError):
                    continue
                if a <= 0 or b <= 0:
                    continue
                uk = dt.datetime.fromtimestamp(t, dt.timezone.utc).astimezone(L.LDN)
                if not L.in_hours(uk, h0, h1):
                    continue
                m = (a + b) / 2
                if mid and m == mid[-1]:
                    continue  # only real price changes
                ts.append(t)
                mid.append(m)
    return ts, mid


def signals(ts, mid):
    S = {}
    n = len(mid)
    d = [0] + [1 if mid[i] > mid[i - 1] else -1 for i in range(1, n)]
    for k in (3, 5, 8):
        f = []
        run = 0
        for i in range(1, n):
            run = run + 1 if d[i] == d[i - 1] else 1
            if run == k:
                f.append((i, d[i]))
        S["ticks-follow %d" % k] = f
        S["ticks-fade %d" % k] = [(i, -s) for i, s in f]
    # 1-second moves: typical size from the last 5 minutes
    jf, j = [], 0
    hist = []
    for i in range(n):
        while ts[j] < ts[i] - 1.0:
            j += 1
        mv = mid[i] - mid[j]
        hist.append(abs(mv))
        if len(hist) > 3000:
            hist = hist[-3000:]
        if len(hist) >= 500 and i % 1 == 0:
            usual = sum(hist[-500:]) / 500
            if usual > 0 and abs(mv) > 3 * usual:
                jf.append((i, 1 if mv > 0 else -1))
    S["jump-follow"] = jf
    S["jump-fade"] = [(i, -s) for i, s in jf]
    return S


def trade(ts, mid, sigs, delay, hold, cost):
    out, free_t = [], 0.0
    for i, side in sigs:
        t0 = ts[i]
        if t0 < free_t:
            continue
        a = bisect.bisect_left(ts, t0 + delay)  # first price at or after the order reaches IG
        if a >= len(ts) or ts[a] - t0 > delay + 5:
            continue
        b = bisect.bisect_right(ts, ts[a] + hold) - 1  # last price before the hold ends
        if b <= a or ts[a] + hold - ts[b] > 30:
            continue
        out.append((t0, (mid[b] - mid[a]) * side / mid[a] * 1e4 - cost))
        free_t = ts[b]
    return out


def fake(n=600_000, seed=5):
    rnd = random.Random(seed)
    t, m, ts, mid = 1.7e9, 10000.0, [], []
    for _ in range(n):
        t += rnd.expovariate(3.0)
        m += rnd.choice((-0.25, 0.25))
        ts.append(t)
        mid.append(m)
    return ts, mid


def tline(v):
    if len(v) < 2:
        return "%6d trades" % len(v)
    sd = stats.pstdev(v)
    return "%6d trades avg %+6.3fbp t=%+6.2f" % (len(v), stats.mean(v), stats.mean(v) / (sd / math.sqrt(len(v))) if sd else 0)


def study(name, ts, mid, cost, p):
    p("%s: %d price changes" % (name, len(ts)))
    if len(ts) < 5000:
        p("   not enough data\n")
        return []
    half = ts[len(ts) // 2]
    S = signals(ts, mid)
    keep = []
    p("   %-15s %-7s %-6s %-44s %s" % ("idea", "delay", "hold", "FIRST HALF (no cost | after spread)", "SECOND HALF after spread"))
    for k, sigs in S.items():
        for hold in HOLDS:
            for delay in DELAYS:
                raw = trade(ts, mid, sigs, delay, hold, 0.0)
                r1 = [r for t, r in raw if t < half]
                r2 = [r - cost for t, r in raw if t >= half]
                if len(r1) < 30:
                    continue
                m_raw = stats.mean(r1)
                c1 = [r - cost for r in r1]
                keep.append((k, delay, hold, m_raw, c1, r2))
    # show, for each idea, the best setting on the first half (after cost) and how it did on the second half
    for k in S:
        rows = [r for r in keep if r[0] == k]
        if not rows:
            continue
        for delay in DELAYS:
            rr = [r for r in rows if r[1] == delay]
            if not rr:
                continue
            best = max(rr, key=lambda r: stats.mean(r[4]))
            p("   %-15s %-7s %-6s no cost %+6.3fbp | %-28s | %s"
              % (k, "%.2fs" % delay, "%ds" % best[2], best[3], tline(best[4]), tline(best[5])))
    p("")
    return keep


def main():
    lines = []
    p = lines.append
    p("SECONDS SCALPING TEST - every tick, in and out within seconds, after IG's spread. Made %s UTC" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("bp = 0.01%% of the price. 'no cost' = before IG's spread. delay = signal to fill (0 s is impossible for us; ~1 s is realistic).")
    p("t over +2 = probably real. A usable idea must still be positive AFTER the spread, at a realistic delay, in the SECOND half.\n")
    ts, mid = fake()
    study("FAKE RANDOM TICKS (no pattern; cost 0.65bp)", ts, mid, 0.65, p)
    winners = []
    only = sys.argv[1:]
    for name, inst, sp, h0, h1 in MARKETS:
        if only and inst not in only:
            continue
        ts, mid = load(inst, h0, h1)
        rows = study("%s (IG spread %.2fbp)" % (name, sp), ts, mid, sp, p)
        for k, delay, hold, m_raw, c1, r2 in rows:
            if delay >= 0.25 and len(c1) > 1 and stats.mean(c1) > 0 and len(r2) > 30 and stats.mean(r2) > 0:
                sd = stats.pstdev(r2)
                if sd and stats.mean(r2) / (sd / math.sqrt(len(r2))) >= 2:
                    winners.append((name, k, delay, hold, tline(r2)))
        del ts, mid
    p("VERDICT - ideas positive after IG's spread at a realistic delay (0.25 s or more), in BOTH halves, t over 2 in the second:")
    for w in winners:
        p("   %-12s %-15s delay %.2fs hold %ds  second half: %s" % w)
    if not winners:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-tick-test.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
