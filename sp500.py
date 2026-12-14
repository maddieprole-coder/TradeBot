"""
Can the strategy that passed give ~10 trades a day? Test it on all ~500 US 500 companies, 2008 to today.

Rules (exactly the ones that passed): buy only in an uptrend (above the 200-day average) after a sharp dip
(RSI(2) below 10); buy the next morning; sell on the first close above the 5-day average, after 10 days,
or at a stop of 2.5x the typical daily range. Costs: 0.1% spread/slippage each way + overnight funding.
Results in R (1R = amount risked per trade). This only tests; it never trades.
Note: it uses TODAY's US 500 members, so firms that collapsed and left the index are missing. That flatters
the result a little, so treat it as an upper estimate.
"""
import datetime as dt
import io
import sys

import bot
import markets

START = "2008-01-01"
COST = 0.001
FUNDING = 6.5
RISK_GBP = 10  # money risked per trade at ~10 trades a day; see the note at the end

FALLBACK = """AAPL MSFT NVDA AMZN GOOGL META BRK-B AVGO TSLA JPM LLY V UNH XOM MA JNJ PG HD COST ABBV WMT MRK NFLX KO
BAC CVX PEP ADBE CRM TMO ORCL AMD ACN LIN MCD CSCO ABT WFC DHR INTU TXN DIS QCOM PM VZ IBM AMGN CAT NOW GE PFE NEE
UNP CMCSA SPGI ISRG RTX LOW HON T GS UBER AMAT BKNG PGR ELV AXP BLK SYK TJX COP VRTX MS LMT C SCHW REGN MDT ADP
PLD CB BSX MMC ETN DE ADI SBUX GILD BMY LRCX MU FI CI KLAC PANW MDLZ SO ANET AMT ZTS""".split()


def tickers():
    try:
        import pandas as pd
        import requests
        html = requests.get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", timeout=30,
                            headers={"User-Agent": "Mozilla/5.0 (research script)"}).text
        t = pd.read_html(io.StringIO(html))[0]["Symbol"].astype(str).str.replace(".", "-", regex=False).tolist()
        if len(t) > 400:
            return t, "Wikipedia's current US 500 list"
    except Exception as e:
        print("  Couldn't get the full list (%s); using the 100 largest instead." % str(e)[:60])
    return FALLBACK, "the 100 largest US companies"


def download(syms):
    import yfinance as yf
    out = {}
    for k in range(0, len(syms), 100):
        chunk = syms[k:k + 100]
        df = yf.download(chunk, start=START, progress=False, auto_adjust=True, group_by="ticker", threads=True)
        for s in chunk:
            try:
                d = df[s].dropna()
            except (KeyError, TypeError):
                continue
            bars = [{"t": dt.datetime(t.year, t.month, t.day, tzinfo=dt.timezone.utc), "o": float(r["Open"]),
                     "h": float(r["High"]), "l": float(r["Low"]), "c": float(r["Close"])}
                    for t, r in d.iterrows() if r["High"] >= r["Low"] > 0]
            if len(bars) > 300:
                out[s] = bars
        print("  downloaded %d of %d" % (min(k + 100, len(syms)), len(syms)))
    return out


def run(b):
    c = [x["c"] for x in b]
    s200, s5, r, A = markets.sma(c, 200), markets.sma(c, 5), markets.rsi(c, 2), markets.atr(b, 14)
    out, i = [], 200
    while i < len(b) - 2:
        if not (s200[i] is not None and c[i] > s200[i] and r[i] is not None and r[i] < 10 and A[i] > 0):
            i += 1
            continue
        k = i + 1
        entry, stop = b[k]["o"], b[k]["o"] - 2.5 * A[i]
        j = k
        while True:
            if b[j]["l"] <= stop:
                px = min(stop, b[j]["o"])
                break
            if c[j] > s5[j] or j - k >= 9 or j >= len(b) - 1:
                px = c[j]
                break
            j += 1
        nights = (b[j]["t"].date() - b[k]["t"].date()).days
        gross = px - entry - 2 * COST * entry
        fund = entry * FUNDING / 100 / 365 * nights
        out.append({"d": b[k]["t"].date(), "x": b[j]["t"].date(), "r": (gross - fund) / (2 * A[i]), "r0": gross / (2 * A[i])})
        i = j + 1
    return out


def main():
    syms, src = tickers()
    print("Testing %d shares from %s." % (len(syms), src))
    data = download(syms)
    if not data:
        print("\nCouldn't download prices. Try again in a few minutes.")
        return
    tr = [t for b in data.values() for t in run(b)]
    if not tr:
        print("No trades.")
        return
    first, last = min(t["d"] for t in tr), max(t["d"] for t in tr)
    mid = first + (last - first) / 2
    days = len({t["d"] for t in tr})
    trading_days = (last - first).days / 365.25 * 252
    years = (last - first).days / 365.25
    m = markets.rstats(tr, mid)
    per_day = len(tr) / trading_days

    # how many trades are open at once
    opens = {}
    for t in tr:
        d = t["d"]
        while d <= t["x"]:
            if d.weekday() < 5:
                opens[d] = opens.get(d, 0) + 1
            d += dt.timedelta(days=1)
    avg_open = sum(opens.values()) / max(1, len(opens))
    max_open = max(opens.values())
    from collections import Counter
    busiest, busiest_n = Counter(t["d"] for t in tr).most_common(1)[0]

    print("\n=== RSI(2) dip-buy on %d US shares (%s to %s) ===" % (len(data), first, last))
    print("  Trades:               %d  (about %.1f a day, %.0f a year)" % (m["n"], per_day, m["n"] / years))
    print("  Win rate:             %.0f%%" % (m["win"] * 100))
    print("  Profit per trade:     %+.3fR after costs  (%+.3fR without funding)" % (m["per"], m["per0"]))
    print("  Worst trade:          %+.1fR" % m["worst"])
    print("  Made money in both halves of the data: %s" % ("YES" if m["ok"] else "no"))
    print("  Open at the same time: %.0f on average, %d at the most" % (avg_open, max_open))
    if busiest:
        print("  Busiest day:          %d new trades on %s" % (busiest_n, busiest))
    ys = sorted({t["d"].year for t in tr})
    print("  R made each year: " + ", ".join("%d %+.0f" % (y, sum(t["r"] for t in tr if t["d"].year == y)) for y in ys))
    total = m["total"] * RISK_GBP
    print("\n  At £%d risked per trade: %s in total, about %s a year." % (RISK_GBP, bot.money(total), bot.money(total / years)))

    print("\nVERDICT")
    if m["n"] >= 100 and m["per"] > 0 and m["ok"]:
        print("  PASS: about %.0f trades a day, %.0f%% wins, %+.3fR a trade after costs, profitable in both halves."
              % (per_day, m["win"] * 100, m["per"]))
    else:
        print("  FAIL: not profitable after costs in both halves (%+.3fR a trade)." % m["per"])
    print("\n  Risk warning: up to %d trades can be open at once, mostly in market sell-offs when shares fall together." % max_open)
    print("  Risk per trade must be small enough that %d losers at once is survivable: e.g. 0.2%% of the account." % max_open)
    print("  Uses today's US 500 members (firms that collapsed are missing), so this is an upper estimate.")


if __name__ == "__main__":
    main()
