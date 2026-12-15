"""
CROSS-MARKET, VWAP-SNAP AND QUIET-SESSION SCALPS - the user's list, on 3 years of 1-minute prices, after IG's
spread. TRAIN before the split, judged on the unseen TEST period. Places no trades. Writes results/scalp-cross.txt

  lead-lag     : a big 1-minute move in a LEAD market (e.g. US Tech 100) that the FOLLOW market (e.g. US 500,
                 Germany 40) has not yet matched -> trade the follow market in the lead's direction for 1/3/5 min
  vwap snap    : trend day (price on one side of the session VWAP for the first hour), price pulls back to VWAP,
                 then a volume-spike bar (2x the 20-bar average) closes back in the trend direction -> enter;
                 stop beyond the pullback bar, target 2R or the session close
  quiet session: Asian night (00:00-06:00 UK): fade a 1-minute bar that leaves the last 30-minute range, hold 5/15 min,
                 at night spreads
"""
import datetime as dt
import glob
import os
import statistics as stats

import scalp_long_test as L
import scalp_research as R

SPLIT = dt.datetime(2025, 7, 1, tzinfo=dt.timezone.utc)
SPREAD = {"usa500idxusd": 0.71, "usatechidxusd": 0.46, "deuidxeur": 0.59, "fraidxeur": 1.46, "gbridxgbp": 0.93,
          "eurusd": 0.65, "gbpusd": 0.90, "usdjpy": 0.70, "ausidxaud": 1.2, "jpnidxjpy": 1.8}
NIGHT = {"usdjpy": 1.0, "ausidxaud": 1.2, "jpnidxjpy": 1.8, "eurusd": 1.2}
NAMES = {"usa500idxusd": "US 500", "usatechidxusd": "US Tech 100", "deuidxeur": "Germany 40", "fraidxeur": "France 40",
         "gbridxgbp": "FTSE 100", "eurusd": "EUR/USD", "gbpusd": "GBP/USD", "usdjpy": "USD/JPY",
         "ausidxaud": "Australia 200", "jpnidxjpy": "Japan 225"}
# lead, follow, UK hours when both are busy
PAIRS = [("usatechidxusd", "usa500idxusd", (14, 30), (21, 0)), ("usa500idxusd", "usatechidxusd", (14, 30), (21, 0)),
         ("usa500idxusd", "deuidxeur", (14, 30), (16, 30)), ("usatechidxusd", "deuidxeur", (14, 30), (16, 30)),
         ("usa500idxusd", "fraidxeur", (14, 30), (16, 30)), ("usa500idxusd", "gbridxgbp", (14, 30), (16, 30)),
         ("deuidxeur", "fraidxeur", (8, 0), (16, 30)), ("deuidxeur", "gbridxgbp", (8, 0), (16, 30)),
         ("fraidxeur", "deuidxeur", (8, 0), (16, 30)), ("eurusd", "gbpusd", (8, 0), (17, 0)),
         ("gbpusd", "eurusd", (8, 0), (17, 0)), ("usa500idxusd", "usdjpy", (14, 30), (21, 0)),
         ("jpnidxjpy", "usdjpy", (0, 0), (6, 0)), ("usdjpy", "jpnidxjpy", (0, 0), (6, 0))]
SESS = {"usa500idxusd": ((14, 30), (20, 59)), "usatechidxusd": ((14, 30), (20, 59)), "deuidxeur": ((8, 0), (16, 29)),
        "fraidxeur": ((8, 0), (16, 29)), "gbridxgbp": ((8, 0), (16, 29))}
US = {"usa500idxusd", "usatechidxusd"}


def load_v(inst):
    """Like L.load, plus volume (v) if the CSV has it."""
    out = []
    for path in sorted(glob.glob(os.path.join(L.DATA, inst + "*.csv"))):
        with open(path) as f:
            head = f.readline().strip().split(",")
            ix = {k: head.index(k) for k in ("timestamp", "open", "high", "low", "close")}
            iv = head.index("volume") if "volume" in head else None
            for line in f:
                p = line.rstrip().split(",")
                try:
                    o, h, l, c = (float(p[ix[k]]) for k in ("open", "high", "low", "close"))
                    t = dt.datetime.fromtimestamp(int(float(p[ix["timestamp"]])) / 1000, dt.timezone.utc)
                    v = float(p[iv]) if iv is not None else 0.0
                except (ValueError, IndexError):
                    continue
                if h > 0:
                    out.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v})
    out.sort(key=lambda x: x["t"])
    ded, last = [], None
    for x in out:
        if x["t"] != last:
            x["uk"] = x["t"].astimezone(L.LDN)
            ded.append(x)
            last = x["t"]
    return ded


def bp(a, b, side):
    return (b - a) * side / a * 1e4


def in_uk(x, h0, h1):
    m = x["uk"].hour * 60 + x["uk"].minute
    return h0[0] * 60 + h0[1] <= m < h1[0] * 60 + h1[1]


