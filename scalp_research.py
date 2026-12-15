"""
SCALP RESEARCH ROUND 2 - scalping ideas with published evidence or a structural reason, on 3 years of 1-minute
prices, after IG's spread. Settings chosen on TRAIN (before the split), judged on the unseen TEST period.
Places no trades. Writes results/scalp-research.txt

  news minute   : at 8:30am / 10:00am New York (US data releases), follow (or fade) the first 1-2 minutes' jump
  orb5 US       : first 5-minute bar after the US open sets the direction; stop at its other end; out at a target
                  of R x the risk, or at the US close (Zarattini & Aziz 2023)
  orb5 EU       : the same on the European 8:00 UK open
  fix 4pm       : London 4pm currency fix - follow the 3:30-3:55pm move into the fix, or fade it 4:00-4:30pm
  US last 30    : overnight + first 30 minutes' move predicts the last 30 minutes (Gao, Han, Li & Zhou 2018)
  runner        : the live 1-min momentum entry, but stop small and target big (winners run)
  busy-only     : the live 1-min momentum entry, only when the market's 1-minute range is huge vs the spread
"""
import datetime as dt
import os
import random
import statistics as stats
import sys
from zoneinfo import ZoneInfo

import scalp_long_test as L

NY = ZoneInfo("America/New_York")
SPLIT = dt.datetime(2025, 7, 1, tzinfo=dt.timezone.utc)
US = {"usa500idxusd", "usatechidxusd"}
FX = {"eurusd", "gbpusd"}
EU = {"deuidxeur", "fraidxeur", "gbridxgbp"}


def bp(a, b, side):
    return (b - a) * side / a * 1e4


def by_day_minute(b, tz):
    """{date: {(h, m): index}} on a given clock."""
    out = {}
    for i, x in enumerate(b):
        lt = x["t"].astimezone(tz)
        x.setdefault("_lt", {})[str(tz)] = lt
        out.setdefault(lt.date(), {})[(lt.hour, lt.minute)] = i
    return out


def exit_path(b, i, side, stop, target, last_i):
    """From bar i's open to last_i's close: stop/target levels (price). Stop counted first if both in one bar."""
    e = b[i]["o"]
    for j in range(i, last_i + 1):
        x = b[j]
        if stop is not None and ((x["l"] <= stop) if side > 0 else (x["h"] >= stop)):
            return bp(e, stop, side)
        if target is not None and ((x["h"] >= target) if side > 0 else (x["l"] <= target)):
            return bp(e, target, side)
    return bp(e, b[last_i]["c"], side)


def news(b, cost, inst):
    """8:30 and 10:00 New York. Signal = move of the first k minutes after the release; enter after, hold H."""
    res = {}
    days = by_day_minute(b, NY)
    for (hh, mm) in ((8, 30), (10, 0)):
        for k in (1, 2):
            for H in (5, 15, 30):
                for mode in ("follow", "fade"):
                    xs = []
                    for d, mi in days.items():
                        if d.weekday() >= 5:
                            continue
                        i0 = mi.get((hh, mm))
                        ik = mi.get((hh, mm + k) if mm + k < 60 else (hh + 1, mm + k - 60))
                        if i0 is None or ik is None or ik - i0 != k:
                            continue
                        mv = b[ik - 1]["c"] - b[i0]["o"]
                        if not mv or ik + H >= len(b):
                            continue
                        side = (1 if mv > 0 else -1) * (1 if mode == "follow" else -1)
                        if (b[ik + H - 1]["t"] - b[ik]["t"]).total_seconds() > H * 60 + 120:
                            continue
                        # news spreads are wider: charge double IG's normal spread
                        xs.append((b[ik]["t"], exit_path(b, ik, side, None, None, ik + H - 1) - 2 * cost))
                    res["news %02d:%02d first %dm %s, hold %dm" % (hh, mm, k, mode, H)] = xs
    return res


