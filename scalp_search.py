"""
SCALP STRATEGY SEARCH - lots of scalping ideas we don't use yet, on years of 1-minute prices, after IG's spread.
Fair test: each idea's settings are chosen on the TRAIN years only, then judged on the later TEST years it never saw.
The same search is also run on fake random prices, to show how often pure luck looks like a winner.
Places no trades. Writes results/scalp-search.txt

Ideas (none of them used by the live scalper):
  fade      : a 1-minute bar moves k x its usual size -> bet it snaps back
  breakout  : price breaks the highest high / lowest low of the last N minutes -> follow it
  stretch   : price is z standard deviations from its 30-minute average -> bet it comes back
  squeeze   : the last 5-minute bar is the narrowest of the last 7 (NR7) -> follow whichever way it breaks
  orb       : opening-range breakout - the first 15/30 minutes of the session set a range; follow the first break
  orbfade   : the same break, faded
  dayhilo   : price breaks yesterday's high/low -> follow it
  intraday  : the last 30 minutes follow the direction of the day so far (US stocks are known for this)
  clock     : the same half-hour every day tends to go the same way (direction learned on TRAIN only)
Exits: target = stop = m x the average 1-minute range, out after H minutes (or at the session end).
"""
import datetime as dt
import math
import os
import random
import statistics as stats
import sys
from zoneinfo import ZoneInfo

import scalp_long_test as L

NY = ZoneInfo("America/New_York")
SPLIT = dt.datetime(2025, 7, 1, tzinfo=dt.timezone.utc)
MIN_TRADES = 60


def prep(b, h0, h1):
    """Rolling helpers on 1-minute bars."""
    n = len(b)
    for x in b:
        x["busy"] = L.in_hours(x["uk"], h0, h1)
        x["day"] = x["uk"].date() if h1 > h0 else (x["uk"] + dt.timedelta(hours=6)).date()
    rng = [x["h"] - x["l"] for x in b]
    body = [abs(x["c"] - x["o"]) for x in b]
    s_r = s_b = 0.0
    for i in range(n):
        s_r += rng[i]
        s_b += body[i]
        if i >= 20:
            s_r -= rng[i - 20]
            s_b -= body[i - 20]
        b[i]["rng20"] = s_r / min(i + 1, 20)
        b[i]["usual"] = s_b / min(i + 1, 20)
    return b


def play(b, i, side, d, hold, cost_bp, session_end=True):
    """Enter at bar i's open, target = stop = d, out after `hold` bars, at a data gap, or when the session ends.
    Returns the result in bp after cost."""
    if i >= len(b) or not b[i]["busy"]:
        return None
    e = b[i]["o"]
    tgt, stp = (e + d, e - d) if side > 0 else (e - d, e + d)
    end = min(i + hold, len(b))
    j = i
    for j in range(i, end):
        x = b[j]
        if j > i and ((x["t"] - b[j - 1]["t"]).total_seconds() > 600 or (session_end and not x["busy"])):
            return ((b[j - 1]["c"] - e) * side) / e * 1e4 - cost_bp
        if (x["l"] <= stp) if side > 0 else (x["h"] >= stp):
            return -d / e * 1e4 - cost_bp
        if (x["h"] >= tgt) if side > 0 else (x["l"] <= tgt):
            return d / e * 1e4 - cost_bp
    return ((b[end - 1]["c"] - e) * side) / e * 1e4 - cost_bp


def run(b, sigs, m, hold, cost):
    """Trade a list of (bar index, side), one trade at a time."""
    out, free = [], 0
    for i, side in sigs:
        if i < free:
            continue
        d = m * b[i]["rng20"] if m else 1e18
        if d <= 0:
            continue
        r = play(b, i + 1, side, d, hold, cost)
        if r is not None:
            out.append((b[i]["t"], r))
            free = i + 1 + hold
    return out


