"""
SCALP RESEARCH ROUND 3 - the published scalping setups (TradeZella "4 high-frequency setups", TradingSim "4 scalping
strategies"), coded with their stated entry / stop / target rules, on 3 years of 1-minute prices, after IG's spread.
Each market trades its real session (US: 9:30-16:00 New York; Europe: 8:00-16:30 UK; FX: 8:00-17:00 UK;
Australia: 10:00-16:00 Sydney). Fair test: TRAIN before the split, judged on the unseen TEST period.
Places no trades. Writes results/scalp-articles.txt

  ORB scalp        : 15 (or 5/30) minute opening range; first 1-min close outside it; stop at the MIDDLE of the range;
                     target = 1x the range beyond the breakout; entries only in the hour after the range; out at close.
  VWAP pullback    : price has held above (below) the session average for 30 minutes; pulls back to within d of it;
                     a reversal candle closes back on the trend side; stop just beyond the average;
                     target = the prior intraday swing high (low). Not in the first 15 minutes.
                     (Index CFDs have no real volume, so VWAP = the session's running average price.)
  micro pullback   : strong day (moved k x the usual 1-min range from the open in the first hour); pullback to the
                     20-bar average; bullish (bearish) candle back above (below) it; buy the break of its high;
                     stop = pullback low; target = the day's high so far; out if half the move is given back.
  MA pullback      : 20-bar average rising; a bar dips to it and closes back above; stop = pullback low; target = the
                     high of the last 20 bars.
  stoch + Bollinger: %K crosses %D below 20 (above 80); within 3 bars price closes back over the middle band; exit
                     at the opposite outer band; stop = the 5-bar low (high); 30-minute time limit.
  range fade       : price pokes above the last N bars' high (below the low) and closes back inside; sell (buy);
                     stop just beyond the poke; target = the middle of the range.
"""
import datetime as dt
import math
import os
import random
import statistics as stats
import sys
from zoneinfo import ZoneInfo

import scalp_long_test as L

SPLIT = dt.datetime(2025, 7, 1, tzinfo=dt.timezone.utc)
NY, SYD = ZoneInfo("America/New_York"), ZoneInfo("Australia/Sydney")
T = dt.time
SESS = {"usa500idxusd": (NY, T(9, 30), T(16, 0)), "usatechidxusd": (NY, T(9, 30), T(16, 0)),
        "deuidxeur": (L.LDN, T(8, 0), T(16, 30)), "fraidxeur": (L.LDN, T(8, 0), T(16, 30)), "gbridxgbp": (L.LDN, T(8, 0), T(16, 30)),
        "eurusd": (L.LDN, T(8, 0), T(17, 0)), "gbpusd": (L.LDN, T(8, 0), T(17, 0)), "ausidxaud": (SYD, T(10, 0), T(16, 0)),
        None: (L.LDN, T(8, 0), T(16, 30))}


def sessions(b, inst):
    tz, a, z = SESS[inst]
    out = {}
    for x in b:
        lt = x["t"].astimezone(tz)
        if lt.weekday() < 5 and a <= lt.time() < z:
            out.setdefault(lt.date(), []).append(x)
    return [s for _, s in sorted(out.items()) if len(s) >= 0.8 * ((z.hour * 60 + z.minute) - (a.hour * 60 + a.minute))]


def trade(s, i, side, stop, target, max_bars=None, giveback=None):
    """Enter at s[i] open. Stop first if both hit in one bar. Out at the session end or after max_bars.
    Returns bp before cost, or None if the levels make no sense."""
    if i >= len(s):
        return None
    e = s[i]["o"]
    if (stop is not None and (stop >= e if side > 0 else stop <= e)) or (target is not None and (target <= e if side > 0 else target >= e)):
        return None
    last = len(s) - 1 if max_bars is None else min(len(s) - 1, i + max_bars - 1)
    for j in range(i, last + 1):
        x = s[j]
        if stop is not None and ((x["l"] <= stop) if side > 0 else (x["h"] >= stop)):
            return (stop - e) * side / e * 1e4
        if giveback is not None and ((x["l"] <= giveback) if side > 0 else (x["h"] >= giveback)):
            return (giveback - e) * side / e * 1e4
        if target is not None and ((x["h"] >= target) if side > 0 else (x["l"] <= target)):
            return (target - e) * side / e * 1e4
    return (s[last]["c"] - e) * side / e * 1e4


