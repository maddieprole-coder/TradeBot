"""
Forgotten day-trading methods from the 1950s-1990s, tested on 30+ years of daily prices.
All are day trades: in after the open (by a stop order at a set price), out at the close. No overnight funding.

  Crabel 'stretch' ORB   : buy/sell stop at open +- stretch (10-day average of the smaller open-to-extreme move)
  Crabel on NR7 / inside : same, only after the narrowest-range day of the last 7, or an inside day
  Williams 'Oops!'       : opens below yesterday's low -> buy when it climbs back to that low (mirror for shorts)
  Taylor 80-20           : Oops, but only when yesterday closed in the bottom 20% of its range (mirror for shorts)
  Raschke 'Turtle Soup'  : opens below the 20-day low -> buy when it climbs back to it (mirror for shorts)
  Williams vol breakout  : buy stop at open + 0.5 x yesterday's range, sell stop at open - 0.5 x yesterday's range

If both the buy and sell levels are hit in a day we can't tell which came first, so we book the WORST case
(in one side, stopped at the other). bp = 0.01%. On £10,000, 1bp = £1. Bar for a pass: t >= 3.
"""
import odd_test as o  # noqa

MKTS = [("US 500", "SPY"), ("Nasdaq", "QQQ"), ("Wall St", "DIA"), ("Russell", "IWM"),
        ("Germany 40", "^GDAXI"), ("France 40", "^FCHI"), ("Euro 50", "^STOXX50E"),
        ("Germany ETF", "EXS1.DE"), ("Euro 50 ETF", "EXW1.DE"), ("France ETF", "CAC.PA")]
COST = 1.5  # bp: spread + a little slippage on stop entries


def two_way(x, up, dn):
    """Stop buy at up, stop sell at dn, exit at close. Returns bp or None."""
    hu, hd = x["h"] >= up, x["l"] <= dn
    if hu and hd:
        return -(up - dn) / x["o"] * 1e4  # worst case
    if hu:
        return (x["c"] - up) / up * 1e4
    if hd:
        return (dn - x["c"]) / dn * 1e4
    return None


def trades(b):
    out = {}

    def add(k, d, r):
        if r is not None:
            out.setdefault(k, []).append((d, r - COST))
    for i in range(21, len(b)):
        x, p = b[i], b[i - 1]
        d = x["d"]
        st = sum(min(y["h"] - y["o"], y["o"] - y["l"]) for y in b[i - 10:i]) / 10
        orb = two_way(x, x["o"] + st, x["o"] - st)
        add("Crabel stretch breakout, every day", d, orb)
        rng = [y["h"] - y["l"] for y in b[i - 7:i]]
        if rng[-1] == min(rng):
            add("Crabel breakout after an NR7 (quietest of 7)", d, orb)
        if p["h"] <= b[i - 2]["h"] and p["l"] >= b[i - 2]["l"]:
            add("Crabel breakout after an inside day", d, orb)
        pr = p["h"] - p["l"]
        add("Williams volatility breakout (0.5 x range)", d, two_way(x, x["o"] + 0.5 * pr, x["o"] - 0.5 * pr))
        # Oops / 80-20
        if x["o"] < p["l"] and x["h"] >= p["l"]:
            r = (x["c"] - p["l"]) / p["l"] * 1e4
            add("Williams Oops! (buy side)", d, r)
            if pr > 0 and (p["c"] - p["l"]) / pr < 0.2:
                add("Taylor 80-20 (buy side)", d, r)
        if x["o"] > p["h"] and x["l"] <= p["h"]:
            r = (p["h"] - x["c"]) / p["h"] * 1e4
            add("Williams Oops! (sell side)", d, r)
            if pr > 0 and (p["h"] - p["c"]) / pr < 0.2:
                add("Taylor 80-20 (sell side)", d, r)
        lo20 = min(y["l"] for y in b[i - 20:i])
        hi20 = max(y["h"] for y in b[i - 20:i])
        if x["o"] < lo20 and x["h"] >= lo20:
            add("Raschke Turtle Soup (buy side)", d, (x["c"] - lo20) / lo20 * 1e4)
        if x["o"] > hi20 and x["l"] <= hi20:
            add("Raschke Turtle Soup (sell side)", d, (hi20 - x["c"]) / hi20 * 1e4)
    return out


def main():
    print("Downloading daily prices since 1994...")
    allr = {}
    span = {}
    for name, sym in MKTS:
        b = o.dl(sym)
        print("  %-10s %d days" % (name, len(b)))
        if len(b) < 500:
            continue
        span[name] = (b[-1]["d"] - b[0]["d"]).days / 365.25
        for k, v in trades(b).items():
            allr.setdefault(k, {})[name] = v
    us = ["US 500", "Nasdaq", "Wall St", "Russell"]
    eu = ["Germany 40", "France 40", "Euro 50"]
    etf = ["Germany ETF", "Euro 50 ETF", "France ETF"]  # real traded prices: the index 'open' can be stale
    print("\n=== Results AFTER costs (bp per trade). US = 4 US markets pooled by date; Europe = check on 3 other markets ===")
    print("  %-46s %6s %6s %5s %8s %6s %6s | %8s %6s | %8s %6s" % ("Method", "Trades", "/day", "Win%", "US bp", "t", "Halves", "Europe", "t", "EU ETFs", "t"))
    passes = []
    for k, per in allr.items():
        def pooled(names):
            by = {}
            for n in names:
                for d, r in per.get(n, []):
                    by.setdefault(d, []).append(r)
            ds = sorted(by)
            return ds, [sum(by[d]) / len(by[d]) for d in ds], sum(len(v) for v in by.values())
        ds, xs, ntr = pooled(us)
        if len(xs) < 2:
            continue
        n, m, t = o.stat(xs)
        mid = ds[0] + (ds[-1] - ds[0]) / 2
        ok = sum(v for d, v in zip(ds, xs) if d < mid) > 0 and sum(v for d, v in zip(ds, xs) if d >= mid) > 0
        win = sum(1 for v in xs if v > 0) / n
        _, ex, _ = pooled(eu)
        _, em, et = o.stat(ex)
        _, fx_, _ = pooled(etf)
        _, fm, ft = o.stat(fx_)
        yrs = max(span.get(x, 1) for x in us)
        per_day = (ntr + sum(len(per.get(e, [])) for e in eu)) / (yrs * 252)
        print("  %-46s %6d %6.2f %4.0f%% %+8.2f %6.2f %6s | %+8.2f %6.2f | %+8.2f %6.2f" % (k, ntr, per_day, win * 100, m, t, "YES" if ok else "no", em, et, fm, ft))
        if m > 0 and t >= 3 and ok and em > 0:
            passes.append((t, k, m, em, per_day))
    print("\n  '/day' = trades a day across all 7 markets. 'Europe' = the same method on Germany, France, Euro 50.")
    print("\nVERDICT (needs t >= 3 in the US, both halves, AND profit in Europe)")
    if passes:
        for t, k, m, em, pd_ in sorted(passes, reverse=True):
            print("  PASS  %s: US %+.2fbp, Europe %+.2fbp a trade, %.2f trades a day, t=%.1f" % (k, m, em, pd_, t))
            print("        with 3bp MORE slippage on every fill (a harsh case): US %+.2fbp, Europe %+.2fbp" % (m - 3, em - 3))
    else:
        print("  Nothing passed the strict bar.")


if __name__ == "__main__":
    main()