def signals(b, h0, h1, us):
    """Every idea's raw signals: name -> list of (bar index, side). Uses only information up to bar i."""
    S = {}
    n = len(b)
    busy = [x["busy"] for x in b]
    for k in (3, 5, 8):
        S["fade %dx" % k] = [(i, -1 if b[i]["c"] > b[i]["o"] else 1) for i in range(21, n - 1)
                             if busy[i] and b[i - 1]["usual"] > 0 and abs(b[i]["c"] - b[i]["o"]) > k * b[i - 1]["usual"]]
    from collections import deque
    for N in (30, 60):
        s, qh, ql = [], deque(), deque()  # rolling max of highs / min of lows over the previous N bars
        for i in range(n - 1):
            if i >= N:
                while qh and qh[0] < i - N:
                    qh.popleft()
                while ql and ql[0] < i - N:
                    ql.popleft()
                if busy[i]:
                    hi, lo = b[qh[0]]["h"], b[ql[0]]["l"]
                    if b[i]["c"] > hi and b[i - 1]["c"] <= hi:
                        s.append((i, 1))
                    elif b[i]["c"] < lo and b[i - 1]["c"] >= lo:
                        s.append((i, -1))
            while qh and b[qh[-1]]["h"] <= b[i]["h"]:
                qh.pop()
            qh.append(i)
            while ql and b[ql[-1]]["l"] >= b[i]["l"]:
                ql.pop()
            ql.append(i)
        S["breakout %dm" % N] = s
    cs = [x["c"] for x in b]
    s1 = s2 = 0.0
    mu_sd = [None] * n
    for i in range(n):
        if i >= 30:
            mu = s1 / 30
            var = max(s2 / 30 - mu * mu, 0.0)
            mu_sd[i] = (mu, math.sqrt(var))
            s1 -= cs[i - 30]
            s2 -= cs[i - 30] ** 2
        s1 += cs[i]
        s2 += cs[i] ** 2
    for z in (2.5, 3.5):
        S["stretch %.1fsd" % z] = [(i, -1 if cs[i] > mu_sd[i][0] else 1) for i in range(30, n - 1)
                                   if busy[i] and mu_sd[i][1] > 0 and abs(cs[i] - mu_sd[i][0]) > z * mu_sd[i][1]]
    # NR7 squeeze on 5-minute blocks: the next 1-minute close outside the narrow bar's range
    b5 = L.to5(b)
    idx = {}
    for i, x in enumerate(b):
        idx.setdefault(x["t"].replace(minute=x["t"].minute - x["t"].minute % 5, second=0, microsecond=0), i)
    s = []
    for j in range(7, len(b5) - 1):
        r = [x["h"] - x["l"] for x in b5[j - 6:j + 1]]
        if r[-1] == min(r) and r[-1] > 0:
            k0 = idx.get(b5[j + 1]["t"])
            if k0 is None:
                continue
            for i in range(k0, min(k0 + 15, n - 1)):
                if b[i]["c"] > b5[j]["h"]:
                    s.append((i, 1))
                    break
                if b[i]["c"] < b5[j]["l"]:
                    s.append((i, -1))
                    break
    S["squeeze NR7"] = [x for x in s if busy[x[0]]]
    # session-based ideas
    days = {}
    for i, x in enumerate(b):
        if busy[i]:
            days.setdefault(x["day"], []).append(i)
    prev_hl = None
    for mins in (15, 30):
        S["orb %dm" % mins], S["orbfade %dm" % mins] = [], []
    S["dayhilo"], S["intraday last30"] = [], []
    for day, ix in sorted(days.items()):
        if len(ix) < 60:
            continue
        for mins in (15, 30):
            first = ix[:mins]
            hi, lo = max(b[i]["h"] for i in first), min(b[i]["l"] for i in first)
            for i in ix[mins:]:
                if b[i]["c"] > hi:
                    S["orb %dm" % mins].append((i, 1))
                    S["orbfade %dm" % mins].append((i, -1))
                    break
                if b[i]["c"] < lo:
                    S["orb %dm" % mins].append((i, -1))
                    S["orbfade %dm" % mins].append((i, 1))
                    break
        if prev_hl:
            for i in ix[1:]:
                if b[i]["c"] > prev_hl[0]:
                    S["dayhilo"].append((i, 1))
                    break
                if b[i]["c"] < prev_hl[1]:
                    S["dayhilo"].append((i, -1))
                    break
        k = len(ix) - 31
        if k > 30:
            mv = b[ix[k]]["c"] - b[ix[0]]["o"]
            if mv:
                S["intraday last30"].append((ix[k], 1 if mv > 0 else -1))
        prev_hl = (max(b[i]["h"] for i in ix), min(b[i]["l"] for i in ix))
    return S