def sma(vals, n, i):
    return sum(vals[i - n + 1:i + 1]) / n if i >= n - 1 else None


def avg_range(s, i, n=20):
    lo = max(0, i - n + 1)
    return sum(x["h"] - x["l"] for x in s[lo:i + 1]) / (i + 1 - lo)


def orb(s, mins):
    if len(s) <= mins + 1:
        return []
    hi, lo = max(x["h"] for x in s[:mins]), min(x["l"] for x in s[:mins])
    rng = hi - lo
    if rng <= 0:
        return []
    for i in range(mins, min(mins + 60, len(s) - 1)):
        c = s[i]["c"]
        if c > hi:
            return [(i + 1, trade(s, i + 1, 1, (hi + lo) / 2, hi + rng))]
        if c < lo:
            return [(i + 1, trade(s, i + 1, -1, (hi + lo) / 2, lo - rng))]
    return []


def vwap_pullback(s, dmul):
    out, cum, free = [], 0.0, 0
    vw = []
    for i, x in enumerate(s):
        cum += (x["h"] + x["l"] + x["c"]) / 3
        vw.append(cum / (i + 1))
    n = len(s)
    for i in range(30, n - 1):
        if i < free or i < 15:
            continue
        mins_left = n - i
        if not (i < 120 or mins_left <= 90):
            continue
        ar = avg_range(s, i)
        above = sum(1 for k in range(i - 30, i) if s[k]["c"] > vw[k]) / 30
        d = dmul * ar
        for side in (1, -1):
            trend = above >= 0.8 if side > 0 else above <= 0.2
            if not trend:
                continue
            touched = (s[i]["l"] <= vw[i] + d) if side > 0 else (s[i]["h"] >= vw[i] - d)
            rev = (s[i]["c"] > s[i]["o"] and s[i]["c"] > vw[i]) if side > 0 else (s[i]["c"] < s[i]["o"] and s[i]["c"] < vw[i])
            if touched and rev:
                stop = vw[i] - side * ar
                tgt = max(x["h"] for x in s[max(0, i - 30):i]) if side > 0 else min(x["l"] for x in s[max(0, i - 30):i])
                r = trade(s, i + 1, side, stop, tgt, 30)
                if r is not None:
                    out.append((i + 1, r))
                    free = i + 31
                break
    return out


def micro_pullback(s, k):
    out = []
    n = len(s)
    if n < 80:
        return out
    closes = [x["c"] for x in s]
    o = s[0]["o"]
    ar0 = avg_range(s, 59, 60)
    if ar0 <= 0:
        return out
    hi60, lo60 = max(x["h"] for x in s[:60]), min(x["l"] for x in s[:60])
    side = 1 if hi60 - o >= k * ar0 and closes[59] > o else -1 if o - lo60 >= k * ar0 and closes[59] < o else 0
    if not side:
        return out
    move = (hi60 - o) if side > 0 else (o - lo60)
    give = o + side * 0.5 * move
    for i in range(60, min(n - 6, 150)):
        m = sma(closes, 20, i)
        x = s[i]
        dipped = any((s[j]["l"] <= sma(closes, 20, j)) if side > 0 else (s[j]["h"] >= sma(closes, 20, j)) for j in range(i - 3, i + 1))
        rev = (x["c"] > x["o"] and x["c"] > m) if side > 0 else (x["c"] < x["o"] and x["c"] < m)
        if dipped and rev:
            trig = x["h"] if side > 0 else x["l"]
            for j in range(i + 1, min(i + 6, n - 1)):
                if (s[j]["h"] > trig) if side > 0 else (s[j]["l"] < trig):
                    # filled at the trigger on the break (use next bar open if it gapped through)
                    stop = min(y["l"] for y in s[i - 9:i + 1]) if side > 0 else max(y["h"] for y in s[i - 9:i + 1])
                    tgt = max(y["h"] for y in s[:i]) if side > 0 else min(y["l"] for y in s[:i])
                    r = trade(s, j + 1, side, stop, tgt, None, give)
                    return [(j + 1, r)] if r is not None else []
            return out
    return out


