"""
Check Crabel's stretch breakout on IG's OWN prices (Germany 40, France 40, EU Stocks 50) from the IG DEMO account.
Yahoo's European opening prices can be stale or odd, which can make breakouts look better than they are;
IG's prices are what you would actually trade, and IG's own spread is used as the cost.

Pulls hourly prices within IG's weekly data allowance and keeps them in ig_cache/ (NOT committed: IG's data
is not ours to publish). Run it again in later weeks to collect more history. Only the results are saved.

Rule (UK time, cash session 8:00-16:00): stretch = 10-day average of min(high-open, open-low).
Buy if price reaches open + stretch, sell if it reaches open - stretch. Stop at the other level. Out at 4pm.
"""
import csv
import datetime as dt
import os
import sys
import time
from zoneinfo import ZoneInfo

import bot

LDN = ZoneInfo("Europe/London")
CACHE = os.path.join(bot.HERE, "ig_cache")
MARKETS = [("Germany 40", "IX.D.DAX.DAILY.IP"), ("France 40", "IX.D.CAC.DAILY.IP"), ("EU Stocks 50", "IX.D.STXE.DAILY.IP")]
TARGET_DAYS = 520
MIN_LEFT = 1500  # leave this much of IG's weekly allowance for the trading bots
SLIP_BP = 1.0


def cache_path(epic):
    return os.path.join(CACHE, epic.replace(".", "_") + "_HOUR.csv")


def load(epic):
    p = cache_path(epic)
    if not os.path.exists(p):
        return {}
    out = {}
    with open(p) as f:
        for r in csv.DictReader(f):
            t = dt.datetime.fromisoformat(r["t"])
            out[t] = {"t": t, **{k: float(r[k]) for k in ("o", "h", "l", "c", "spread")}}
    return out


def save(epic, bars):
    os.makedirs(CACHE, exist_ok=True)
    with open(cache_path(epic), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "o", "h", "l", "c", "spread"])
        for t in sorted(bars):
            b = bars[t]
            w.writerow([t.isoformat(), b["o"], b["h"], b["l"], b["c"], b["spread"]])


def fetch(ig, epic, a, z):
    q = {"resolution": "HOUR", "from": a.strftime("%Y-%m-%dT%H:%M:%S"), "to": z.strftime("%Y-%m-%dT%H:%M:%S"),
         "pageSize": 0}
    d = ig.req("GET", "/prices/" + epic, 3, params=q)
    bars = [b for b in (bot.to_bar(p) for p in d.get("prices", [])) if b]
    left = d.get("metadata", {}).get("allowance", {}).get("remainingAllowance")
    return bars, left


def resolve(ig, name, epic):
    for g in (epic, epic.replace(".DAILY.", ".CASH.")):
        try:
            ig.req("GET", "/markets/" + g, 3)
            return g
        except bot.IGError:
            pass
    d = ig.req("GET", "/markets", 1, params={"searchTerm": name})
    for m in d.get("markets", []):
        if m.get("expiry") == "DFB" and m.get("epic", "").startswith("IX."):
            return m["epic"]
    return None


def collect():
    ig = bot.IG(bot.load_login())
    ig.login()
    now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    data, eps = {}, []
    for name, epic in MARKETS:
        e = resolve(ig, name, epic)
        if not e:
            print("  %s: couldn't find it on IG" % name)
            continue
        eps.append((name, e))
        data[e] = load(e)
    left = None
    # 1) bring each market up to date
    for name, e in eps:
        bars = data[e]
        start = max(bars) + dt.timedelta(hours=1) if bars else now - dt.timedelta(days=1)
        if now - start > dt.timedelta(hours=2):
            try:
                new, left = fetch(ig, e, start, now)
                for b in new:
                    bars[b["t"]] = b
            except bot.IGError as ex:
                print("  %s: IG said %s" % (name, str(ex)[:160]))
                if "allowance" in str(ex).lower():
                    break
            time.sleep(1)
    # 2) go back in time ONE DAY at a time (cash hours only: 07:00-16:00 UTC covers 8am-4pm UK in summer and
    #    winter), taking turns between markets, until the allowance runs low. ~10 points per market-day.
    cursor = {}
    for name, e in eps:
        first = min(data[e]) if data[e] else now
        cursor[e] = first.date() - dt.timedelta(days=1)
    done = set()
    while len(done) < len(eps):
        for name, e in eps:
            if e in done:
                continue
            d = cursor[e]
            while d.weekday() >= 5:
                d -= dt.timedelta(days=1)
            if (now.date() - d).days >= TARGET_DAYS:
                done.add(e)
                continue
            if left is not None and left < MIN_LEFT:
                done = {x for _, x in eps}
                break
            a = dt.datetime(d.year, d.month, d.day, 7, tzinfo=dt.timezone.utc)
            try:
                new, left = fetch(ig, e, a, a + dt.timedelta(hours=9))
            except bot.IGError as ex:
                print("  %s: IG said %s" % (name, str(ex)[:160]))
                done = {x for _, x in eps}
                break
            for b in new:
                data[e][b["t"]] = b
            cursor[e] = d - dt.timedelta(days=1)
            time.sleep(2.1)
    for name, e in eps:
        data[e] = {t: b for t, b in data[e].items() if b}
        save(e, data[e])
        if data[e]:
            print("  %-13s %s: %d hourly bars, %s to %s" % (name, e, len(data[e]), min(data[e]).date(), max(data[e]).date()))
    print("  IG price-data allowance left this week: %s" % left)
    return [(n, data[e]) for n, e in eps]


