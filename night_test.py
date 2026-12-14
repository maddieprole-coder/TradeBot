"""
Overnight basket: can we get 5+ trades a night?

Every night (Sunday-Thursday): buy just after IG's 10pm UK funding cut-off (11pm for markets that close 10-11pm),
sell at 2pm UK next day. No funding is paid. 2 years of hourly prices.

  1. Each market alone, every night / after a down day / after closing near its low (last 24 hours).
  2. How much the markets move together (correlation of nightly results).
  3. A FAIR basket test: markets are chosen using year 1 only, then judged on year 2.

bp = 0.01%. On a £10,000 position 1bp = £1. This only tests; it never trades.
"""
import datetime as dt
import math
from zoneinfo import ZoneInfo

LDN = ZoneInfo("Europe/London")
# name, symbol, IG-style round-trip cost (fraction)
MKTS = [("US 500", "ES=F", 0.00025), ("Nasdaq", "NQ=F", 0.00025), ("Wall St", "YM=F", 0.00025), ("Russell", "RTY=F", 0.0004),
        ("Gold", "GC=F", 0.0002), ("Silver", "SI=F", 0.0006), ("Copper", "HG=F", 0.0006), ("Platinum", "PL=F", 0.0008),
        ("Palladium", "PA=F", 0.0015), ("Natural gas", "NG=F", 0.001), ("US 10yr bond", "ZN=F", 0.0003),
        ("US 30yr bond", "ZB=F", 0.0004), ("Oil", "CL=F", 0.0005), ("Corn", "ZC=F", 0.001), ("Soybeans", "ZS=F", 0.0008),
        ("EUR/JPY", "EURJPY=X", 0.00015), ("AUD/JPY", "AUDJPY=X", 0.0002), ("GBP/JPY", "GBPJPY=X", 0.0003),
        ("EUR/GBP", "EURGBP=X", 0.00015), ("USD/CAD", "CAD=X", 0.00015), ("USD/CHF", "CHF=X", 0.0002)]
EXIT_H = 14


def dl(sym):
    import yfinance as yf
    df = yf.download(sym, period="730d", interval="1h", progress=False, auto_adjust=True)
    if df is None or df.empty:
        return None
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    return df


def stat(xs):
    n = len(xs)
    if n < 2:
        return n, 0.0, 0.0, 0.0
    m = sum(xs) / n
    sd = (sum((x - m) ** 2 for x in xs) / (n - 1)) ** 0.5
    return n, m, (m / sd * n ** 0.5 if sd else 0.0), sum(1 for x in xs if x > 0) / n


def nights(df, cost):
    px, hi, lo = {}, {}, {}
    rows = []
    for t, r in df.iterrows():
        o, h, l = float(r["Open"]), float(r["High"]), float(r["Low"])
        if o > 0 and h >= l > 0 and not math.isnan(o):
            t = t.to_pydatetime().astimezone(LDN)
            px[(t.date(), t.hour)] = o
            rows.append((t, h, l))
    out = {}
    days = sorted({d for d, _ in px})
    j = 0
    for d0, d1 in zip(days, days[1:]):
        if d0.weekday() in (4, 5) or (d1 - d0).days != 1:
            continue
        hour = 22 if (d0, 22) in px else 23
        a, b = px.get((d0, hour)), px.get((d1, EXIT_H))
        if not (a and b):
            continue
        t_in = dt.datetime(d0.year, d0.month, d0.day, hour, tzinfo=LDN)
        while j < len(rows) and rows[j][0] < t_in - dt.timedelta(hours=24):
            j += 1
        w = [x for x in rows[j:j + 30] if x[0] < t_in]
        prev = px.get((d0 - dt.timedelta(1), hour)) or px.get((d0 - dt.timedelta(3), hour))
        down = bool(prev and a < prev)
        near_low = False
        if w:
            H, L = max(x[1] for x in w), min(x[2] for x in w)
            near_low = H > L and (a - L) / (H - L) < 0.25
        out[d1] = {"r": (b / a - 1 - cost) * 1e4, "down": down, "low": near_low}
    return out


