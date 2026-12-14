"""
Test strategies on currencies, gold and the US 500 using 15+ years of free daily prices (Yahoo Finance,
with Stooq as a backup). No IG login or IG data allowance needed. This only tests; it never trades.

  1. Trend following (breakout) on EUR/USD, GBP/USD, USD/JPY and gold. Classic rules: buy when the price closes
     above its highest close of the last N days, sell short below the lowest; exit on a shorter opposite breakout or
     a stop of 2x the typical daily range. Results are in R: 1R = the amount risked on a trade.
  2. The three high-win-rate dip strategies (RSI(2), IBS, turn of the month) on the US 500, in index points.

Costs are approximate IG figures: spread + equal slippage on every trade, and overnight funding for every night held
(charged in both directions, which is cautious). Past results don't promise future ones.
"""
import datetime as dt
import io
import sys
import urllib.request
import csv

import swing

START = "2008-01-01"
# name, Yahoo symbol, Stooq symbol, IG-like spread (price units), overnight funding % a year
TREND_MARKETS = [
    ("EUR/USD", "EURUSD=X", "eurusd", 0.00006, 3.0),
    ("GBP/USD", "GBPUSD=X", "gbpusd", 0.00009, 3.0),
    ("USD/JPY", "JPY=X", "usdjpy", 0.007, 3.0),
    ("Gold", "GC=F", "xauusd", 0.3, 5.0),
]
US500 = ("US 500", "^GSPC", "^spx", 0.4, 6.5)
RISK_GBP = 50  # money risked per trend trade, to show results in pounds


# ---------------------------------------------------------------- data

def from_yahoo(sym):
    import yfinance as yf
    df = yf.download(sym, start=START, progress=False, auto_adjust=False)
    if df is None or df.empty:
        raise RuntimeError("no data")
    if hasattr(df.columns, "levels") and df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    out = []
    for t, r in df.iterrows():
        o, h, l, c = (float(r[k]) for k in ("Open", "High", "Low", "Close"))
        if c == c and h >= l > 0:  # skip blanks
            out.append({"t": dt.datetime(t.year, t.month, t.day, tzinfo=dt.timezone.utc), "o": o, "h": h, "l": l, "c": c})
    return out


def from_stooq(sym):
    url = "https://stooq.com/q/d/l/?s=%s&i=d&d1=%s" % (sym, START.replace("-", ""))
    with urllib.request.urlopen(url, timeout=30) as r:
        text = r.read().decode()
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            d = dt.date.fromisoformat(row["Date"])
            out.append({"t": dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc), "o": float(row["Open"]),
                        "h": float(row["High"]), "l": float(row["Low"]), "c": float(row["Close"])})
        except (KeyError, ValueError):
            continue
    if not out:
        raise RuntimeError("no data")
    return out


def get(name, ysym, ssym, spread):
    for src, fn, sym in (("Yahoo", from_yahoo, ysym), ("Stooq", from_stooq, ssym)):
        try:
            b = fn(sym)
            if len(b) > 500:
                for x in b:
                    x["spread"] = spread
                print("  %-8s %d days from %s (%s to %s)" % (name, len(b), src, b[0]["t"].date(), b[-1]["t"].date()))
                return b
        except Exception as e:  # try the next source
            print("  %-8s %s failed: %s" % (name, src, str(e)[:80]))
    return None


# ---------------------------------------------------------------- trend following

def atr(b, n=20):
    out, a = [], None
    for i, x in enumerate(b):
        pc = b[i - 1]["c"] if i else x["c"]
        tr = max(x["h"] - x["l"], abs(x["h"] - pc), abs(x["l"] - pc))
        a = tr if a is None else (a * (n - 1) + tr) / n
        out.append(a)
    return out


def breakout(b, entry_n, exit_n, spread, funding):
    c, A = [x["c"] for x in b], atr(b)
    trades, pos = [], None
    for i in range(max(entry_n, 20) + 1, len(b)):
        x = b[i]
        if pos:
            d, stop = pos["d"], pos["stop"]
            px = None
            if (d == 1 and x["l"] <= stop) or (d == -1 and x["h"] >= stop):
                px = min(stop, x["o"]) if d == 1 else max(stop, x["o"])  # a gap through the stop fills at the open
            elif (d == 1 and x["c"] < min(c[i - exit_n:i])) or (d == -1 and x["c"] > max(c[i - exit_n:i])):
                px = x["c"]
            if px is not None:
                nights = (x["t"].date() - pos["date"]).days
                fund = pos["entry"] * funding / 100 / 365 * nights
                gross = d * (px - pos["entry"]) - 2 * spread
                trades.append({"d": pos["date"], "r": (gross - fund) / pos["risk"], "r0": gross / pos["risk"], "nights": nights})
                pos = None
            continue
        if x["c"] > max(c[i - entry_n:i]):
            d = 1
        elif x["c"] < min(c[i - entry_n:i]):
            d = -1
        else:
            continue
        risk = 2 * A[i]
        pos = {"d": d, "entry": x["c"], "stop": x["c"] - d * risk, "risk": risk, "date": x["t"].date()}
    return trades


def rstats(tr, mid):
    if not tr:
        return None
    r = [t["r"] for t in tr]
    h1 = [t["r"] for t in tr if t["d"] < mid]
    h2 = [t["r"] for t in tr if t["d"] >= mid]
    r0 = [t.get("r0", t["r"]) for t in tr]
    return {"n": len(r), "win": sum(1 for v in r if v > 0) / len(r), "per": sum(r) / len(r), "total": sum(r),
            "per0": sum(r0) / len(r0), "nights": sum(t.get("nights", 0) for t in tr) / len(tr),
            "worst": min(r), "best": max(r), "ok": bool(h1 and h2 and sum(h1) > 0 and sum(h2) > 0)}