def sessions(bars):
    days = {}
    for t, b in bars.items():
        lt = t.astimezone(LDN)
        if lt.weekday() < 5 and 8 <= lt.hour <= 15:
            days.setdefault(lt.date(), {})[lt.hour] = b
    return [(d, [days[d][h] for h in sorted(days[d])]) for d in sorted(days) if len(days[d]) >= 7 and 8 in days[d] and 15 in days[d]]


def crabel(ss, filt="all"):
    out = []
    for i in range(10, len(ss)):
        d, bs = ss[i]
        prev = [x[1] for x in ss[i - 10:i]]
        o = bs[0]["o"]
        st = sum(min(max(b["h"] for b in p) - p[0]["o"], p[0]["o"] - min(b["l"] for b in p)) for p in prev) / 10
        if st <= 0:
            continue
        rng = [max(b["h"] for b in p) - min(b["l"] for b in p) for p in prev[-7:]]
        p1, p2 = prev[-1], prev[-2]
        if filt == "nr7" and rng[-1] != min(rng):
            continue
        if filt == "inside" and not (max(b["h"] for b in p1) <= max(b["h"] for b in p2) and min(b["l"] for b in p1) >= min(b["l"] for b in p2)):
            continue
        up, dn = o + st, o - st
        pos = entry = None
        res = None
        for b in bs:
            if pos is None:
                hu, hd = b["h"] >= up, b["l"] <= dn
                if hu and hd:
                    res, cost_px = -(up - dn), b["spread"]
                    break
                if hu or hd:
                    pos, entry, cost_px = (1, up, b["spread"]) if hu else (-1, dn, b["spread"])
                    # same bar: did it also reach the stop? (other level already excluded) -> continue to later bars
                    continue
            else:
                if (pos == 1 and b["l"] <= dn) or (pos == -1 and b["h"] >= up):
                    res = -(up - dn)
                    break
        if res is None and pos is not None:
            res = (bs[-1]["c"] - entry) * pos
        if res is None:
            continue
        out.append((d, res / o * 1e4 - cost_px / o * 1e4 - SLIP_BP, cost_px / o * 1e4))
    return out


def report(markets):
    print("\n=== Crabel stretch breakout on IG's own prices (bp per trade AFTER IG's real spread + %.1fbp slippage) ===" % SLIP_BP)
    print("  %-32s %6s %5s %8s %6s %7s %10s" % ("Market / version", "Trades", "Win%", "bp", "t", "Halves", "IG spread"))
    pooled = {}
    for name, bars in markets:
        ss = sessions(bars)
        if len(ss) < 30:
            print("  %-32s not enough data yet (%d days)" % (name, len(ss)))
            continue
        for filt, lab in (("all", "every day"), ("nr7", "after NR7"), ("inside", "after inside day")):
            tr = crabel(ss, filt)
            pooled.setdefault(lab, []).extend(tr)
            line("%s, %s" % (name, lab), tr)
    print()
    for lab, tr in pooled.items():
        line("ALL 3 MARKETS, %s" % lab, tr)
    print("\n  Yahoo's European funds showed about +5bp a trade (t=5.4) for 'every day'. If IG's prices show a similar")
    print("  profit, the edge is real and tradable on IG. If not, it was a data quirk.")


def line(label, tr):
    if len(tr) < 2:
        print("  %-32s %6d" % (label, len(tr)))
        return
    xs = [x[1] for x in tr]
    n = len(xs)
    m = sum(xs) / n
    sd = (sum((v - m) ** 2 for v in xs) / (n - 1)) ** 0.5
    t = m / sd * n ** 0.5 if sd else 0
    ds = sorted(x[0] for x in tr)
    mid = ds[0] + (ds[-1] - ds[0]) / 2
    ok = sum(x[1] for x in tr if x[0] < mid) > 0 and sum(x[1] for x in tr if x[0] >= mid) > 0
    sp = sum(x[2] for x in tr) / n
    print("  %-32s %6d %4.0f%% %+8.2f %6.2f %7s %8.2fbp" % (label, n, sum(1 for v in xs if v > 0) / n * 100, m, t, "YES" if ok else "no", sp))


if __name__ == "__main__":
    try:
        mk = collect()
    except bot.IGError as e:
        print("IG problem:", e)
        sys.exit(1)
    report(mk)