def us_hours(x):  # US cash session in New York time, so DST gaps do not matter
    ny = x["t"].astimezone(R.NY) if hasattr(R, "NY") else x["uk"]
    m = ny.hour * 60 + ny.minute
    return 9 * 60 + 35 <= m < 15 * 60 + 55


def lead_lag(lead, fol, h0, h1, cost, uslead):
    """Big lead minute (over 3x its recent average absolute move) that follow has not matched (under 1/3, in
    bp terms, relative to its own scale) -> follow in the lead direction from the next minute's open."""
    fi = {x["t"]: i for i, x in enumerate(fol)}
    res = {("%dm" % H): [] for H in (1, 3, 5)}
    avg_l = avg_f = None
    last_t = None
    for i in range(1, len(lead)):
        x = lead[i]
        j = fi.get(x["t"])
        if j is None or j < 1 or j + 6 >= len(fol):
            continue
        rl = bp(x["o"], x["c"], 1)
        rf = bp(fol[j]["o"], fol[j]["c"], 1)
        avg_l = abs(rl) if avg_l is None else avg_l * 0.97 + abs(rl) * 0.03
        avg_f = abs(rf) if avg_f is None else avg_f * 0.97 + abs(rf) * 0.03
        ok = us_hours(x) if uslead else in_uk(x, h0, h1)
        if not ok or avg_l <= 0 or avg_f <= 0:
            continue
        if abs(rl) < 3 * avg_l or abs(rl) < 2:
            continue
        side = 1 if rl > 0 else -1
        if rf * side / avg_f >= abs(rl) / avg_l / 3:  # follow already moved
            continue
        if last_t and (x["t"] - last_t).total_seconds() < 300:
            continue
        if (fol[j + 5]["t"] - fol[j + 1]["t"]).total_seconds() > 300:
            continue
        last_t = x["t"]
        for H in (1, 3, 5):
            res["%dm" % H].append((x["t"], bp(fol[j + 1]["o"], fol[j + H]["c"], side) - cost))
    return res


def vwap_snap(b, cost, inst):
    (h0, h1) = SESS[inst]
    tz = R.NY if (inst in US and hasattr(R, "NY")) else L.LDN
    if inst in US and hasattr(R, "NY"):
        h0, h1 = (9, 30), (15, 59)
    res = {"vwap snap, target 2R": [], "vwap snap, hold to close": []}
    day, start = None, None
    pv = vv = 0.0
    trend = 0
    done = False
    vols = []
    for i, x in enumerate(b):
        lt = x["t"].astimezone(tz)
        m = lt.hour * 60 + lt.minute
        if lt.date() != day:
            day, start, pv, vv, trend, done, vols = lt.date(), None, 0.0, 0.0, 0, False, []
        if not (h0[0] * 60 + h0[1] <= m <= h1[0] * 60 + h1[1]):
            continue
        if start is None:
            start = i
        w = x["v"] if x["v"] > 0 else 1.0
        tp = (x["h"] + x["l"] + x["c"]) / 3
        pv += tp * w
        vv += w
        vw = pv / vv
        vols.append(x["v"])
        k = i - start
        if k == 60:  # trend = the whole first hour closed on one side of VWAP
            seg = b[start:i + 1]
            above = sum(1 for y in seg[-30:] if y["c"] > vw)
            trend = 1 if above >= 27 else -1 if above <= 3 else 0
        if k <= 60 or not trend or done or len(vols) < 21:
            continue
        end = start + (h1[0] * 60 + h1[1] - h0[0] * 60 - h0[1])
        if i + 2 >= min(end, len(b)):
            continue
        touched = (x["l"] <= vw) if trend > 0 else (x["h"] >= vw)
        avgv = sum(vols[-21:-1]) / 20
        spike = x["v"] > 2 * avgv if avgv > 0 else (abs(x["c"] - x["o"]) > 0)
        back = (x["c"] > vw and x["c"] > x["o"]) if trend > 0 else (x["c"] < vw and x["c"] < x["o"])
        if touched and spike and back:
            done = True
            e = b[i + 1]["o"]
            stop = (x["l"] if trend > 0 else x["h"]) - trend * e * 0.5e-4
            risk = (e - stop) * trend
            if risk <= 0:
                continue
            last = min(end, len(b) - 1)
            res["vwap snap, target 2R"].append((x["t"], R.exit_path(b, i + 1, trend, stop, e + trend * 2 * risk, last) - cost))
            res["vwap snap, hold to close"].append((x["t"], R.exit_path(b, i + 1, trend, stop, None, last) - cost))
    return res


