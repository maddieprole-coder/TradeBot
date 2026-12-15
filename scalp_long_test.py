"""
LONG SCALP TEST - the live scalper's exact rules on ~3 years of 1-MINUTE prices (Dukascopy), after IG's spread.
Yahoo only keeps 30 days of 1-minute bars; Dukascopy (a Swiss bank) publishes years of them for free.
Places no trades. Run by .github/workflows/scalp-long-test.yml, which downloads the data first.

Rules (copied from scalp.py):
  1-min momentum : last finished 1-min bar moved 1.5x-6x its usual size AND broke the last 5 bars' high/low.
                   target = stop = max(2 x average range, 3 spreads). Out after 3 minutes.
  5-min RSI 30/70 and Stochastic 20/80 (5-minute bars built from the 1-minute ones):
                   target = stop = max(ATR, 3 spreads). Out after 20 minutes.
  Only in each market's live hours (UK time). Entry at the next bar's open. If the target and the stop are both
  inside one bar we count the STOP (cautious). Cost = IG's normal busy-hours spread, paid once per trade.
Also shows every result with NO cost, to see whether there is any edge at all before IG's spread.
Writes results/scalp-long-test.txt
"""
import datetime as dt
import glob
import math
import os
import statistics as stats
import sys
from zoneinfo import ZoneInfo

import scalp

LDN = ZoneInfo("Europe/London")
DATA = os.environ.get("DATA_DIR", "data")
T = dt.time
# name, Dukascopy id, IG busy-hours spread (basis points, measured on IG demo), live hours (UK)
MARKETS = [("US 500", "usa500idxusd", 0.71, T(14, 40), T(21, 55)), ("US Tech 100", "usatechidxusd", 0.46, T(14, 40), T(21, 55)),
           ("Germany 40", "deuidxeur", 0.59, T(8, 10), T(16, 15)), ("France 40", "fraidxeur", 1.46, T(8, 10), T(16, 15)),
           ("FTSE 100", "gbridxgbp", 0.93, T(8, 10), T(16, 15)), ("EUR/USD", "eurusd", 0.65, T(8, 0), T(17, 0)),
           ("GBP/USD", "gbpusd", 0.90, T(8, 0), T(17, 0)), ("Australia 200", "ausidxaud", 1.2, T(23, 5), T(5, 0)),
           # not traded live any more - for comparison
           ("Gold", "xauusd", 2.17, T(13, 30), T(21, 55)), ("EU Stocks 50", "eusidxeur", 2.46, T(8, 10), T(16, 15))]


def load(inst):
    """1-minute bars from the Dukascopy CSV(s): list of dicts with t (UTC), uk (London time), o h l c."""
    out = []
    for path in sorted(glob.glob(os.path.join(DATA, inst + "*.csv"))):
        with open(path) as f:
            head = f.readline().strip().split(",")
            ix = {k: head.index(k) for k in ("timestamp", "open", "high", "low", "close")}
            for line in f:
                p = line.rstrip().split(",")
                try:
                    ts = int(float(p[ix["timestamp"]]))
                    o, h, l, c = (float(p[ix[k]]) for k in ("open", "high", "low", "close"))
                except (ValueError, IndexError):
                    continue
                if h <= 0:
                    continue
                t = dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc)
                out.append({"t": t, "o": o, "h": h, "l": l, "c": c})
    out.sort(key=lambda x: x["t"])
    ded, last = [], None
    for x in out:
        if x["t"] != last:
            ded.append(x)
            last = x["t"]
    for x in ded:
        x["uk"] = x["t"].astimezone(LDN)
    return ded


def in_hours(uk, h0, h1):
    t = uk.time()
    if h1 > h0:
        return uk.weekday() < 5 and h0 <= t < h1
    # wraps past midnight (Australia: Sun-Thu evenings into Mon-Fri mornings)
    return (t >= h0 and uk.weekday() in (6, 0, 1, 2, 3)) or (t < h1 and uk.weekday() < 5)


def to5(b1):
    """5-minute bars on the UK clock from 1-minute bars."""
    out, cur, key = [], None, None
    for x in b1:
        k = x["t"].replace(minute=x["t"].minute - x["t"].minute % 5, second=0, microsecond=0)
        if k != key:
            if cur:
                out.append(cur)
            cur, key = {"t": k, "uk": k.astimezone(LDN), "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"]}, k
        else:
            cur["h"], cur["l"], cur["c"] = max(cur["h"], x["h"]), min(cur["l"], x["l"]), x["c"]
    if cur:
        out.append(cur)
    return out


