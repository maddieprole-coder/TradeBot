"""
Off-the-wall methods, tested on 30+ years of daily prices (US 500, Nasdaq, Wall St, Russell; Germany as a cross-check).

Most are DAY trades (buy at the open, sell at the close: no overnight funding, cost ~1bp on IG).
  Gaps        : fade big opening gaps (Lou-Polk-Skouras 'tug of war': overnight and daytime fight each other)
  Calendar    : day before a market holiday, options-expiry Friday & week, triple witching, jobs-report Friday,
                quarter-end window dressing, Santa rally, turn of the year, clocks-change Monday (Kamstra)
  Flows       : Monday after a big down Friday, the day after a 2% fall
  Odd         : new moon vs full moon (Dichev-Janes; Yuan-Zheng-Zhu), Friday the 13th
With ~20 ideas tested, about 1 passes t>2 by pure luck. So the bar here is t >= 3.
bp = 0.01%. On a £10,000 position 1bp = £1. This only tests; it never trades.
"""
import datetime as dt
import math

US = [("US 500", "SPY"), ("Nasdaq", "QQQ"), ("Wall St", "DIA"), ("Russell", "IWM")]
DAY_COST, NIGHT_COST = 1.0, 2.8  # bp round trip (night includes funding)
NEW_MOON = dt.datetime(2000, 1, 6, 18, 14)
SYNODIC = 29.530588853


def dl(sym):
    import yfinance as yf
    df = yf.download(sym, period="max", interval="1d", progress=False, auto_adjust=True)
    if df is None or df.empty:
        return []
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    out = []
    for t, r in df.iterrows():
        o, h, l, c = (float(r[k]) for k in ("Open", "High", "Low", "Close"))
        if t.year >= 1994 and o > 0 and c > 0 and not math.isnan(o):
            out.append({"d": t.date(), "o": o, "h": h, "l": l, "c": c})
    # drop rows whose open is just a copy of the previous close (old bad data)
    return [b for i, b in enumerate(out) if i == 0 or abs(b["o"] / out[i - 1]["c"] - 1) > 1e-7]


def moon_age(d):
    x = (dt.datetime(d.year, d.month, d.day, 12) - NEW_MOON).total_seconds() / 86400
    return x % SYNODIC


def third_friday(d):
    first = d.replace(day=1)
    return first + dt.timedelta(days=(4 - first.weekday()) % 7 + 14)


def first_friday(d):
    first = d.replace(day=1)
    return first + dt.timedelta(days=(4 - first.weekday()) % 7)


def nth_sunday(y, m, n):
    first = dt.date(y, m, 1)
    return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def dst_mondays(y):
    if y >= 2007:
        sundays = [nth_sunday(y, 3, 2), nth_sunday(y, 11, 1)]
    else:
        last_oct = max(dt.date(y, 10, d) for d in range(25, 32) if dt.date(y, 10, d).weekday() == 6)
        sundays = [nth_sunday(y, 4, 1), last_oct]
    return {s + dt.timedelta(1) for s in sundays}


def rules(b, i):
    """Yield (test name, direction +1/-1, kind 'day'|'night') for bar i. Day = open->close of bar i,
    night = close of bar i -> open of bar i+1. Only uses information known at entry."""
    x, p = b[i], b[i - 1]
    d = x["d"]
    gap = x["o"] / p["c"] - 1
    nxt = b[i + 1]["d"] if i + 1 < len(b) else None
    yield "Baseline: every day, buy open sell close", 1, "day"
    if gap < -0.005:
        yield "Gap down >0.5%: buy the open", 1, "day"
    if gap > 0.005:
        yield "Gap up >0.5%: sell the open", -1, "day"
    if gap < -0.01:
        yield "Gap down >1%: buy the open", 1, "day"
    if nxt and (nxt - d).days > (3 if d.weekday() == 4 else 1):
        yield "Day before a market holiday", 1, "day"
        yield "Night before a market holiday", 1, "night"
    if d == third_friday(d):
        yield "Options-expiry Friday", 1, "day"
        if d.month in (3, 6, 9, 12):
            yield "Triple witching Friday", 1, "day"
    tf = third_friday(d)
    if 0 <= (tf - d).days <= 4:
        yield "Options-expiry week (Mon-Fri)", 1, "day"
    if 3 <= (d - tf).days <= 9:
        yield "Week after options expiry", 1, "day"
    if d == first_friday(d):
        yield "Jobs-report Friday (first Friday)", 1, "day"
    if d.month in (3, 6, 9, 12) and d.day >= 26:
        yield "Last days of a quarter (window dressing)", 1, "day"
    if (d.month == 12 and d.day >= 24) or (d.month == 1 and d.day <= 3):
        yield "Santa rally (24 Dec - 3 Jan)", 1, "day"
    if d.weekday() == 0 and i >= 2 and p["c"] / b[i - 2]["c"] - 1 < -0.01:
        yield "Monday after a down Friday (>1%)", 1, "day"
    if i >= 2 and p["c"] / b[i - 2]["c"] - 1 < -0.02:
        yield "Day after a 2% fall", 1, "day"
    if d in dst_mondays(d.year):
        yield "Monday after the clocks change", 1, "day"
    age = moon_age(d)
    if age < 3.5 or age > SYNODIC - 3.5:
        yield "New moon (+-3 days)", 1, "day"
        yield "New moon (+-3 days), overnight", 1, "night"
    if abs(age - SYNODIC / 2) < 3.5:
        yield "Full moon (+-3 days)", 1, "day"
        yield "Full moon (+-3 days), overnight", 1, "night"
    if d.day == 13 and d.weekday() == 4:
        yield "Friday the 13th", 1, "day"