def clock(b, cost):
    """Same half-hour every day: learn each slot's direction on TRAIN, trade it in TEST. Returns (train, test) lists."""
    slots = {}
    for i in range(len(b) - 30):
        x = b[i]
        if not x["busy"] or x["uk"].minute % 30 or not b[i + 29]["busy"]:
            continue
        if (b[i + 29]["t"] - x["t"]).total_seconds() > 30 * 60:
            continue
        r = (b[i + 29]["c"] - x["o"]) / x["o"] * 1e4
        slots.setdefault(x["uk"].strftime("%H:%M"), []).append((x["t"], r))
    best = None
    for k, xs in slots.items():
        tr = [r for t, r in xs if t < SPLIT]
        if len(tr) < MIN_TRADES:
            continue
        side = 1 if stats.mean(tr) > 0 else -1
        tt = L.tstat([side * r - cost for r in tr])
        if not best or tt > best[0]:
            best = (tt, k, side)
    if not best:
        return None
    _, k, side = best
    xs = slots[k]
    return ("clock %s %s" % (k, "BUY" if side > 0 else "SELL"),
            [(t, side * r - cost) for t, r in xs if t < SPLIT], [(t, side * r - cost) for t, r in xs if t >= SPLIT])


def search(b, h0, h1, cost, us=False):
    """Every idea x exit setting. Returns rows: (idea, settings, train results, test results)."""
    prep(b, h0, h1)
    rows = []
    for name, sigs in signals(b, h0, h1, us).items():
        session = name.startswith(("orb", "dayhilo", "intraday"))
        exits = [(0, 600), (0, 60)] if session else [(m, h) for m in (1, 2, 4) for h in (5, 15, 30)]
        if name.startswith("intraday"):
            exits = [(0, 31)]
        for m, h in exits:
            res = run(b, sigs, m, h, cost)
            tr = [r for t, r in res if t < SPLIT]
            te = [r for t, r in res if t >= SPLIT]
            rows.append((name, "to session end" if h == 600 else "target/stop %dx range, max %d min" % (m, h) if m else "hold %d min" % h, tr, te))
    c = clock(b, cost)
    if c:
        rows.append((c[0], "30 min", [r for _, r in c[1]], [r for _, r in c[2]]))
    return rows


def fmt(v):
    if len(v) < 2:
        return "%5d trades" % len(v)
    return "%5d trades avg %+6.2fbp t=%+5.2f" % (len(v), stats.mean(v), L.tstat(v))


def fake_market(n_days=700, seed=11):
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
    lines = []
    p = lines.append
    p("SCALP STRATEGY SEARCH - new scalping ideas on 1-minute prices, AFTER IG's spread. Made %s UTC" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("Fair test: settings chosen on TRAIN (before %s) only, judged on TEST (after). bp = 0.01%% of the price." % SPLIT.date())
    p("t = how sure: over +2 = probably real. A real winner must be positive on TRAIN and then positive with t over 2 on TEST.\n")
    picks = []
    todo = [("FAKE RANDOM PRICES (no pattern exists)", None, 1.0, L.T(8, 0), L.T(16, 30))]
    only = sys.argv[1:]
    todo += [(n, inst, sp, h0, h1) for n, inst, sp, h0, h1 in L.MARKETS if not only or inst in only]
    for name, inst, sp, h0, h1 in todo:
        b = fake_market() if inst is None else L.load(inst)
        if len(b) < 5000:
            p("%s: no data\n" % name)
            continue
        rows = search(b, h0, h1, sp, inst in ("usa500idxusd", "usatechidxusd"))
        del b
        good = [r for r in rows if len(r[2]) >= MIN_TRADES and len(r[3]) >= 30]
        good.sort(key=lambda r: -L.tstat(r[2]))
        n_pos_train = sum(1 for r in good if stats.mean(r[2]) > 0 and L.tstat(r[2]) >= 2)
        n_both = sum(1 for r in good if stats.mean(r[2]) > 0 and L.tstat(r[2]) >= 2 and len(r[3]) > 1 and stats.mean(r[3]) > 0 and L.tstat(r[3]) >= 2)
        p("%s (spread %.2fbp): %d idea/setting combinations tried; %d looked good on TRAIN (t over 2), %d of those held up on TEST (t over 2)"
          % (name, sp, len(good), n_pos_train, n_both))
        p("   best 5 on TRAIN, and what they then did on TEST:")
        for r in good[:5]:
            ok = stats.mean(r[2]) > 0 and len(r[3]) > 1 and stats.mean(r[3]) > 0 and L.tstat(r[3]) >= 2
            p("   %-22s %-36s TRAIN %s | TEST %s%s" % (r[0], r[1], fmt(r[2]), fmt(r[3]), "  <- HELD UP" if ok else ""))
            if inst and ok:
                picks.append((name, r))
        p("")
    p("VERDICT - ideas that won on TRAIN and then again on the unseen TEST data (t over 2), after IG's spread:")
    for name, r in picks:
        p("   %-14s %-22s %-36s TEST %s" % (name, r[0], r[1], fmt(r[3])))
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-search.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
