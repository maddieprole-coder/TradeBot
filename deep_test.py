"""
Deep-corner test: short-term patterns caused by FORCED trading, from academic research.
Uses 2 years of hourly prices from Yahoo (the most Yahoo keeps at hourly detail).

  1. Last-hour momentum  (Gao-Han-Li-Zhou 2018; Baltussen-Da-Lammers-Martens 2021): leveraged ETFs and
     option dealers must trade in the day's direction near the close.
  2. FX fixing reversal  (Krohn-Mueller): the dollar rises into the London 4pm and Tokyo 9:55 fixes, then reverses.
  3. Gotobi days: Japanese firms buy dollars at the Tokyo fix on the 5th/10th/15th/20th/25th/month-end.
  4. Overnight drift (Boyarchenko-Larsen-Whelan): US index futures rise around the European open.
  5. End-of-day reversal (Baltussen-Da-Soebhag): big single-share winners/losers reverse in the last half hour.

Results are in basis points (1bp = 0.01%) per trade. On a £10,000 position 1bp = £1.
Costs are IG-style spread + slippage. This only tests; it never trades.
"""
import datetime as dt
import math
from zoneinfo import ZoneInfo

NY, LDN, TKY = ZoneInfo("America/New_York"), ZoneInfo("Europe/London"), ZoneInfo("Asia/Tokyo")
IDX_ETF = [("US 500", "SPY"), ("Nasdaq", "QQQ"), ("Wall St", "DIA"), ("Russell", "IWM")]
FUT = [("US 500 fut", "ES=F"), ("Nasdaq fut", "NQ=F"), ("Wall St fut", "YM=F")]
# name, symbol, +1 if USD is the base currency (USD/xxx), round-trip cost as fraction
FX = [("EUR/USD", "EURUSD=X", -1, 0.00008), ("GBP/USD", "GBPUSD=X", -1, 0.00010), ("AUD/USD", "AUDUSD=X", -1, 0.00012),
      ("NZD/USD", "NZDUSD=X", -1, 0.00015), ("USD/CAD", "CAD=X", 1, 0.00012), ("USD/CHF", "CHF=X", 1, 0.00017),
      ("USD/JPY", "JPY=X", 1, 0.00008)]
SHARES = ["AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD", "NFLX", "AVGO", "JPM", "XOM", "BA", "COIN", "PLTR"]
COST_IDX, COST_IDX_NIGHT, COST_SHARE = 0.0001, 0.00025, 0.001


def load(sym, tz):
    import yfinance as yf
    df = yf.download(sym, period="730d", interval="1h", progress=False, auto_adjust=True)
    if df is None or df.empty:
        return {}
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    days = {}
    for t, r in df.iterrows():
        o, h, l, c = (float(r[k]) for k in ("Open", "High", "Low", "Close"))
        if not (h >= l > 0 and o > 0 and c > 0) or any(math.isnan(x) for x in (o, c)):
            continue
        t = t.to_pydatetime().astimezone(tz)
        days.setdefault(t.date(), {})[(t.hour, t.minute)] = {"o": o, "c": c}
    return days


def bar(days, d, hour):
    for (h, m), b in days.get(d, {}).items():
        if h == hour:
            return b
    return None


def gotobi(d):
    import calendar
    last = calendar.monthrange(d.year, d.month)[1]
    targets = {5, 10, 15, 20, 25, min(30, last)}
    if d.weekday() >= 5:
        return False
    if d.day in targets:
        return True
    if d.weekday() == 4:  # Friday takes the weekend's gotobi
        return any((d + dt.timedelta(k)).day in targets and (d + dt.timedelta(k)).month == d.month for k in (1, 2))
    return False


R = {}


def add(strategy, day, gross, cost):
    R.setdefault(strategy, []).append((day, gross * 1e4, (gross - cost) * 1e4))


