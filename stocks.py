"""
Test dip-buying on many stock markets: 9 stock indices and 15 large US shares, 2008 to today (free daily prices).
Lessons from earlier tests: dip-buying worked on the US 500 but not on currencies or with fast scalps, so this
only buys stock markets, only in an uptrend (price above its 200-day average), and holds for days.

Strategies (buy only):
  RSI(2): the 2-day RSI drops below 10; sell on the first close above the 5-day average, or after 10 days.
  IBS:    the day closes in the bottom 20% of its range; sell when a day closes in the top 20%, or after 5 days.
  Both:   take whichever signal comes first (one trade per market at a time) - more trades.

Results are in R (1R = 2x the typical daily range at entry), after spread, slippage and overnight funding.
This only tests; it never trades. Past results don't promise future ones.
"""
import sys

import bot
import markets

FUNDING = 6.5  # % a year for holding a buy overnight on IG
RISK_GBP = 50
# name, Yahoo, Stooq, cost per side: points for indices, or a fraction of the price for shares
INDICES = [
    ("US 500", "^GSPC", "^spx", 0.4), ("US Tech 100", "^NDX", "^ndx", 1.0), ("Wall Street", "^DJI", "^dji", 2.4),
    ("Germany 40", "^GDAXI", "^dax", 1.2), ("FTSE 100", "^FTSE", "^ukx", 1.0), ("Japan 225", "^N225", "^nkx", 7.0),
    ("EU Stocks 50", "^STOXX50E", "^sx5e", 2.0), ("Australia 200", "^AXJO", "^aor", 1.0), ("Hong Kong 50", "^HSI", "^hsi", 8.0),
]
SHARES = [(t, t, t.lower() + ".us", 0.001) for t in
          ("AAPL", "MSFT", "AMZN", "GOOGL", "NVDA", "META", "JPM", "JNJ", "XOM", "V", "PG", "KO", "WMT", "HD", "UNH")]


def signals(b, kind):
    c = [x["c"] for x in b]
    s200, s5, r = markets.sma(c, 200), markets.sma(c, 5), markets.rsi(c, 2)
    ibs = [(x["c"] - x["l"]) / (x["h"] - x["l"]) if x["h"] > x["l"] else 0.5 for x in b]
    out, i = [], 200
    while i < len(b) - 2:
        up = s200[i] is not None and c[i] > s200[i]
        rs = up and r[i] is not None and r[i] < 10
        ib = up and ibs[i] < 0.2
        hit = rs if kind == "RSI(2)" else ib if kind == "IBS" else (rs or ib)
        if not hit:
            i += 1
            continue
        use_rsi = rs if kind == "Both" else kind == "RSI(2)"
        j = i + 1
        if use_rsi:
            while j < len(b) - 1 and c[j] <= s5[j] and j - i < 10:
                j += 1
        else:
            while j < len(b) - 1 and ibs[j] <= 0.8 and j - i < 5:
                j += 1
        out.append((i, j))
        i = j + 1
    return out


def simulate(b, pairs, cost, next_open=False, stop_mult=None):
    A = markets.atr(b, 14)
    out = []
    for i, j in pairs:
        k = i + 1 if next_open else i
        entry = b[k]["o"] if next_open else b[i]["c"]
        risk = 2 * A[i]
        side_cost = cost * entry if cost < 0.05 else cost  # shares: fraction of price; indices: points
        exit_px, end = b[j]["c"], j
        if stop_mult:
            stop = entry - stop_mult * A[i]
            for m in range(k + (0 if next_open else 1), j + 1):
                if b[m]["l"] <= stop:
                    exit_px, end = min(stop, b[m]["o"]), m
                    break
        nights = (b[end]["t"].date() - b[k]["t"].date()).days
        fund = entry * FUNDING / 100 / 365 * nights
        gross = exit_px - entry - 2 * side_cost
        out.append({"d": b[k]["t"].date(), "r": (gross - fund) / risk, "r0": gross / risk, "nights": nights})
    return out


