"""
Can the overnight trade be made better? Three checks.

  1. MORE MARKETS (30 years, daily): does 'buy at the close, sell at the next open' work on world indices?
  2. 24-HOUR MARKETS (2 years, hourly): buy just after 10pm UK (no IG funding), sell at different times next day.
     US index futures, gold, silver, oil, currencies, Bitcoin.
  3. BETTER NIGHTS (US 500, 30 years): filters chosen on 1994-2015, then judged ONLY on 2016-now.

bp = 0.01%. On a £10,000 position 1bp = £1. This only tests; it never trades.
"""
import datetime as dt
import math
from zoneinfo import ZoneInfo

LDN = ZoneInfo("Europe/London")
WORLD = [("US 500", "^GSPC"), ("Germany 40", "^GDAXI"), ("FTSE 100", "^FTSE"), ("Euro 50", "^STOXX50E"),
         ("France 40", "^FCHI"), ("Japan 225", "^N225"), ("Hong Kong", "^HSI"), ("Australia 200", "^AXJO"),
         ("Spain 35", "^IBEX"), ("Netherlands", "^AEX"), ("Switzerland", "^SSMI")]
# name, symbol, IG-style round-trip cost out of hours (fraction)
H24 = [("US 500", "ES=F", 0.00025), ("Nasdaq", "NQ=F", 0.00025), ("Wall St", "YM=F", 0.00025), ("Russell", "RTY=F", 0.0004),
       ("Gold", "GC=F", 0.0002), ("Silver", "SI=F", 0.0006), ("Oil", "CL=F", 0.0005), ("Japan 225", "NKD=F", 0.0004),
       ("EUR/USD", "EURUSD=X", 0.0001), ("GBP/USD", "GBPUSD=X", 0.00012), ("USD/JPY", "JPY=X", 0.0001),
       ("AUD/USD", "AUDUSD=X", 0.00015), ("Bitcoin", "BTC-USD", 0.004)]
EXITS = [("1am UK (Tokyo opens)", 1), ("7am UK (Europe opens)", 7), ("9am UK", 9), ("1pm UK", 13), ("2pm UK (before US open)", 14)]


def dl(sym, **kw):
    import yfinance as yf
    df = yf.download(sym, progress=False, auto_adjust=True, **kw)
    if df is None or df.empty:
        return None
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    return df


def stat(xs):
    n = len(xs)
    if n < 2:
        return n, 0, 0, 0
    m = sum(xs) / n
    sd = (sum((x - m) ** 2 for x in xs) / (n - 1)) ** 0.5
    return n, m, (m / sd * n ** 0.5 if sd else 0), sum(1 for x in xs if x > 0) / n


def line(label, xs, extra=""):
    n, m, t, w = stat(xs)
    print("  %-44s %6d %5.0f%% %+8.2f %6.2f %s" % (label, n, w * 100, m, t, extra))
    return m, t


def world():
    print("\n=== 1. MORE MARKETS: buy at the close, sell at the next open (before costs, since 1994) ===")
    print("  %-44s %6s %6s %8s %6s %s" % ("Market", "Nights", "Win%", "bp", "t", "first half / second half bp"))
    for name, sym in WORLD:
        df = dl(sym, period="max", interval="1d")
        if df is None:
            print("  %s: no data" % name)
            continue
        rows = [(t.date(), float(r["Open"]), float(r["Close"])) for t, r in df.iterrows()
                if r["Open"] > 0 and r["Close"] > 0 and not math.isnan(r["Open"]) and t.year >= 1994]
        xs = []
        for (d0, o0, c0), (d1, o1, c1) in zip(rows, rows[1:]):
            if abs(o1 / c0 - 1) < 1e-7:  # 'open' is a copy of the close: bad data, skip
                continue
            xs.append((d1, (o1 / c0 - 1) * 1e4))
        if len(xs) < 500:
            print("  %-44s not enough real opening prices" % name)
            continue
        mid = xs[0][0] + (xs[-1][0] - xs[0][0]) / 2
        a = stat([x for d, x in xs if d < mid])[1]
        b = stat([x for d, x in xs if d >= mid])[1]
        line("%s (from %s)" % (name, xs[0][0].year), [x for _, x in xs], "%+6.2f / %+6.2f" % (a, b))