def play(b, i, side, d, hold_bars, gap_s):
    """Enter at bar i's open; exit at target/stop/time. Result in price units BEFORE the spread."""
    if i >= len(b):
        return None
    e = b[i]["o"]
    tgt, stp = (e + d, e - d) if side > 0 else (e - d, e + d)
    end = min(i + hold_bars, len(b))
    for j in range(i, end):
        x = b[j]
        if j > i and (x["t"] - b[j - 1]["t"]).total_seconds() > gap_s:  # market closed / data gap: out at the last price
            return (b[j - 1]["c"] - e) * side
        if (x["l"] <= stp) if side > 0 else (x["h"] >= stp):
            return -d
        if (x["h"] >= tgt) if side > 0 else (x["l"] <= tgt):
            return d
    return (b[end - 1]["c"] - e) * side


def five_min(b, sp_bp, h0, h1):
    res = {"RSI 30/70": [], "Stochastic 20/80": []}
    free_from = 0
    for i in range(40, len(b) - 1):
        if i < free_from or not in_hours(b[i]["uk"], h0, h1):
            continue
        w = b[i - 39:i + 1]
        a = scalp.atr(w)
        if not a:
            continue
        sig = None
        r0, r1 = scalp.rsi([x["c"] for x in w])
        if r0 is not None and r0 < 30 <= r1:
            sig = ("RSI 30/70", 1)
        elif r0 is not None and r0 > 70 >= r1:
            sig = ("RSI 30/70", -1)
        s5 = scalp.stoch(w)
        if not sig and s5:
            k0, d0, k1, d1 = s5
            if k0 <= d0 and k1 > d1 and k1 < 20:
                sig = ("Stochastic 20/80", 1)
            elif k0 >= d0 and k1 < d1 and k1 > 80:
                sig = ("Stochastic 20/80", -1)
        if sig:
            spx = b[i]["c"] * sp_bp / 1e4
            r = play(b, i + 1, sig[1], max(a, 3 * spx), 4, 1500)
            if r is not None:
                res[sig[0]].append((b[i]["uk"], r / b[i]["c"] * 1e4))
                free_from = i + 5
    return res


def one_min(b, sp_bp, h0, h1):
    out, free_from = [], 0
    for i in range(22, len(b) - 1):
        if i < free_from or not in_hours(b[i]["uk"], h0, h1):
            continue
        last, prev, w = b[i], b[i - 5:i], b[i - 20:i]
        if (last["t"] - w[0]["t"]).total_seconds() > 30 * 60:  # quiet/closed spell in the window: skip
            continue
        usual = sum(abs(x["c"] - x["o"]) for x in w) / 20
        rng = sum(x["h"] - x["l"] for x in w) / 20
        move = last["c"] - last["o"]
        if usual <= 0 or not (1.5 * usual < abs(move) <= scalp.SPIKE_SKIP * usual):
            continue
        side = 1 if move > 0 and last["c"] > max(x["h"] for x in prev) else -1 if move < 0 and last["c"] < min(x["l"] for x in prev) else 0
        if not side:
            continue
        spx = last["c"] * sp_bp / 1e4
        r = play(b, i + 1, side, max(2 * rng, 3 * spx), 3, 300)
        if r is not None:
            out.append((last["uk"], r / last["c"] * 1e4))
            free_from = i + 4
    return out


def tstat(v):
    if len(v) < 2:
        return 0.0
    sd = stats.pstdev(v)
    return stats.mean(v) / (sd / math.sqrt(len(v))) if sd else 0.0


def line(xs, sp_bp):
    """xs = [(uk time, result in bp BEFORE cost)]. Shows after-cost results, plus the no-cost average."""
    if len(xs) < 2:
        return "%6d trades" % len(xs), None
    raw = [r for _, r in xs]
    v = [r - sp_bp for r in raw]
    m, t = stats.mean(v), tstat(v)
    h = len(v) // 2
    yrs = {}
    for (u, _), x in zip(xs, v):
        yrs.setdefault(u.year, []).append(x)
    ytxt = "  ".join("%d %+5.2f" % (y, stats.mean(a)) for y, a in sorted(yrs.items()) if len(a) >= 20)
    return ("%6d trades  win %3.0f%%  avg %+6.2fbp  t=%+6.2f  | no cost %+5.2fbp | by year: %s"
            % (len(v), 100 * sum(x > 0 for x in v) / len(v), m, t, stats.mean(raw), ytxt)), \
        {"m": m, "t": t, "raw": stats.mean(raw), "traw": tstat(raw), "h1": stats.mean(v[:h]), "h2": stats.mean(v[h:]), "n": len(v),
         "years": {y: stats.mean(a) for y, a in yrs.items() if len(a) >= 20}}