def main():
    print("Downloading 2 years of hourly prices...")
    # 1. last-hour momentum on index ETFs (bars at :30, the 15:30 bar is the last half hour)
    etf = {}
    for name, sym in IDX_ETF:
        etf[sym] = load(sym, NY)
        print("  %-12s %d days" % (name, len(etf[sym])))
        days = sorted(etf[sym])
        for p, d in zip(days, days[1:]):
            pc, b0, b14, last = bar(etf[sym], p, 15), bar(etf[sym], d, 9), bar(etf[sym], d, 14), bar(etf[sym], d, 15)
            if not (pc and b0 and b14 and last):
                continue
            ret = last["c"] / last["o"] - 1
            s1, s2 = b0["c"] / pc["c"] - 1, b14["o"] / pc["c"] - 1
            add("Last-hour momentum: first hour signal", d, ret * (1 if s1 > 0 else -1), COST_IDX)
            add("Last-hour momentum: day-so-far signal", d, ret * (1 if s2 > 0 else -1), COST_IDX)
            if abs(s2) > 0.0075:
                add("Last-hour momentum: big days only (>0.75%)", d, ret * (1 if s2 > 0 else -1), COST_IDX)

    # 5. end-of-day reversal on single shares vs SPY
    spy = etf.get("SPY", {})
    for sym in SHARES:
        s = load(sym, NY)
        print("  %-12s %d days" % (sym, len(s)))
        for d in sorted(s):
            o, b15, so, sb15 = bar(s, d, 9), bar(s, d, 15), bar(spy, d, 9), bar(spy, d, 15)
            if not (o and b15 and so and sb15):
                continue
            excess = (b15["o"] / o["o"] - 1) - (sb15["o"] / so["o"] - 1)
            if abs(excess) > 0.02:
                add("End-of-day reversal, single shares (>2% vs market)", d, (b15["c"] / b15["o"] - 1) * (-1 if excess > 0 else 1), COST_SHARE)

    # 4. overnight drift on index futures (NY time)
    for name, sym in FUT:
        f = load(sym, NY)
        print("  %-12s %d days" % (name, len(f)))
        days = sorted(f)
        for p, d in zip(days, days[1:]):
            b2, b3, b18, b8, pc, ppc = bar(f, d, 2), bar(f, d, 3), bar(f, p, 18), bar(f, d, 8), bar(f, p, 15), None
            if b2 and b3:
                g = b3["c"] / b2["o"] - 1
                add("Overnight: buy 2am, sell 4am New York (Europe opens)", d, g, COST_IDX_NIGHT)
                ip = days.index(p)
                if ip and pc:
                    ppc = bar(f, days[ip - 1], 15)
                if ppc and pc and pc["c"] < ppc["c"] * 0.995:
                    add("Overnight: same, only after a down day (>0.5%)", d, g, COST_IDX_NIGHT)
            if b18 and b8:
                add("Overnight: buy 6pm, sell 9am New York", d, b8["c"] / b18["o"] - 1, COST_IDX_NIGHT)

    # 2/3. FX fixes
    for name, sym, usd_base, cost in FX:
        f = load(sym, LDN)
        print("  %-12s %d days" % (name, len(f)))
        for d in sorted(f):
            if d.weekday() >= 5:
                continue
            a, b, c1, c2 = bar(f, d, 13), bar(f, d, 15), bar(f, d, 16), bar(f, d, 17)
            if a and b:  # long USD into the London fix
                add("London fix: buy dollar 1pm-4pm", d, (b["c"] / a["o"] - 1) * usd_base, cost)
            if c1 and c2 and name != "USD/JPY":  # short USD after the fix (yen excluded, per the paper)
                add("London fix: sell dollar 4pm-6pm", d, -(c2["c"] / c1["o"] - 1) * usd_base, cost)
                if a and b:
                    into = (b["c"] / a["o"] - 1) * usd_base
                    if into > 0.0015:
                        add("London fix: sell dollar 4-6pm, only after it rose >0.15% into fix", d, -(c2["c"] / c1["o"] - 1) * usd_base, cost)
        if name == "USD/JPY":
            t = load(sym, TKY)
            for d in sorted(t):
                if d.weekday() >= 5:
                    continue
                a, b, c1, c2 = bar(t, d, 7), bar(t, d, 9), bar(t, d, 10), bar(t, d, 11)
                if a and b:
                    g = b["c"] / a["o"] - 1
                    add("Tokyo fix: buy USD/JPY 7am-10am Tokyo", d, g, cost * 1.5)
                    if gotobi(d):
                        add("Gotobi: buy USD/JPY 7am-10am Tokyo, gotobi days only", d, g, cost * 1.5)
                if c1 and c2:
                    g = -(c2["c"] / c1["o"] - 1)
                    add("Tokyo fix: sell USD/JPY 10am-noon Tokyo", d, g, cost * 1.5)
                    if gotobi(d):
                        add("Gotobi: sell USD/JPY 10am-noon Tokyo, gotobi days only", d, g, cost * 1.5)

    if not R:
        print("\nCouldn't download prices. Try again later.")
        return
    alld = sorted({d for v in R.values() for d, _, _ in v})
    first, last = alld[0], alld[-1]
    mid = first + (last - first) / 2
    tdays = max(1, sum(1 for n in range((last - first).days + 1) if (first + dt.timedelta(n)).weekday() < 5))
    print("\n=== Results (%s to %s, %d trading days). bp = 0.01%%; on a £10,000 position 1bp = £1 ===" % (first, last, tdays))
    print("  %-62s %6s %6s %5s %8s %8s %6s %7s" % ("Strategy", "Trades", "/day", "Win%", "bp before", "bp after", "t-stat", "Halves"))
    passed = []
    for s, v in R.items():
        n = len(v)
        g = [x[1] for x in v]
        a = [x[2] for x in v]
        mg, ma = sum(g) / n, sum(a) / n
        sd = (sum((x - mg) ** 2 for x in g) / max(1, n - 1)) ** 0.5
        t = mg / sd * n ** 0.5 if sd else 0
        h1 = sum(x[2] for x in v if x[0] < mid)
        h2 = sum(x[2] for x in v if x[0] >= mid)
        ok = h1 > 0 and h2 > 0
        win = sum(1 for x in a if x > 0) / n
        print("  %-62s %6d %6.2f %4.0f%% %+8.2f %+8.2f %6.2f %7s" % (s, n, n / tdays, win * 100, mg, ma, t, "YES" if ok else "no"))
        if n >= 100 and ma > 0 and ok and t >= 2:
            passed.append((s, ma, n / tdays, t))
    print("\n  't-stat' = how unlikely the edge (before costs) is to be luck. Above 2 is the usual bar; with this many")
    print("  strategies tested, about 1 in 20 can pass by luck, so above 3 is safer. 'Halves' = profit after costs")
    print("  in both the first and second year.")
    print("\nVERDICT")
    if passed:
        for s, ma, pd_, t in sorted(passed, key=lambda x: -x[3]):
            print("  CLOSER LOOK  %s: %+.2fbp a trade after costs (= £%.2f on £10,000), %.2f trades a day, t=%.1f" % (s, ma, ma, pd_, t))
    else:
        print("  Nothing passed: no edge after costs that held in both years with t >= 2.")


if __name__ == "__main__":
    main()
