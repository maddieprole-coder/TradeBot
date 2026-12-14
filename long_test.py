"""
Long check of the two patterns the deep-corners test found.

  A. Overnight drift: buy at the US close, sell at the next US open. 30+ years of daily prices (SPY from 1993,
     QQQ, DIA, IWM). Shown with and without IG funding: buying after 10pm UK (6pm New York) on IG avoids it.
  B. Last-hour fade: on big trend days, bet AGAINST the day in the last hour. Checked on markets it was NOT
     found on (US futures, Germany, UK) and with different 'big day' sizes, so a pass is not just re-finding noise.

bp = 0.01%. On a £10,000 position 1bp = £1. This only tests; it never trades.
"""
import datetime as dt
import math
from zoneinfo import ZoneInfo

ETFS = [("US 500", "SPY"), ("Nasdaq", "QQQ"), ("Wall St", "DIA"), ("Russell", "IWM")]
NIGHT_COST = 0.00025   # IG out-of-hours spread + slippage, round trip
FUNDING = 0.065 / 365  # per night, if held past 10pm UK
FADE = [("US 500 fut", "ES=F", ZoneInfo("America/New_York"), 15, 0.0001),
        ("Nasdaq fut", "NQ=F", ZoneInfo("America/New_York"), 15, 0.0001),
        ("Russell fut", "RTY=F", ZoneInfo("America/New_York"), 15, 0.00015),
        ("Germany 40", "^GDAXI", ZoneInfo("Europe/Berlin"), 16, 0.0001),
        ("FTSE 100", "^FTSE", ZoneInfo("Europe/London"), 15, 0.00015)]


def dl(sym, **kw):
    import yfinance as yf
    df = yf.download(sym, progress=False, auto_adjust=True, **kw)
    if df is None or df.empty:
        return None
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    return df


def summary(label, xs, mid=None, per_year=None):
    n = len(xs)
    if n < 2:
        print("  %-48s %6d" % (label, n))
        return None
    v = [x[1] for x in xs]
    m = sum(v) / n
    sd = (sum((x - m) ** 2 for x in v) / (n - 1)) ** 0.5
    t = m / sd * n ** 0.5 if sd else 0
    win = sum(1 for x in v if x > 0) / n
    halves = ""
    if mid:
        h1 = sum(x[1] for x in xs if x[0] < mid)
        h2 = sum(x[1] for x in xs if x[0] >= mid)
        halves = "YES" if h1 > 0 and h2 > 0 else "no"
    print("  %-48s %6d %5.0f%% %+8.2f %6.2f %6s" % (label, n, win * 100, m, t, halves))
    return m, t


def overnight():
    print("\n=== A. OVERNIGHT DRIFT: buy at the US close, sell at the next open (daily data) ===")
    allrows = {}
    for name, sym in ETFS:
        df = dl(sym, period="max", interval="1d")
        if df is None:
            print("  %s: no data" % name)
            continue
        rows = [(t.date(), float(r["Open"]), float(r["Close"])) for t, r in df.iterrows()
                if r["Open"] > 0 and r["Close"] > 0 and not math.isnan(r["Open"])]
        # skip early years where 'open' was just a copy of the previous close
        rows = [x for x in rows if x[0].year >= 1994]
        allrows[name] = rows
        print("  %-10s %d days (%s to %s)" % (name, len(rows), rows[0][0], rows[-1][0]))
    print("\n  %-48s %6s %6s %8s %6s %6s" % ("Before costs (gross bp per night)", "Nights", "Win%", "bp", "t", "Halves"))
    res = {}
    for name, rows in allrows.items():
        g, ga, gd = [], [], []
        for (d0, o0, c0), (d1, o1, c1) in zip(rows, rows[1:]):
            r = (o1 / c0 - 1) * 1e4
            g.append((d1, r))
            (gd if c0 < o0 else ga).append((d1, r))
        mid = rows[0][0] + (rows[-1][0] - rows[0][0]) / 2
        summary("%s: every night" % name, g, mid)
        summary("%s: after a down day" % name, gd, mid)
        summary("%s: after an up day" % name, ga, mid)
        res[name] = g
    spy = res.get("US 500")
    if not spy:
        return
    print("\n  US 500 by period (gross bp per night; IG cost is about %.1fbp, plus %.1fbp funding if held past 10pm UK)" % (NIGHT_COST * 1e4, FUNDING * 1e4))
    for a, b in ((1994, 1999), (2000, 2004), (2005, 2009), (2010, 2014), (2015, 2019), (2020, 2022), (2023, 2026)):
        summary("  %d-%d" % (a, b), [x for x in spy if a <= x[0].year <= b])
    print("\n  US 500 by night of the week (night ENDING on that day)")
    for wd, nm in enumerate(("Monday (weekend)", "Tuesday", "Wednesday", "Thursday", "Friday")):
        summary("  " + nm, [x for x in spy if x[0].weekday() == wd])
    print("\n  AFTER COSTS, US 500, last 10 years (what you would actually have made)")
    recent = [x for x in spy if x[0].year >= 2016]
    mid = recent[0][0] + (recent[-1][0] - recent[0][0]) / 2
    summary("  Avoiding funding (buy after 10pm UK), all nights", [(d, r - NIGHT_COST * 1e4) for d, r in recent], mid)
    summary("  Avoiding funding, skip Friday nights", [(d, r - NIGHT_COST * 1e4) for d, r in recent if d.weekday() != 0], mid)
    summary("  Paying funding (buy at the close), all nights", [(d, r - NIGHT_COST * 1e4 - FUNDING * 1e4 * (3 if d.weekday() == 0 else 1)) for d, r in recent], mid)


def fade():
    print("\n=== B. LAST-HOUR FADE on big days, fresh markets (2 years hourly) ===")
    print("  %-48s %6s %6s %8s %6s %6s" % ("Market / big-day size (bp after costs)", "Trades", "Win%", "bp", "t", "Halves"))
    pooled = {s: [] for s in (0.005, 0.0075, 0.01)}
    for name, sym, tz, last_h, cost in FADE:
        df = dl(sym, period="730d", interval="1h")
        if df is None:
            print("  %s: no data" % name)
            continue
        days = {}
        for t, r in df.iterrows():
            o, c = float(r["Open"]), float(r["Close"])
            if o > 0 and c > 0 and not math.isnan(o):
                t = t.to_pydatetime().astimezone(tz)
                days.setdefault(t.date(), {})[t.hour] = (o, c)
        ds = [d for d in sorted(days) if last_h in days[d] and d.weekday() < 5]
        mid = ds[0] + (ds[-1] - ds[0]) / 2 if ds else None
        for size in pooled:
            xs = []
            for p, d in zip(ds, ds[1:]):
                pc = days[p][last_h][1]
                lo, lc = days[d][last_h]
                sofar = lo / pc - 1
                if abs(sofar) > size:
                    xs.append((d, -(lc / lo - 1) * (1 if sofar > 0 else -1) * 1e4 - cost * 1e4))
            pooled[size] += xs
            summary("%s, day moved >%.2f%%" % (name, size * 100), xs, mid)
    print()
    for size, xs in pooled.items():
        if xs:
            ds = sorted(x[0] for x in xs)
            summary("ALL MARKETS, day moved >%.2f%%" % (size * 100), xs, ds[0] + (ds[-1] - ds[0]) / 2)


if __name__ == "__main__":
    overnight()
    fade()
    print("\n't' above 3 = very unlikely to be luck. 'Halves' = profitable in both the first and second half of the period.")
