"""
GOTOBI DEEP CHECK - is the USD/JPY "sell after the Tokyo 9:55 fix on gotobi days" edge real?
Up to 9 years of 1-minute prices, after IG's spread. Places no trades. Writes results/scalp-gotobi.txt

Checks:
  1. control      : the same sell on NORMAL days (if it also wins, the edge is the hour, not the date)
  2. date rules   : plain 5/10/15/20/25/30+month end vs the Japanese business-day rule (a gotobi on a
                    weekend or holiday moves to the business day before)
  3. timing       : entry 9:55 / 9:56 / 10:00, exit 10:15 / 10:30 / 11:00 / 12:00 Tokyo
  4. cost         : IG's day spread, and wider night spreads (Tokyo 9:55 is 00:55 UK)
  5. each year    : does it win most years, or only in one lucky stretch?
  6. other yen    : EUR/JPY, GBP/JPY, AUD/JPY (same dollar flow should push the yen crosses)
  7. risk         : worst trade, worst run of losses, what a stop would do
"""
import calendar
import datetime as dt
import os
import statistics as stats
from zoneinfo import ZoneInfo

import scalp_long_test as L

TOKYO = ZoneInfo("Asia/Tokyo")
SPLIT = dt.datetime(2023, 1, 1, tzinfo=dt.timezone.utc)
PAIRS = {"usdjpy": ("USD/JPY", 0.70), "eurjpy": ("EUR/JPY", 0.95), "gbpjpy": ("GBP/JPY", 1.30), "audjpy": ("AUD/JPY", 1.10)}
try:
    import holidays
    JP = holidays.Japan(years=range(2015, 2028))
except Exception:  # still runs, weekends only
    JP = {}


def bp(a, b, side):
    return (b - a) * side / a * 1e4


def tstat(v):
    if len(v) < 3:
        return 0.0
    s = stats.stdev(v)
    return stats.mean(v) / (s / len(v) ** 0.5) if s else 0.0


def fmt(v):
    if len(v) < 2:
        return "%4d trades" % len(v)
    win = sum(1 for x in v if x > 0) / len(v) * 100
    return "%4d trades avg %+6.2fbp t=%+5.2f win %3.0f%%" % (len(v), stats.mean(v), tstat(v), win)


def days(b):
    out = {}
    for i, x in enumerate(b):
        lt = x["t"].astimezone(TOKYO)
        out.setdefault(lt.date(), {})[(lt.hour, lt.minute)] = i
    return out


def biz(d):
    return d.weekday() < 5 and d not in JP


def gotobi_plain(d):
    return d.day % 5 == 0 or d.day == calendar.monthrange(d.year, d.month)[1]


def gotobi_biz(d):
    """Japanese rule: the 5th/10th/.../month end; if that is not a business day, the business day before."""
    if not biz(d):
        return False
    if gotobi_plain(d):
        return True
    n = d + dt.timedelta(days=1)  # is d the last business day before a non-business gotobi?
    while not biz(n):
        if gotobi_plain(n):
            return True
        n += dt.timedelta(days=1)
    return False


def trades(b, which, ent=(9, 55), ext=(11, 0), cost=0.7):
    out = []
    for d, mi in days(b).items():
        if not biz(d):
            continue
        g = gotobi_biz(d) if which in ("gotobi", "control") else gotobi_plain(d)
        if (which == "control") == g:
            continue
        a, z = mi.get(ent), mi.get(ext)
        if a is None or z is None or z <= a:
            continue
        out.append((b[a]["t"], bp(b[a]["o"], b[z - 1]["c"], -1) - cost, a, z))
    return out


def mae(b, tr):
    """Worst move against a short, in bp, during the hold."""
    return [bp(b[a]["o"], max(x["h"] for x in b[a:z]), 1) for _, _, a, z in tr]


def with_stop(b, tr, stop_bp, cost):
    out = []
    for t, r, a, z in tr:
        e = b[a]["o"]
        lvl = e * (1 + stop_bp / 1e4)
        hit = any(x["h"] >= lvl for x in b[a:z])
        out.append(-stop_bp - cost if hit else r)
    return out


def split(xs):
    return [r for t, r, *_ in xs if t < SPLIT], [r for t, r, *_ in xs if t >= SPLIT]


def row(p, name, xs):
    tr, te = split(xs)
    p("   %-46s ALL %s | BEFORE 2023 %s | 2023 ON %s" % (name, fmt([r for _, r, *_ in xs]), fmt(tr), fmt(te)))