def ma_pullback(s, hold):
    out, free = [], 0
    closes = [x["c"] for x in s]
    for i in range(30, len(s) - 1):
        if i < free:
            continue
        m, m10 = sma(closes, 20, i), sma(closes, 20, i - 10)
        x = s[i]
        for side in (1, -1):
            if (m > m10 and x["l"] <= m < x["c"]) if side > 0 else (m < m10 and x["h"] >= m > x["c"]):
                stop = min(y["l"] for y in s[i - 4:i + 1]) if side > 0 else max(y["h"] for y in s[i - 4:i + 1])
                tgt = max(y["h"] for y in s[i - 20:i]) if side > 0 else min(y["l"] for y in s[i - 20:i])
                r = trade(s, i + 1, side, stop, tgt, hold)
                if r is not None:
                    out.append((i + 1, r))
                    free = i + 1 + hold
                break
    return out


def stoch_kd(s, i, n=14):
    def k_at(j):
        w = s[j - n + 1:j + 1]
        hh, ll = max(y["h"] for y in w), min(y["l"] for y in w)
        return 50.0 if hh == ll else (s[j]["c"] - ll) / (hh - ll) * 100
    ks = [k_at(j) for j in range(i - 3, i + 1)]
    return ks[-2], sum(ks[-4:-1]) / 3, ks[-1], sum(ks[-3:]) / 3


def stoch_bb(s, need_mid):
    out, free, pend = [], 0, None
    closes = [x["c"] for x in s]
    for i in range(25, len(s) - 1):
        if i < free:
            continue
        k0, d0, k1, d1 = stoch_kd(s, i)
        if k0 <= d0 and k1 > d1 and k1 < 20:
            pend = (1, i)
        elif k0 >= d0 and k1 < d1 and k1 > 80:
            pend = (-1, i)
        if not pend or i - pend[1] > 3:
            continue
        side = pend[0]
        w = closes[i - 19:i + 1]
        mid = sum(w) / 20
        sd = math.sqrt(max(sum(c * c for c in w) / 20 - mid * mid, 0))
        if need_mid and not ((closes[i] > mid) if side > 0 else (closes[i] < mid)):
            continue
        stop = min(y["l"] for y in s[i - 4:i + 1]) if side > 0 else max(y["h"] for y in s[i - 4:i + 1])
        tgt = mid + side * 2 * sd
        r = trade(s, i + 1, side, stop, tgt, 30)
        pend = None
        if r is not None:
            out.append((i + 1, r))
            free = i + 31
    return out


def range_fade(s, N):
    out, free = [], 0
    for i in range(N + 1, len(s) - 1):
        if i < free:
            continue
        w = s[i - N:i]
        hi, lo = max(y["h"] for y in w), min(y["l"] for y in w)
        x = s[i]
        if x["h"] > hi and lo < x["c"] < hi:
            r = trade(s, i + 1, -1, x["h"] + 0.1 * (hi - lo), (hi + lo) / 2, 60)
        elif x["l"] < lo and lo < x["c"] < hi:
            r = trade(s, i + 1, 1, x["l"] - 0.1 * (hi - lo), (hi + lo) / 2, 60)
        else:
            continue
        if r is not None:
            out.append((i + 1, r))
            free = i + 61
    return out