def fake(n=400_000, seed=7):
    """A pure random walk with no pattern: a fair test must show ~0 before costs and lose exactly the spread after."""
    import random
    rnd = random.Random(seed)
    t = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)
    p, out = 10000.0, []
    while len(out) < n:
        if t.weekday() < 5:
            o = p
            path = [p := p + rnd.gauss(0, 1.0) for _ in range(6)]
            out.append({"t": t, "uk": t.astimezone(LDN), "o": o, "h": max([o] + path), "l": min([o] + path), "c": p})
        t += dt.timedelta(minutes=1)
    return out


def main():
    lines, score = [], []
    p = lines.append
    p("LONG SCALP TEST - the live scalper's exact rules on years of 1-minute prices (Dukascopy), AFTER IG's spread")
    p("bp = basis points (1bp = 0.01%% of the price). t = how sure: over +2 or under -2 means probably real, not luck.")
    p("'no cost' = the same trades if IG charged nothing: shows whether there is any edge before the spread. Made %s UTC\n"
      % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))

    # 0) the honesty check on fake random data
    b1 = fake()
    r1, r5 = one_min(b1, 1.0, T(8, 0), T(17, 0)), five_min(to5(b1), 1.0, T(8, 0), T(17, 0))
    p("CHECK ON FAKE RANDOM PRICES (no pattern exists, cost set to 1.0bp): should be ~0 with no cost and ~-1.0 after cost")
    for k, xs in [("1-min momentum", r1)] + list(r5.items()):
        p("   %-17s %s" % (k, line(xs, 1.0)[0]))
    p("")

    only = sys.argv[1:]
    for name, inst, sp, h0, h1 in MARKETS:
        if only and inst not in only:
            continue
        b1 = load(inst)
        if len(b1) < 1000:
            p("%s: no data downloaded (%d bars)\n" % (name, len(b1)))
            continue
        p("%s (spread %.2fbp, hours %s-%s UK)  %d one-minute bars, %s to %s"
          % (name, sp, h0.strftime("%H:%M"), h1.strftime("%H:%M"), len(b1), b1[0]["uk"].date(), b1[-1]["uk"].date()))
        res = [("1-min momentum", one_min(b1, sp, h0, h1))] + list(five_min(to5(b1), sp, h0, h1).items())
        allx = []
        for k, xs in res:
            txt, st = line(xs, sp)
            p("   %-17s %s" % (k, txt))
            allx += xs
            if st:
                score.append((name, k, st))
        p("   %-17s %s\n" % ("ALL THREE", line(sorted(allx, key=lambda x: x[0]), sp)[0]))
        del b1

    p("VERDICT - market + strategy pairs that made money after costs in BOTH halves AND every full year, 200+ trades:")
    good = [(n, k, s) for n, k, s in score if s["n"] >= 200 and s["m"] > 0 and s["h1"] > 0 and s["h2"] > 0 and all(v > 0 for v in s["years"].values())]
    for n, k, s in sorted(good, key=lambda g: -g[2]["t"]):
        p("   %-14s %-17s avg %+5.2fbp t=%+.2f (%d trades)%s" % (n, k, s["m"], s["t"], s["n"], "  <- strong" if s["t"] >= 2 else "  (could still be luck)"))
    if not good:
        p("   none")
    p("\nBEFORE COSTS - pairs with a real edge before IG's spread (no-cost avg > 0 and t over 2 with no cost):")
    pre = [(n, k, s) for n, k, s in score if s["raw"] > 0 and s["traw"] >= 2]
    for n, k, s in sorted(pre, key=lambda g: -g[2]["traw"]):
        p("   %-14s %-17s no cost %+5.2fbp (t=%+.2f), after IG's spread %+5.2fbp (%d trades)" % (n, k, s["raw"], s["traw"], s["m"], s["n"]))
    if not pre:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-long-test.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