# ---------------------------------------------------------------- main

def main():
    print("Downloading daily prices...")
    data = {m[0]: get(m[0], m[1], m[2], m[3]) for m in TREND_MARKETS + [US500]}
    if not any(data.values()):
        print("\nCouldn't download any prices. Try running it again in a few minutes.")
        return

    passed = []
    print("\n=== 1. TREND FOLLOWING on currencies and gold (results in R; 1R = amount risked, e.g. £%d) ===" % RISK_GBP)
    hdr = "  %-24s %6s %6s %9s %11s %6s %8s %8s %12s %7s"
    row = "  %-24s %6d %5.0f%% %+9.2f %+11.2f %6.0f %+8.1f %+8.1f %12s %7s"
    for entry_n, exit_n in ((50, 20), (20, 10)):
        print("\n  Breakout %d days in, %d days out:" % (entry_n, exit_n))
        print(hdr % ("Market", "Trades", "Win %", "R/trade", "No funding", "Nights", "Worst R", "Best R", "Total £%d/R" % RISK_GBP, "Halves"))
        every = []
        dates = []
        for name, _, _, spread, funding in TREND_MARKETS:
            b = data.get(name)
            if not b:
                continue
            tr = breakout(b, entry_n, exit_n, spread, funding)
            dates += [b[0]["t"].date(), b[-1]["t"].date()]
            mid = b[0]["t"].date() + (b[-1]["t"].date() - b[0]["t"].date()) / 2
            m = rstats(tr, mid)
            if m:
                every += tr
                print(row % (name, m["n"], m["win"] * 100, m["per"], m["per0"], m["nights"], m["worst"], m["best"], swing.bot.money(m["total"] * RISK_GBP), "YES" if m["ok"] else "no"))
        if every:
            mid = min(dates) + (max(dates) - min(dates)) / 2
            m = rstats(every, mid)
            label = "ALL FOUR TOGETHER"
            print(row % (label, m["n"], m["win"] * 100, m["per"], m["per0"], m["nights"], m["worst"], m["best"], swing.bot.money(m["total"] * RISK_GBP), "YES" if m["ok"] else "no"))
            years = sorted({t["d"].year for t in every})
            print("  R made each year, all four together: " + ", ".join("%d %+.0f" % (y, sum(t["r"] for t in every if t["d"].year == y)) for y in years))
            if m["n"] >= 30 and m["per"] > 0 and m["ok"]:
                passed.append("Trend following %d/%d on all four markets (%+.2fR a trade, %.0f%% wins)" % (entry_n, exit_n, m["per"], m["win"] * 100))

    b = data.get(US500[0])
    if b:
        print("\n=== 2. HIGH-WIN-RATE DIP STRATEGIES on the US 500 (results in index points) ===")
        opt = {"spread_min": US500[3], "slip": US500[3], "funding": US500[4]}
        c = [x["c"] for x in b]
        first, last = b[0]["t"].date(), b[-1]["t"].date()
        mid = first + (last - first) / 2
        print("  %-36s %6s %6s %9s %8s %9s %12s" % ("Strategy", "Trades", "Win %", "Pts/trade", "Worst", "Total £1", "Both halves"))
        for name, fn in swing.STRATS:
            for label, nxt in (("", False), (" (buy next morning)", True)):
                tr = swing.trades_for(b, fn(b, c), opt, nxt)
                m = swing.stats(tr)
                if not m:
                    continue
                h1 = swing.stats([t for t in tr if t["d"] < mid])
                h2 = swing.stats([t for t in tr if t["d"] >= mid])
                ok = bool(h1 and h2 and h1["per"] > 0 and h2["per"] > 0)
                print("  %-36s %6d %5.0f%% %9.2f %8.0f %9s %12s" % (name + label, m["n"], m["win"] * 100, m["per"], m["worst"],
                                                                    swing.bot.money(m["total"]), "YES" if ok else "no"))
                if not nxt and m["n"] >= 30 and m["per"] > 0 and ok:
                    passed.append("%s on the US 500 (%+.1f points a trade, %.0f%% wins)" % (name, m["per"], m["win"] * 100))
            yrs = {}
            for t in swing.trades_for(b, fn(b, c), opt):
                yrs[t["d"].year] = yrs.get(t["d"].year, 0) + t["pts"]
            print("      points each year: " + ", ".join("%d %+.0f" % (y, v) for y, v in sorted(yrs.items())))

    print("\n  'No funding' = R per trade if holding cost nothing (as with IG forwards or futures, which have wider spreads")
    print("  but no nightly charge). If it's positive while R/trade is negative, the strategy works and the funding kills it.")

    print("\nVERDICT")
    if passed:
        for p in passed:
            print("  PASS  " + p)
        print("\n  A pass means: made money after costs, in both the older and newer half of the data, over 30+ trades.")
        print("  Next step: run it on DEMO for at least a month. The Worst column shows the bad trades to expect.")
    else:
        print("  Nothing passed: none made money after costs in both halves of the data.")
    print("\n  Prices are from Yahoo/Stooq, not IG, and IG's costs are estimates, so treat this as a first filter.")


if __name__ == "__main__":
    main()