def orb5(b, cost, tz, open_hm, close_hm):
    res = {}
    days = by_day_minute(b, tz)
    for R in (None, 2, 5, 10):
        xs = []
        for d, mi in days.items():
            if d.weekday() >= 5:
                continue
            i0 = mi.get(open_hm)
            i5 = mi.get((open_hm[0], open_hm[1] + 5))
            ic = mi.get(close_hm)
            if i0 is None or i5 is None or ic is None or i5 - i0 != 5 or ic <= i5:
                continue
            o, c = b[i0]["o"], b[i5 - 1]["c"]
            hi, lo = max(x["h"] for x in b[i0:i5]), min(x["l"] for x in b[i0:i5])
            if c == o:
                continue
            side = 1 if c > o else -1
            e = b[i5]["o"]
            stop = lo if side > 0 else hi
            risk = abs(e - stop)
            if risk <= 0:
                continue
            tgt = None if R is None else e + side * R * risk
            xs.append((b[i5]["t"], exit_path(b, i5, side, stop, tgt, ic - 1) - cost))
        res["orb5 stop at bar end, %s" % ("hold to close" if R is None else "target %dR" % R)] = xs
    return res


def fix4(b, cost):
    res = {"fix: follow 15:30-15:55 move, 15:55-16:00": [], "fix: fade 15:30-16:00 move, 16:00-16:30": [],
           "fix: fade 15:30-16:00 move, 16:00-16:15": []}
    days = by_day_minute(b, L.LDN)
    for d, mi in days.items():
        if d.weekday() >= 5:
            continue
        a, p55, f, f15, f30 = (mi.get(k) for k in ((15, 30), (15, 55), (16, 0), (16, 15), (16, 30)))
        if None in (a, p55, f, f15, f30):
            continue
        mv1 = b[p55 - 1]["c"] - b[a]["o"]
        mv2 = b[f - 1]["c"] - b[a]["o"]
        if mv1:
            s = 1 if mv1 > 0 else -1
            res["fix: follow 15:30-15:55 move, 15:55-16:00"].append((b[p55]["t"], bp(b[p55]["o"], b[f - 1]["c"], s) - cost))
        if mv2:
            s = -1 if mv2 > 0 else 1
            res["fix: fade 15:30-16:00 move, 16:00-16:30"].append((b[f]["t"], bp(b[f]["o"], b[f30 - 1]["c"], s) - cost))
            res["fix: fade 15:30-16:00 move, 16:00-16:15"].append((b[f]["t"], bp(b[f]["o"], b[f15 - 1]["c"], s) - cost))
    return res


def last30(b, cost):
    """Signal = previous day's 16:00 NY close -> today's 10:00 NY. Trade 15:30 -> 16:00 NY."""
    res = {"US last 30: overnight + first 30 min": [], "US last 30: 12:00-15:30 move": []}
    days = by_day_minute(b, NY)
    prev_close = None
    for d in sorted(days):
        mi = days[d]
        c16, i10, i12, i1530 = mi.get((15, 59)), mi.get((10, 0)), mi.get((12, 0)), mi.get((15, 30))
        if d.weekday() < 5 and prev_close and i10 and i1530 and c16 and c16 > i1530:
            mv = b[i10 - 1]["c"] - prev_close
            if mv:
                s = 1 if mv > 0 else -1
                res["US last 30: overnight + first 30 min"].append((b[i1530]["t"], bp(b[i1530]["o"], b[c16]["c"], s) - cost))
            if i12:
                mv2 = b[i1530 - 1]["c"] - b[i12]["o"]
                if mv2:
                    s = 1 if mv2 > 0 else -1
                    res["US last 30: 12:00-15:30 move"].append((b[i1530]["t"], bp(b[i1530]["o"], b[c16]["c"], s) - cost))
        if c16:
            prev_close = b[c16]["c"]
    return res