def main():
    print("Downloading daily prices...")
    data = {}
    for name, ysym, ssym, cost in INDICES + SHARES:
        b = markets.get(name, ysym, ssym, 0)
        if b:
            data[name] = (b, cost)
    if not data:
        print("\nCouldn't download any prices. Try again in a few minutes.")
        return
    idx_names = [n for n, *_ in INDICES if n in data]
    shr_names = [n for n, *_ in SHARES if n in data]
    first = min(b[0]["t"].date() for b, _ in data.values())
    last = max(b[-1]["t"].date() for b, _ in data.values())
    mid, years = first + (last - first) / 2, max(1.0, (last - first).days / 365.25)

    hdr = "  %-34s %6s %8s %6s %9s %11s %8s %12s %7s"
    row = "  %-34s %6d %8.0f %5.0f%% %+9.2f %+11.2f %+8.1f %12s %7s"
    cols = ("", "Trades", "Per year", "Win %", "R/trade", "No funding", "Worst R", "Total £%d/R" % RISK_GBP, "Halves")

    def line(label, tr):
        m = markets.rstats(tr, mid)
        if not m:
            print("  %-34s %6d" % (label, 0))
            return None
        print(row % (label, m["n"], m["n"] / years, m["win"] * 100, m["per"], m["per0"], m["worst"],
                     bot.money(m["total"] * RISK_GBP), "YES" if m["ok"] else "no"))
        return m

    print("\n=== Each market: RSI(2) + IBS combined, buying at the close ===")
    print(hdr % (("Market",) + cols[1:]))
    for group, names in (("Indices", idx_names), ("Shares", shr_names)):
        print("  -- %s --" % group)
        for n in names:
            b, cost = data[n]
            line(n, simulate(b, signals(b, "Both"), cost))

    print("\n=== Summary (all markets added together) ===")
    print(hdr % (("Version",) + cols[1:]))
    results = {}
    for kind in ("RSI(2)", "IBS", "Both"):
        for label, kw in (("", {}), (", next morning", {"next_open": True}), (", 2.5x stop", {"stop_mult": 2.5})):
            for group, names in (("indices", idx_names), ("shares", shr_names), ("everything", idx_names + shr_names)):
                tr = []
                for n in names:
                    b, cost = data[n]
                    tr += simulate(b, signals(b, kind), cost, **kw)
                m = line("%s%s, %s" % (kind, label, group), tr)
                results[(kind, label, group)] = (m, tr)
        print()

    print("Each year, 'Both' at the close (R): ")
    for group in ("indices", "everything"):
        tr = results[("Both", "", group)][1]
        ys = sorted({t["d"].year for t in tr})
        print("  %-11s %s" % (group + ":", ", ".join("%d %+.0f" % (y, sum(t["r"] for t in tr if t["d"].year == y)) for y in ys)))

    print("\nVERDICT")
    good = lambda m: m and m["n"] >= 30 and m["per"] > 0 and m["ok"]
    any_pass = False
    for kind in ("RSI(2)", "IBS", "Both"):
        mi, me = results[(kind, "", "indices")][0], results[(kind, "", "everything")][0]
        mn = results[(kind, ", next morning", "indices")][0]
        if good(mi) and good(me) and good(mn):
            any_pass = True
            print("  PASS  %s: indices %+.2fR a trade, everything %+.2fR a trade, %.0f trades a year, %.0f%% wins." % (
                kind, mi["per"], me["per"], me["n"] / years, me["win"] * 100))
        else:
            why = "indices" if not good(mi) else "next-morning entry" if not good(mn) else "all markets together"
            print("  FAIL  %s: didn't hold up for %s." % (kind, why))
    st = results[("Both", ", 2.5x stop", "everything")][0]
    base = results[("Both", "", "everything")][0]
    if st and base:
        print("  Stop-loss check: with a 2.5x stop, 'Both' makes %+.2fR a trade vs %+.2fR without; worst trade %+.1fR vs %+.1fR."
              % (st["per"], base["per"], st["worst"], base["worst"]))
    print("\n  A PASS needs: profit after costs in both halves of the data, on indices alone, on everything together,")
    print("  and when buying the next morning. Shares are today's big winners, which flatters them - trust indices more.")
    if any_pass:
        print("  Next step: run it on DEMO for at least a month before any real money.")
    print("  Prices are from Yahoo/Stooq, not IG, and IG's costs are estimates, so treat this as a first filter.")


if __name__ == "__main__":
    main()