def h24():
    print("  (US futures, metals and oil close 10-11pm UK every night, so those are bought at 11pm)")
    print("\n=== 2. 24-HOUR MARKETS: buy 10pm UK (just after the funding cut-off), sell next day (AFTER costs, 2 years) ===")
    print("  %-44s %6s %6s %8s %6s %s" % ("Market / sell time", "Nights", "Win%", "bp", "t", "Halves"))
    best = []
    for name, sym, cost in H24:
        df = dl(sym, period="730d", interval="1h")
        if df is None:
            print("  %s: no data" % name)
            continue
        px = {}
        for t, r in df.iterrows():
            o = float(r["Open"])
            if o > 0 and not math.isnan(o):
                t = t.to_pydatetime().astimezone(LDN)
                px[(t.date(), t.hour)] = o
        days = sorted({d for d, _ in px})
        for label, h in EXITS:
            xs = []
            for d0, d1 in zip(days, days[1:]):
                if d0.weekday() in (4, 5) or (d1 - d0).days != 1:  # no Friday/Saturday nights (Sunday night kept)
                    continue
                a, b = px.get((d0, 22)) or px.get((d0, 23)), px.get((d1, h))  # US futures close 10-11pm UK: buy at 11pm
                if a and b:
                    xs.append((d1, (b / a - 1 - cost) * 1e4))
            if len(xs) < 50:
                continue
            if h == 14 and name in ("US 500", "Nasdaq", "Wall St", "Russell", "Gold"):
                for wd, nm in ((6, "Sun"), (0, "Mon"), (1, "Tue"), (2, "Wed"), (3, "Thu")):
                    line("   %s, %s night only" % (name, nm), [x for d, x in xs if (d - dt.timedelta(1)).weekday() == wd])
            mid = xs[0][0] + (xs[-1][0] - xs[0][0]) / 2
            h1 = sum(x for d, x in xs if d < mid)
            h2 = sum(x for d, x in xs if d >= mid)
            ok = h1 > 0 and h2 > 0
            m, t = line("%s, sell %s" % (name, label), [x for _, x in xs], "YES" if ok else "no")
            if ok and m > 0:
                best.append((t, name, label, m))
        print()
    if best:
        print("  Best after costs (profitable in both years):")
        for t, name, label, m in sorted(best, reverse=True)[:8]:
            print("    %-18s sell %-26s %+6.2fbp a night  t=%.1f" % (name, label, m, t))


def filters():
    print("\n=== 3. BETTER NIGHTS (US 500 close to next open). Chosen on 1994-2015, judged on 2016-now (bp, before costs) ===")
    df, vx = dl("SPY", period="max", interval="1d"), dl("^VIX", period="max", interval="1d")
    if df is None:
        print("  no data")
        return
    vix = {t.date(): float(r["Close"]) for t, r in vx.iterrows()} if vx is not None else {}
    rows = [(t.date(), float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])) for t, r in df.iterrows() if t.year >= 1994]
    vd = sorted(vix)
    vma = {}
    for i in range(20, len(vd)):
        vma[vd[i]] = sum(vix[x] for x in vd[i - 19:i + 1]) / 20
    nights = []
    for i in range(1, len(rows) - 1):
        d, o, h, l, c = rows[i]
        nd, no = rows[i + 1][0], rows[i + 1][1]
        f = {
            "Every night": True,
            "After a down day": c < rows[i - 1][4],
            "Closed near the day's low": h > l and (c - l) / (h - l) < 0.25,
            "Fear high (VIX above its 20-day average)": d in vma and vix[d] > vma[d],
            "Not Friday night": d.weekday() != 4,
            "Turn of month (last 2 / first 3 days)": d.day >= 27 or d.day <= 3,
            "Mon-Wed nights only": d.weekday() <= 2,
        }
        nights.append((nd, (no / c - 1) * 1e4, f))
    print("  %-44s %6s %6s %8s %6s   %s" % ("Filter", "Nights", "Win%", "bp", "t", "(1994-2015 bp -> 2016-now)"))
    for k in nights[0][2]:
        tr = [x for d, x, f in nights if f[k] and d.year <= 2015]
        te = [x for d, x, f in nights if f[k] and d.year >= 2016]
        line(k, te, "  (%+.2f -> %+.2f)" % (stat(tr)[1], stat(te)[1]))
    print("  IG cost is about 2.5bp a night (no funding if bought after 10pm UK). A filter helps only if it raises bp")
    print("  in BOTH periods compared with 'Every night'.")


if __name__ == "__main__":
    world()
    h24()
    filters()
    print("\n't' above 3 = very unlikely to be luck.")