def worst_run(v):
    run = worst = 0.0
    for x in v:
        run = min(0.0, run + x)
        worst = min(worst, run)
    return worst


def fake(n_days=3000, seed=11):
    import random
    rnd = random.Random(seed)
    t = dt.datetime(2018, 1, 1, tzinfo=dt.timezone.utc)
    p, out = 150.0, []
    for _ in range(n_days * 1440):
        if t.weekday() < 5:
            o = p
            p = p * (1 + rnd.gauss(0, 0.00012))
            out.append({"t": t, "o": o, "h": max(o, p), "l": min(o, p), "c": p})
        t += dt.timedelta(minutes=1)
    return out


def main():
    lines = []
    p = lines.append
    p("GOTOBI DEEP CHECK - sell USD/JPY after the 9:55 Tokyo fix (00:55 UK) on gotobi days. After IG's spread.")
    p("Made %s UTC. Japanese holidays known: %s\n" % (dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"), "yes" if JP else "NO"))

    fk = fake(1500)
    p("0. FAKE RANDOM PRICES (no pattern; must show about -cost)")
    row(p, "gotobi sell 9:55-11:00, cost 0.7", trades(fk, "gotobi"))
    row(p, "control sell 9:55-11:00, cost 0.7", trades(fk, "control"))
    p("")
    del fk

    for k, (nm, sp) in PAIRS.items():
        b = L.load(k)
        if len(b) < 5000:
            p("%s: no data\n" % nm)
            continue
        p("=" * 100)
        p("%s  (%s to %s, IG day spread %.2fbp)" % (nm, b[0]["t"].date(), b[-1]["t"].date(), sp))
        base = trades(b, "gotobi", cost=sp)
        p("1. THE IDEA vs NORMAL DAYS (sell 9:55-11:00 Tokyo)")
        row(p, "gotobi days (business-day rule)", base)
        row(p, "gotobi days (plain dates)", trades(b, "plain", cost=sp))
        row(p, "NORMAL days (control)", trades(b, "control", cost=sp))
        row(p, "gotobi, no cost at all", trades(b, "gotobi", cost=0))
        row(p, "NORMAL days, no cost at all", trades(b, "control", cost=0))
        if k != "usdjpy":
            p("")
            continue
        p("2. TIMING (gotobi days)")
        for ent in ((9, 55), (9, 56), (10, 0)):
            for ext in ((10, 15), (10, 30), (11, 0), (12, 0)):
                row(p, "in %02d:%02d out %02d:%02d Tokyo" % (ent + ext), trades(b, "gotobi", ent, ext, sp))
        p("3. COST (in 9:55 out 11:00) - night spreads can be wider than the day spread")
        for c in (0.7, 1.0, 1.5, 2.0):
            row(p, "cost %.1fbp" % c, trades(b, "gotobi", cost=c))
        p("4. EACH YEAR (in 9:55 out 11:00, cost %.2f)" % sp)
        yrs = {}
        for t, r, *_ in base:
            yrs.setdefault(t.year, []).append(r)
        for y in sorted(yrs):
            p("   %d  %s  total %+7.1fbp" % (y, fmt(yrs[y]), sum(yrs[y])))
        p("   years that won: %d of %d" % (sum(1 for v in yrs.values() if sum(v) > 0), len(yrs)))
        p("5. WHICH DATES")
        byday = {}
        for t, r, *_ in base:
            d = t.astimezone(TOKYO).date()
            if not gotobi_plain(d):
                key = "moved day"
            elif d.day == calendar.monthrange(d.year, d.month)[1]:
                key = "month end"
            else:
                key = "%02d" % d.day
            byday.setdefault(key, []).append(r)
        for key in sorted(byday):
            p("   %-10s %s" % (key, fmt(byday[key])))
        p("6. RISK (in 9:55 out 11:00)")
        v = [r for _, r, *_ in base]
        m = sorted(mae(b, base))
        p("   worst trade %+.1fbp, best %+.1fbp, worst losing run %+.1fbp" % (min(v), max(v), worst_run(v)))
        p("   move against us during the hold: median %.1fbp, 90%% %.1fbp, worst %.1fbp"
          % (m[len(m) // 2], m[int(len(m) * 0.9)], m[-1]))
        for s in (10, 15, 20, 30):
            sv = with_stop(b, base, s, sp)
            p("   stop %2dbp: %s" % (s, fmt(sv)))
        p("")
    p("1bp on USD/JPY at 155 = about 1.55 pips. A pip at £1 a point = £1.")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-gotobi.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
