"""
Test the scalping strategies from three popular articles, using their own rules, on 5-minute bars
(the last 60 days of free Yahoo data - all Yahoo keeps at this detail).

  investing.co.uk : RSI 30/70, EMA 5/20 cross, stochastic 20/80 (6-pip-style stop, 1:1 target, out within 20 min)
  asktraders.com  : Parabolic SAR flips, stochastic oversold->overbought, price/EMA-50 cross, RSI momentum
  tradealgo.com   : opening range breakout, VWAP reclaim, micro pullback, failed breakdown (US shares, long only)

Day trading only: nothing is held overnight. Costs are IG-style spread + slippage on every trade.
Results are in R (1R = the stop distance) BEFORE and AFTER costs. This only tests; it never trades.
"""
import datetime as dt
from zoneinfo import ZoneInfo

import markets

NY = ZoneInfo("America/New_York")
RISK_GBP = 10
# name, Yahoo symbol, kind, round-trip cost (price units for fx/gold, fraction of price for stocks), pip
MKTS = [
    ("EUR/USD", "EURUSD=X", "fx", 0.00008, 0.0001), ("GBP/USD", "GBPUSD=X", "fx", 0.00012, 0.0001),
    ("USD/JPY", "JPY=X", "fx", 0.010, 0.01), ("Gold", "GC=F", "fx", 0.5, 0.1),
    ("US 500 (SPY)", "SPY", "stock", 0.0001, None), ("Nasdaq (QQQ)", "QQQ", "stock", 0.0001, None),
    ("AAPL", "AAPL", "stock", 0.001, None), ("NVDA", "NVDA", "stock", 0.001, None),
    ("MSFT", "MSFT", "stock", 0.001, None), ("TSLA", "TSLA", "stock", 0.001, None),
]


# ---------------------------------------------------------------- indicators

def ema(x, n):
    k, e, out = 2 / (n + 1), None, []
    for v in x:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def stoch(b, n=14):
    raw = []
    for i in range(len(b)):
        w = b[max(0, i - n + 1):i + 1]
        hh, ll = max(x["h"] for x in w), min(x["l"] for x in w)
        raw.append(50.0 if hh == ll else (b[i]["c"] - ll) / (hh - ll) * 100)
    k = [v if v is not None else 50.0 for v in markets.sma(raw, 3)]
    d = [v if v is not None else 50.0 for v in markets.sma(k, 3)]
    return k, d


def psar(b, step=0.02, mx=0.2):
    out = [None] * len(b)
    if len(b) < 3:
        return out
    up, af, ep, sar = True, step, b[0]["h"], b[0]["l"]
    for i in range(1, len(b)):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, b[i - 1]["l"], b[i - 2]["l"] if i > 1 else b[i - 1]["l"])
            if b[i]["l"] < sar:
                up, sar, ep, af = False, ep, b[i]["l"], step
            elif b[i]["h"] > ep:
                ep, af = b[i]["h"], min(mx, af + step)
        else:
            sar = max(sar, b[i - 1]["h"], b[i - 2]["h"] if i > 1 else b[i - 1]["h"])
            if b[i]["h"] > sar:
                up, sar, ep, af = True, ep, b[i]["h"], step
            elif b[i]["l"] < ep:
                ep, af = b[i]["l"], min(mx, af + step)
        out[i] = (sar, up)
    return out


# ---------------------------------------------------------------- data

def load(sym, kind):
    import yfinance as yf
    df = yf.download(sym, period="60d", interval="5m", progress=False, auto_adjust=True)
    if df is None or df.empty:
        return []
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    out = []
    for t, r in df.iterrows():
        if not (r["High"] >= r["Low"] > 0):
            continue
        t = t.to_pydatetime()
        loc = t.astimezone(NY) if kind == "stock" else t.astimezone(dt.timezone.utc)
        if kind == "stock" and not (dt.time(9, 30) <= loc.time() < dt.time(16, 0)):
            continue
        out.append({"t": loc, "o": float(r["Open"]), "h": float(r["High"]), "l": float(r["Low"]), "c": float(r["Close"]),
                    "v": float(r.get("Volume", 0) or 0)})
    return out


