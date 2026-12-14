"""
Which IG markets are best for scalping? (IG DEMO, no trades, no price-history allowance)
For each market: the typical 1-minute price range (Yahoo, last 5 days, busy hours) divided by IG's spread now.
A scalp has to beat the spread, so the bigger 'range / spread', the more room to make money. Also: smallest bet's margin.
Writes results/scalp-markets.txt
"""
import os
import statistics as stats

import bot

# name, IG search term, Yahoo symbol, busy hours UTC (start, end)
CANDS = [("US 500", "US 500", "ES=F", 14, 21), ("US Tech 100", "US Tech 100", "NQ=F", 14, 21),
         ("Wall Street", "Wall Street", "YM=F", 14, 21), ("US Russell 2000", "US Russell 2000", "RTY=F", 14, 21),
         ("Germany 40", "Germany 40", "^GDAXI", 8, 16), ("FTSE 100", "FTSE 100", "^FTSE", 8, 16),
         ("Japan 225", "Japan 225", "NIY=F", 0, 6), ("Gold", "Gold", "GC=F", 13, 21), ("Silver", "Silver", "SI=F", 13, 21),
         ("Oil - US Crude", "Oil - US Crude", "CL=F", 13, 20), ("Oil - Brent Crude", "Oil - Brent Crude", "BZ=F", 8, 20),
         ("Natural Gas", "Natural Gas", "NG=F", 13, 20), ("High Grade Copper", "High Grade Copper", "HG=F", 13, 20),
         ("Bitcoin", "Bitcoin", "BTC-USD", 13, 21), ("Ether", "Ether", "ETH-USD", 13, 21),
         ("EUR/USD", "EUR/USD", "EURUSD=X", 8, 16), ("GBP/USD", "GBP/USD", "GBPUSD=X", 8, 16), ("USD/JPY", "USD/JPY", "JPY=X", 0, 16)]


def ig_best(ig, term):
    """The cheapest tradeable IG market whose name starts with the term (daily bet or rolling future)."""
    best = None
    for m in ig.req("GET", "/markets", 1, params={"searchTerm": term}).get("markets", [])[:8]:
        if not m.get("instrumentName", "").lower().startswith(term.lower()):
            continue
        try:
            d = ig.req("GET", "/markets/" + m["epic"], 3)
        except bot.IGError:
            continue
        ins, rules, sn = d.get("instrument", {}), d.get("dealingRules", {}), d.get("snapshot", {})
        if not sn.get("bid") or not sn.get("offer"):
            continue
        mid = (sn["bid"] + sn["offer"]) / 2
        mn = float((rules.get("minDealSize") or {}).get("value") or 0)
        mf = float(ins.get("marginFactor") or 5) / 100
        x = {"epic": m["epic"], "name": ins.get("name"), "expiry": ins.get("expiry"), "mid": mid, "spread": sn["offer"] - sn["bid"],
             "min": mn, "margin": mn * mid * mf, "status": sn.get("marketStatus")}
        if best is None or x["margin"] < best["margin"]:
            best = x
    return best


def yahoo_range(sym, h0, h1):
    import yfinance as yf
    df = yf.download(sym, period="5d", interval="1m", progress=False, auto_adjust=False)
    if df is None or df.empty:
        return None, None
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    rng = [float(r["High"] - r["Low"]) for t, r in df.iterrows() if h0 <= t.tz_convert("UTC").hour < h1 and r["High"] == r["High"]]
    return (stats.median(rng) if len(rng) > 50 else None), float(df["Close"].dropna().iloc[-1])


def main():
    ig = bot.IG(bot.load_login())
    ig.login()
    rows = []
    for name, term, ysym, h0, h1 in CANDS:
        m = ig_best(ig, term)
        try:
            r, last = yahoo_range(ysym, h0, h1)
        except Exception:  # noqa: BLE001
            r, last = None, None
        if not m:
            rows.append((None, "%-18s not found on IG" % name))
            continue
        k = m["mid"] / last if last else None
        r_ig = r * k if r and k else None
        ratio = r_ig / m["spread"] if r_ig and m["spread"] else None
        rows.append((ratio, "%-18s %-22s %-7s spread %-8s 1-min range %-8s RANGE/SPREAD %-5s min £%-5s/pt margin £%-6.0f %s"
                     % (name, m["epic"], m["expiry"], round(m["spread"], 2), round(r_ig, 2) if r_ig else "?",
                        "%.1f" % ratio if ratio else "?", m["min"], m["margin"], m["status"])))
    rows.sort(key=lambda x: -(x[0] or -1))
    text = ("BEST MARKETS TO SCALP (range / spread: how many spreads a typical busy-hours minute moves; bigger is better)\n"
            "Spread is IG's now (UK evening for some markets, so it may be wider than in their busy hours).\n\n"
            + "\n".join(r for _, r in rows))
    print(text)
    os.makedirs(os.path.join(bot.HERE, "results"), exist_ok=True)
    with open(os.path.join(bot.HERE, "results", "scalp-markets.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