def mom_variants(b, cost, h0, h1):
    """The live 1-min momentum entry with different exits / filters."""
    res = {}
    n = len(b)
    sig = []
    for i in range(22, n - 1):
        if not L.in_hours(b[i]["uk"], h0, h1):
            continue
        w = b[i - 20:i]
        if (b[i]["t"] - w[0]["t"]).total_seconds() > 1800:
            continue
        usual = sum(abs(x["c"] - x["o"]) for x in w) / 20
        rng = sum(x["h"] - x["l"] for x in w) / 20
        mv = b[i]["c"] - b[i]["o"]
        if usual <= 0 or not (1.5 * usual < abs(mv) <= 6 * usual):
            continue
        prev = b[i - 5:i]
        s = 1 if mv > 0 and b[i]["c"] > max(x["h"] for x in prev) else -1 if mv < 0 and b[i]["c"] < min(x["l"] for x in prev) else 0
        if s:
            sig.append((i, s, rng))
    spx = lambda i: b[i]["c"] * cost / 1e4  # noqa: E731
    for stop_m, tgt_m, H in ((1, 4, 15), (1, 6, 30), (0.5, 4, 15), (1, 10, 60)):
        xs, free = [], 0
        for i, s, rng in sig:
            if i < free:
                continue
            e = b[i + 1]["o"]
            st, tg = e - s * stop_m * rng, e + s * tgt_m * rng
            last = min(i + H, n - 1)
            xs.append((b[i]["t"], exit_path(b, i + 1, s, st, tg, last) - cost))
            free = last + 1
        res["runner: stop %.1fx range, target %dx, max %dm" % (stop_m, tgt_m, H)] = xs
    for mult in (8, 15, 25):
        xs, free = [], 0
        for i, s, rng in sig:
            if i < free or rng < mult * spx(i):
                continue
            e = b[i + 1]["o"]
            d = max(2 * rng, 3 * spx(i))
            last = min(i + 3, n - 1)
            xs.append((b[i]["t"], exit_path(b, i + 1, s, e - s * d, e + s * d, last) - cost))
            free = last + 1
        res["busy-only: range over %dx spread (live exits)" % mult] = xs
    return res


def fmt(v):
    if len(v) < 2:
        return "%5d trades" % len(v)
    return "%5d trades avg %+6.2fbp t=%+5.2f" % (len(v), stats.mean(v), L.tstat(v))


def judge(name, res, p, picks):
    rows = []
    for k, xs in res.items():
        tr = [r for t, r in xs if t < SPLIT]
        te = [r for t, r in xs if t >= SPLIT]
        if len(tr) >= 40 and len(te) >= 20:
            rows.append((k, tr, te))
    rows.sort(key=lambda r: -L.tstat(r[1]))
    p("%s: %d ideas/settings" % (name, len(rows)))
    for k, tr, te in rows[:6]:
        ok = stats.mean(tr) > 0 and L.tstat(tr) >= 1.5 and stats.mean(te) > 0 and L.tstat(te) >= 2
        p("   %-52s TRAIN %s | TEST %s%s" % (k, fmt(tr), fmt(te), "  <- HELD UP" if ok else ""))
        if ok:
            picks.append((name, k, fmt(te)))
    p("")


def fake(n_days=900, seed=3):
    rnd = random.Random(seed)
    t = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)
    p, out = 10000.0, []
    for _ in range(n_days * 1440):
        if t.weekday() < 5:
            o = p
            path = [p := p + rnd.gauss(0, 1.0) for _ in range(4)]
            out.append({"t": t, "uk": t.astimezone(L.LDN), "o": o, "h": max([o] + path), "l": min([o] + path), "c": p})
        t += dt.timedelta(minutes=1)
    return out


def all_for(inst, b, sp, h0, h1):
    res = {}
    if inst in US or inst is None:
        res.update(news(b, sp, inst))
        res.update(orb5(b, sp, NY, (9, 30), (15, 59)))
        res.update(last30(b, sp))
    if inst in FX:
        res.update(news(b, sp, inst))
        res.update(fix4(b, sp))
    if inst in EU:
        res.update(orb5(b, sp, L.LDN, (8, 0), (16, 25)))
    res.update(mom_variants(b, sp, h0, h1))
    return res


def main():
    lines, picks = [], []
    p = lines.append
    p("SCALP RESEARCH ROUND 2 - news minutes, 5-minute opening breakouts, the 4pm fix, US last 30 minutes, runners,")
    p("busy-only momentum. 3 years of 1-minute prices, AFTER IG's spread (news trades pay DOUBLE the spread). Made %s UTC"
      % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("Fair test: best settings by TRAIN (before %s); a winner must then be positive with t over 2 on TEST.\n" % SPLIT.date())
    b = fake()
    judge("FAKE RANDOM PRICES (no pattern exists; cost 1bp)", all_for(None, b, 1.0, L.T(8, 0), L.T(21, 0)), p, [])
    del b
    only = sys.argv[1:]
    for name, inst, sp, h0, h1 in L.MARKETS:
        if only and inst not in only:
            continue
        b = L.load(inst)
        if len(b) < 5000:
            p("%s: no data\n" % name)
            continue
        judge("%s (spread %.2fbp)" % (name, sp), all_for(inst, b, sp, h0, h1), p, picks)
        del b
    p("VERDICT - won on TRAIN and again on the unseen TEST period (t over 2), after IG's spread:")
    for w in picks:
        p("   %-14s %-52s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-research.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