# ---------------------------------------------------------------- simulation

def in_window(t, kind):
    if kind == "stock":
        return dt.time(9, 35) <= t.time() < dt.time(15, 30)
    return dt.time(7, 0) <= t.time() < dt.time(16, 0) and t.weekday() < 5


def last_bar_of_day(b, i, kind):
    if i + 1 >= len(b) or b[i + 1]["t"].date() != b[i]["t"].date():
        return True
    return kind != "stock" and b[i + 1]["t"].time() >= dt.time(16, 0)


def simulate(b, kind, cost, signals, A=None):
    """signals: list of (i, dir, stop_price, target_price or None, max_bars, exit_fn or None). Enter next bar open."""
    out, busy_until = [], -1
    for i, d, stop, target, max_bars, exit_fn in signals:
        k = i + 1
        if i <= busy_until or k >= len(b) or b[k]["t"].date() != b[i]["t"].date():
            continue
        entry = b[k]["o"]
        risk = (entry - stop) * d
        if risk <= 0 or (A and A[i] and risk < 0.3 * A[i]):  # stop too tight to be real: skip
            continue
        j, px = k, None
        while True:
            x = b[j]
            if (d == 1 and x["l"] <= stop) or (d == -1 and x["h"] >= stop):
                px = min(stop, x["o"]) if d == 1 else max(stop, x["o"])
                break
            if target is not None and ((d == 1 and x["h"] >= target) or (d == -1 and x["l"] <= target)):
                px = target
                break
            if (exit_fn and exit_fn(j)) or j - k + 1 >= max_bars or last_bar_of_day(b, j, kind):
                px = x["c"]
                break
            j += 1
        c = cost * entry if kind == "stock" else cost
        gross = (px - entry) * d
        out.append({"day": b[k]["t"].date(), "r0": gross / risk, "r": (gross - c) / risk})
        busy_until = j
    return out


# ---------------------------------------------------------------- strategies