def collect(b):
    res = {}
    for i in range(2, len(b) - 1):
        for name, dr, kind in rules(b, i):
            x = b[i]
            if kind == "day":
                g = (x["c"] / x["o"] - 1) * dr * 1e4
                c = DAY_COST
            else:
                g = (b[i + 1]["o"] / x["c"] - 1) * dr * 1e4
                c = NIGHT_COST
            res.setdefault(name, {})[x["d"]] = (g, g - c)
    return res


def stat(xs):
    n = len(xs)
    if n < 2:
        return n, 0.0, 0.0
    m = sum(xs) / n
    sd = (sum((v - m) ** 2 for v in xs) / (n - 1)) ** 0.5
    return n, m, (m / sd * n ** 0.5 if sd else 0.0)


def main():
    print("Downloading daily prices since 1994...")
    per = {}
    for name, sym in US + [("Germany 40", "^GDAXI")]:
        b = dl(sym)
        print("  %-10s %d days" % (name, len(b)))
        if len(b) > 500:
            per[name] = collect(b)
    us = [n for n, _ in US if n in per]
    tests = list(per[us[0]].keys())
    print("\n=== Results. US markets pooled (each date averaged across the 4, so t is not inflated) ===")
    print("  %-44s %6s %5s %5s %8s %8s %6s %6s %9s" % ("Idea", "Days", "/yr", "Win%", "bp gross", "bp after", "t", "Halves", "Germany"))
    passes = []
    years = 0
    for name in tests:
        dates = sorted({d for n in us for d in per[n].get(name, {})})
        if not dates:
            continue
        years = max(years, (dates[-1] - dates[0]).days / 365.25)
        g, a, dd = [], [], []
        for d in dates:
            vals = [per[n][name][d] for n in us if d in per[n].get(name, {})]
            g.append(sum(v[0] for v in vals) / len(vals))
            a.append(sum(v[1] for v in vals) / len(vals))
            dd.append(d)
        n, mg, t = stat(g)
        ma = sum(a) / n
        mid = dd[0] + (dd[-1] - dd[0]) / 2
        h1 = sum(v for d, v in zip(dd, a) if d < mid)
        h2 = sum(v for d, v in zip(dd, a) if d >= mid)
        win = sum(1 for v in a if v > 0) / n
        de = per.get("Germany 40", {}).get(name, {})
        de_m = stat([v[1] for v in de.values()])[1] if de else 0.0
        ok = h1 > 0 and h2 > 0
        print("  %-44s %6d %5.1f %4.0f%% %+8.2f %+8.2f %6.2f %6s %+9.2f" % (
            name, n, n / max(years, 1), win * 100, mg, ma, t, "YES" if ok else "no", de_m))
        if not name.startswith("Baseline") and ma > 0 and ok and t >= 3 and n >= 100:
            passes.append((t, name, ma, n / max(years, 1), de_m))
    print("\n  'bp after' = after IG costs. 'Germany' = same idea on the German market (bp after costs), a check")
    print("  on a market the idea was not designed for (US calendar dates don't always apply there).")
    print("\nVERDICT (needs t >= 3, profit after costs, and both halves)")
    if passes:
        for t, name, ma, py, de in sorted(passes, reverse=True):
            print("  PASS  %-44s %+.2fbp a trade after costs, %.0f a year, t=%.1f, Germany %+.2f" % (name, ma, py, t, de))
    else:
        print("  Nothing passed the strict bar.")


if __name__ == "__main__":
    main()