def main():
    print("Downloading 2 years of hourly prices...")
    data = {}
    for name, sym, cost in MKTS:
        df = dl(sym)
        if df is None:
            print("  %-13s no data" % name)
            continue
        data[name] = nights(df, cost)
        print("  %-13s %d nights" % (name, len(data[name])))
    alld = sorted({d for v in data.values() for d in v})
    split = alld[0] + (alld[-1] - alld[0]) / 2
    print("\n=== 1. EACH MARKET (after costs, bp a night). Year 1 = before %s, year 2 = after ===" % split)
    print("  %-13s %6s %5s %7s %5s %7s %7s | %8s %8s" % ("Market", "Nights", "Win%", "bp", "t", "Year 1", "Year 2", "Down day", "Near low"))
    yr1 = {}
    for name, v in data.items():
        xs = [x["r"] for x in v.values()]
        n, m, t, w = stat(xs)
        y1 = stat([x["r"] for d, x in v.items() if d < split])[1]
        y2 = stat([x["r"] for d, x in v.items() if d >= split])[1]
        dd = stat([x["r"] for x in v.values() if x["down"]])[1]
        nl = stat([x["r"] for x in v.values() if x["low"]])[1]
        yr1[name] = y1
        print("  %-13s %6d %4.0f%% %+7.2f %5.2f %+7.2f %+7.2f | %+8.2f %+8.2f" % (name, n, w * 100, m, t, y1, y2, dd, nl))

    good = [n for n in data if yr1[n] > 0]
    print("\n=== 2. HOW MUCH THEY MOVE TOGETHER (1 = always together, 0 = unrelated, -1 = opposite) ===")
    show = good[:12]
    print("  %-13s " % "" + " ".join("%7s" % n[:7] for n in show))
    for a in show:
        cells = []
        for b in show:
            ds = [d for d in data[a] if d in data[b]]
            xa, xb = [data[a][d]["r"] for d in ds], [data[b][d]["r"] for d in ds]
            if len(ds) < 30:
                cells.append("      -")
                continue
            ma, mb = sum(xa) / len(xa), sum(xb) / len(xb)
            cov = sum((p - ma) * (q - mb) for p, q in zip(xa, xb))
            va, vb = sum((p - ma) ** 2 for p in xa), sum((q - mb) ** 2 for q in xb)
            cells.append("%+7.2f" % (cov / (va * vb) ** 0.5 if va and vb else 0))
        print("  %-13s " % a + " ".join(cells))

    print("\n=== 3. FAIR BASKET TEST: markets picked on YEAR 1 only, results shown for YEAR 2 only ===")
    print("  Picked (made money after costs in year 1): %s" % ", ".join(good))
    for label, rule in (("Every night", lambda x: True), ("Only after a down day", lambda x: x["down"]),
                        ("Only after closing near the low", lambda x: x["low"])):
        per_night, trades = [], 0
        for d in alld:
            if d < split:
                continue
            rs = [data[n][d]["r"] for n in good if d in data[n] and rule(data[n][d])]
            if rs:
                per_night.append(sum(rs))
                trades += len(rs)
        if not per_night:
            continue
        n, m, t, w = stat(per_night)
        eq = peak = worst_dd = 0.0
        for x in per_night:
            eq += x
            peak = max(peak, eq)
            worst_dd = min(worst_dd, eq - peak)
        print("  %-32s %4d nights, %.1f trades a night, %+.2fbp a trade, %+.1fbp a night, winning nights %.0f%%," % (
            label, n, trades / n, sum(per_night) / trades, m, w * 100))
        print("  %-32s total %+.0fbp (= £%.0f with £10,000 on each trade), worst night %+.0fbp, worst losing run %+.0fbp, t=%.2f" % (
            "", sum(per_night), sum(per_night), min(per_night), worst_dd, t))
    print("\n  Year 2 was not used to pick anything, so it is a fair preview of how the basket could do.")


if __name__ == "__main__":
    main()