def strategies(b, kind, pip):
    c = [x["c"] for x in b]
    A = markets.atr(b, 14)
    r14 = markets.rsi(c, 14)
    e5, e9, e20, e50 = ema(c, 5), ema(c, 9), ema(c, 20), ema(c, 50)
    k, dd = stoch(b)
    sar = psar(b)
    fixed = (6 * pip) if pip else None  # investing.co.uk: 6-pip stop on fx; 1x ATR elsewhere
    S = {n: [] for n in ("RSI 30/70 (investing)", "EMA 5/20 cross (investing)", "Stochastic 20/80 (investing)",
                         "Parabolic SAR (asktraders)", "Stochastic swing (asktraders)", "EMA-50 cross (asktraders)",
                         "RSI momentum (asktraders)")}
    for i in range(60, len(b) - 1):
        if not in_window(b[i]["t"], kind) or r14[i] is None or r14[i - 1] is None:
            continue
        px, a = c[i], A[i]
        sd = fixed or a
        # investing.co.uk: 1:1 target, close within 20 minutes
        if r14[i - 1] < 30 <= r14[i]:
            S["RSI 30/70 (investing)"].append((i, 1, px - sd, px + sd, 4, None))
        if r14[i - 1] > 70 >= r14[i]:
            S["RSI 30/70 (investing)"].append((i, -1, px + sd, px - sd, 4, None))
        if e5[i - 1] <= e20[i - 1] and e5[i] > e20[i]:
            S["EMA 5/20 cross (investing)"].append((i, 1, px - sd, px + sd, 4, None))
        if e5[i - 1] >= e20[i - 1] and e5[i] < e20[i]:
            S["EMA 5/20 cross (investing)"].append((i, -1, px + sd, px - sd, 4, None))
        if k[i - 1] <= dd[i - 1] and k[i] > dd[i] and k[i] < 20:
            S["Stochastic 20/80 (investing)"].append((i, 1, px - sd, px + sd, 4, None))
        if k[i - 1] >= dd[i - 1] and k[i] < dd[i] and k[i] > 80:
            S["Stochastic 20/80 (investing)"].append((i, -1, px + sd, px - sd, 4, None))
        # asktraders
        if sar[i] and sar[i - 1] and sar[i][1] != sar[i - 1][1]:
            d = 1 if sar[i][1] else -1
            S["Parabolic SAR (asktraders)"].append((i, d, sar[i][0], None, 24, (lambda j, d=d: sar[j] is not None and (1 if sar[j][1] else -1) != d)))
        if k[i - 1] < 20 <= k[i]:
            lo = min(x["l"] for x in b[i - 5:i + 1])
            S["Stochastic swing (asktraders)"].append((i, 1, lo - 0.1 * a, None, 24, lambda j: k[j] > 80))
        if k[i - 1] > 80 >= k[i]:
            hi = max(x["h"] for x in b[i - 5:i + 1])
            S["Stochastic swing (asktraders)"].append((i, -1, hi + 0.1 * a, None, 24, lambda j: k[j] < 20))
        if c[i - 1] <= e50[i - 1] and c[i] > e50[i]:
            S["EMA-50 cross (asktraders)"].append((i, 1, px - 2 * a, None, 48, lambda j: c[j] < e50[j]))
        if c[i - 1] >= e50[i - 1] and c[i] < e50[i]:
            S["EMA-50 cross (asktraders)"].append((i, -1, px + 2 * a, None, 48, lambda j: c[j] > e50[j]))
        if r14[i - 1] > 50 >= r14[i]:
            S["RSI momentum (asktraders)"].append((i, -1, px + 1.5 * a, None, 12, lambda j: r14[j] is not None and r14[j] < 30))
        if r14[i - 1] < 50 <= r14[i]:
            S["RSI momentum (asktraders)"].append((i, 1, px - 1.5 * a, None, 12, lambda j: r14[j] is not None and r14[j] > 70))

    if kind == "stock":  # tradealgo setups: US shares, long only
        for n in ("Opening range breakout (tradealgo)", "VWAP reclaim (tradealgo)", "Micro pullback (tradealgo)", "Failed breakdown (tradealgo)"):
            S[n] = []
        days = {}
        for i, x in enumerate(b):
            days.setdefault(x["t"].date(), []).append(i)
        dlist = sorted(days)
        for n_day, day in enumerate(dlist):
            idx = days[day]
            if len(idx) < 10:
                continue
            o = idx[0]
            orh, orl = b[o]["h"], b[o]["l"]
            pdl = min(b[i]["l"] for i in days[dlist[n_day - 1]]) if n_day else None
            pv = vv = 0.0
            below = 0
            done_orb = False
            for i in idx:
                x = b[i]
                tp = (x["h"] + x["l"] + x["c"]) / 3
                pv += tp * max(x["v"], 1)
                vv += max(x["v"], 1)
                vwap = pv / vv
                t = x["t"].time()
                if i == o or i + 1 >= len(b):
                    continue
                if not done_orb and t < dt.time(10, 30) and x["c"] > orh:
                    S["Opening range breakout (tradealgo)"].append((i, 1, orl, x["c"] + 2 * (orh - orl), 30, lambda j: b[j]["t"].time() >= dt.time(12, 0)))
                    done_orb = True
                if x["c"] < vwap:
                    below += 1
                else:
                    if below >= 3 and t < dt.time(15, 30):
                        S["VWAP reclaim (tradealgo)"].append((i, 1, min(x["l"], vwap) - 0.0002 * x["c"], x["c"] * 1.002, 6, None))
                    below = 0
                if i - o >= 6 and t < dt.time(15, 30):
                    hi12 = max(b[m]["h"] for m in range(max(o, i - 12), i - 1))
                    pull = b[i - 1]["h"] < b[i - 2]["h"]
                    if c[i] > e9[i] > e20[i] and pull and x["h"] > b[i - 1]["h"] and b[i - 1]["l"] > e20[i] and hi12 > x["c"]:
                        lo = min(b[i - 1]["l"], x["l"])
                        S["Micro pullback (tradealgo)"].append((i, 1, lo, x["c"] + 1.5 * (x["c"] - lo), 6, None))
                if pdl and t < dt.time(15, 0) and x["l"] < pdl < x["c"]:
                    S["Failed breakdown (tradealgo)"].append((i, 1, x["l"], x["c"] + 2 * (x["c"] - x["l"]), 12, None))
    return S