def quiet_fade(b, cost):
    res = {"night fade, out after 5m": [], "night fade, out after 15m": []}
    last = None
    for i in range(30, len(b) - 16):
        x = b[i]
        if not in_uk(x, (0, 0), (6, 0)) or x["t"].weekday() >= 5:
            continue
        if (x["t"] - b[i - 30]["t"]).total_seconds() > 1860 or (b[i + 15]["t"] - x["t"]).total_seconds() > 960:
            continue
        hi = max(y["h"] for y in b[i - 30:i])
        lo = min(y["l"] for y in b[i - 30:i])
        side = -1 if x["c"] > hi else 1 if x["c"] < lo else 0
        if not side or (last and (x["t"] - last).total_seconds() < 900):
            continue
        last = x["t"]
        res["night fade, out after 5m"].append((x["t"], bp(b[i + 1]["o"], b[i + 5]["c"], side) - cost))
        res["night fade, out after 15m"].append((x["t"], bp(b[i + 1]["o"], b[i + 15]["c"], side) - cost))
    return res


def judge(name, res, p, picks):
    rows = []
    for k, xs in res.items():
        tr = [r for t, r in xs if t < SPLIT]
        te = [r for t, r in xs if t >= SPLIT]
        if len(tr) >= 20 and len(te) >= 10:
            rows.append((k, tr, te))
    rows.sort(key=lambda r: -L.tstat(r[1]))
    p(name)
    for k, tr, te in rows:
        ok = stats.mean(tr) > 0 and stats.mean(te) > 0 and L.tstat(te) >= 2 and len(te) >= 20
        p("   %-40s TRAIN %s | TEST %s%s" % (k, R.fmt(tr), R.fmt(te), "  <- HELD UP" if ok else ""))
        if ok:
            picks.append((name, k, R.fmt(te)))
    if not rows:
        p("   (too few trades)")
    p("")


def fake_pair(n_days=400, seed=5):
    """Two random walks sharing a common part, minute-aligned. No lead-lag exists."""
    import random
    rnd = random.Random(seed)
    t = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)
    a, c, A, C = 10000.0, 20000.0, [], []
    for _ in range(n_days * 1440):
        if t.weekday() < 5:
            com = rnd.gauss(0, 1)
            oa, oc = a, c
            a *= 1 + (com + 0.5 * rnd.gauss(0, 1)) * 1e-4
            c *= 1 + (com + 0.5 * rnd.gauss(0, 1)) * 1e-4
            uk = t.astimezone(L.LDN)
            v = rnd.uniform(50, 150)
            A.append({"t": t, "uk": uk, "o": oa, "h": max(oa, a), "l": min(oa, a), "c": a, "v": v})
            C.append({"t": t, "uk": uk, "o": oc, "h": max(oc, c), "l": min(oc, c), "c": c, "v": v})
        t += dt.timedelta(minutes=1)
    return A, C


def main():
    lines, picks = [], []
    p = lines.append
    p("CROSS-MARKET / VWAP SNAP / QUIET SESSION - 3 years of 1-minute prices, AFTER IG's spread. Made %s UTC"
      % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("TRAIN before %s, TEST after (unseen). A winner must be positive on TRAIN and positive with t over 2 on TEST.\n" % SPLIT.date())
    A, C = fake_pair(600)
    fr = {("lead-lag " + k): v for k, v in lead_lag(A, C, (8, 0), (16, 30), 1.0, False).items()}
    fr.update(quiet_fade(A, 1.0))
    judge("FAKE RANDOM PRICES (no pattern; cost 1bp - must show about -1)", fr, p, [])
    del A, C
    keys = sorted({k for pr in PAIRS for k in pr[:2]} | set(SESS) | set(NIGHT))
    data = {k: load_v(k) for k in keys}
    for k in keys:
        b = data[k]
        p("data %-14s %8d bars, volume %s" % (NAMES[k], len(b), "yes" if b and any(x["v"] > 0 for x in b[:5000]) else "NO"))
    p("")
    p("--- LEAD-LAG: the lead market jumps, the follow market has not yet; trade the follow market")
    for ld, fl, h0, h1 in PAIRS:
        if len(data[ld]) < 5000 or len(data[fl]) < 5000:
            continue
        res = lead_lag(data[ld], data[fl], h0, h1, SPREAD[fl], ld in US and fl in US)
        judge("%s leads -> trade %s (spread %.2fbp)" % (NAMES[ld], NAMES[fl], SPREAD[fl]),
              {"hold " + k: v for k, v in res.items()}, p, picks)
    p("--- VWAP SNAP: trend day, pullback to VWAP, volume spike back in the trend")
    for k in SESS:
        if len(data[k]) > 5000:
            judge("%s (spread %.2fbp)" % (NAMES[k], SPREAD[k]), vwap_snap(data[k], SPREAD[k], k), p, picks)
    p("--- QUIET SESSION: Asian night 00:00-06:00 UK, fade a break of the last 30 minutes")
    for k, c in NIGHT.items():
        if len(data[k]) > 5000:
            judge("%s (night spread %.2fbp)" % (NAMES[k], c), quiet_fade(data[k], c), p, picks)
    p("VERDICT - won on TRAIN and again on the unseen TEST period (t over 2, 20+ test trades), after IG's spread:")
    for w in picks:
        p("   %-50s %-30s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-cross.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