IDEAS = [("ORB scalp 15m (stop mid, target 1x range)", lambda s: orb(s, 15)), ("ORB scalp 5m", lambda s: orb(s, 5)),
         ("ORB scalp 30m", lambda s: orb(s, 30)),
         ("VWAP pullback (touch within 0.5 range)", lambda s: vwap_pullback(s, 0.5)), ("VWAP pullback (within 1 range)", lambda s: vwap_pullback(s, 1.0)),
         ("micro pullback (strong day 10x range)", lambda s: micro_pullback(s, 10)), ("micro pullback (strong day 20x range)", lambda s: micro_pullback(s, 20)),
         ("MA pullback, max 15 min", lambda s: ma_pullback(s, 15)), ("MA pullback, max 30 min", lambda s: ma_pullback(s, 30)),
         ("stochastic + Bollinger (middle-line confirm)", lambda s: stoch_bb(s, True)), ("stochastic + Bollinger (no confirm)", lambda s: stoch_bb(s, False)),
         ("range fade, 30-bar range", lambda s: range_fade(s, 30)), ("range fade, 60-bar range", lambda s: range_fade(s, 60))]


def run_market(b, inst, cost):
    res = {k: ([], []) for k, _ in IDEAS}
    for s in sessions(b, inst):
        test = s[0]["t"] >= SPLIT
        for k, f in IDEAS:
            for _, r in f(s):
                if r is not None:
                    res[k][1 if test else 0].append(r - cost)
    return res


def fmt(v):
    if len(v) < 2:
        return "%5d trades" % len(v)
    return "%5d trades win %3.0f%% avg %+6.2fbp t=%+5.2f" % (len(v), 100 * sum(x > 0 for x in v) / len(v), stats.mean(v), L.tstat(v))


def fake(n_days=900, seed=9):
    rnd = random.Random(seed)
    t = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)
    p, out = 10000.0, []
    for _ in range(n_days * 1440):
        if t.weekday() < 5 and 7 <= t.hour < 17:
            o = p
            path = [p := p + rnd.gauss(0, 1.0) for _ in range(4)]
            out.append({"t": t, "uk": t.astimezone(L.LDN), "o": o, "h": max([o] + path), "l": min([o] + path), "c": p})
        t += dt.timedelta(minutes=1)
    return out


def main():
    lines, picks = [], []
    p = lines.append
    p("SCALP RESEARCH ROUND 3 - the published scalping setups (TradeZella, TradingSim) with their own stop/target rules,")
    p("3 years of 1-minute prices, each market in its real session, AFTER IG's spread. Made %s UTC" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("TRAIN = before %s, TEST = after (unseen). A setup passes only if positive on TRAIN and positive with t over 2 on TEST.\n" % SPLIT.date())
    todo = [("FAKE RANDOM PRICES (no pattern exists; cost 1bp)", None, 1.0)]
    only = sys.argv[1:]
    todo += [(n, inst, sp) for n, inst, sp, _, _ in L.MARKETS if inst in SESS and (not only or inst in only)]
    for name, inst, sp in todo:
        b = fake() if inst is None else L.load(inst)
        if len(b) < 5000:
            p("%s: no data\n" % name)
            continue
        res = run_market(b, inst, sp)
        del b
        p("%s" % name)
        for k, _ in IDEAS:
            tr, te = res[k]
            ok = len(tr) >= 30 and len(te) >= 20 and stats.mean(tr) > 0 and stats.mean(te) > 0 and L.tstat(te) >= 2
            p("   %-45s TRAIN %-42s | TEST %s%s" % (k, fmt(tr), fmt(te), "  <- HELD UP" if ok else ""))
            if ok and inst:
                picks.append((name, k, fmt(te)))
        p("")
    p("VERDICT - published setups that made money after IG's spread on TRAIN and again on the unseen TEST period (t over 2):")
    for w in picks:
        p("   %-30s %-45s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-articles.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