# ---------------------------------------------------------------- report

def main():
    print("Downloading 5-minute prices (last 60 days)...")
    res = {}
    first = last = None
    for name, sym, kind, cost, pip in MKTS:
        try:
            b = load(sym, kind)
        except Exception as e:
            print("  %-13s failed: %s" % (name, str(e)[:60]))
            continue
        if len(b) < 500:
            print("  %-13s not enough data" % name)
            continue
        print("  %-13s %d bars (%s to %s)" % (name, len(b), b[0]["t"].date(), b[-1]["t"].date()))
        first = min(first or b[0]["t"].date(), b[0]["t"].date())
        last = max(last or b[-1]["t"].date(), b[-1]["t"].date())
        A = markets.atr(b, 14)
        for s, sig in strategies(b, kind, pip).items():
            res.setdefault(s, []).extend((name, t) for t in simulate(b, kind, cost, sig, A))
    if not res:
        print("\nCouldn't download prices. Try again in a few minutes.")
        return
    mid = first + (last - first) / 2
    tdays = max(1, sum(1 for n in range((last - first).days + 1) if (first + dt.timedelta(n)).weekday() < 5))

    print("\n=== Results, all markets together (%s to %s, %d trading days) ===" % (first, last, tdays))
    print("  %-36s %6s %7s %6s %10s %10s %10s %7s" % ("Strategy", "Trades", "Per day", "Win %", "R before", "R after", "£%d/trade" % RISK_GBP, "Halves"))
    passed = []
    for s, lst in res.items():
        tr = [t for _, t in lst]
        if not tr:
            print("  %-36s %6d" % (s, 0))
            continue
        n = len(tr)
        r0 = sum(t["r0"] for t in tr) / n
        r = sum(t["r"] for t in tr) / n
        win = sum(1 for t in tr if t["r"] > 0) / n
        h1 = [t["r"] for t in tr if t["day"] < mid]
        h2 = [t["r"] for t in tr if t["day"] >= mid]
        ok = bool(h1 and h2 and sum(h1) > 0 and sum(h2) > 0)
        print("  %-36s %6d %7.1f %5.0f%% %+10.3f %+10.3f %10s %7s" % (s, n, n / tdays, win * 100, r0, r, ("%+.2f" % (r * RISK_GBP)), "YES" if ok else "no"))
        if n >= 100 and r > 0 and ok:
            passed.append((s, r, n / tdays))
    print("\n  'R before' = edge with zero costs. 'R after' = after IG-style spread and slippage. '£%d/trade' = average" % RISK_GBP)
    print("  result per trade when risking £%d. 'Halves' = made money in both the first and second 30 days." % RISK_GBP)

    print("\nVERDICT")
    if passed:
        for s, r, pd_ in passed:
            print("  CLOSER LOOK  %s: %+.3fR a trade after costs, %.1f trades a day, profitable in both halves." % (s, r, pd_))
        print("  Only 60 days and 11 strategies tested, so a pass here can still be luck. It would need a longer test")
        print("  (e.g. collecting IG 5-minute data for several months) before trusting it.")
    else:
        print("  None of the 11 article strategies made money after costs in both halves.")
    print("  Compare 'R before' with 'R after' to see how much of each strategy's edge the spread takes.")


if __name__ == "__main__":
    main()
