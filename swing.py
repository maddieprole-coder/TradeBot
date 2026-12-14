"""
Test high-win-rate swing strategies on years of daily prices from your IG DEMO account.
Upgraded with:
  1. Upward-sloping 200-SMA regime filter (avoids rolling-over bear markets)
  2. ATR(14) catastrophe stop-loss (cuts -189 pt tail losses)
  3. Volatility-normalized R-multiples (£50/R risk sizing) alongside raw points

  python swing.py             Download daily prices (first time) and test.
  python swing.py --offline   Re-test on the prices already downloaded.
"""
import csv
import datetime as dt
import os
import sys

import bot

HERE = bot.HERE
OPTS = {
    "SPREAD_MIN_POINTS": "1",
    "SLIPPAGE_POINTS": "1",
    "FUNDING_LONG_PCT": "6.5",
    "DAILY_HISTORY_POINTS": "1500",
    "RISK_GBP": "50",        # Fixed £ risk per trade for ATR-normalized R sizing
    "STOP_ATR_MULT": "2.5",  # Catastrophe stop distance in ATR(14) multiples
}


def options():
    d = dict(OPTS)
    if os.path.exists(bot.SETTINGS_FILE):
        d.update({k: v for k, v in bot.read_kv(bot.SETTINGS_FILE).items() if k in OPTS or k in ("EPIC", "STAKE")})
    return d


def cache_path(epic):
    return os.path.join(HERE, "prices_DAY_" + epic.replace(".", "_") + ".csv")


def day_of(t):
    return (t + dt.timedelta(hours=12)).date()


# ---------------------------------------------------------------- indicators

def sma(c, n):
    out, run = [None] * len(c), 0.0
    for i, v in enumerate(c):
        run += v
        if i >= n:
            run -= c[i - n]
        if i >= n - 1:
            out[i] = run / n
    return out


def atr(b, n=14):
    out = [None] * len(b)
    trs = []
    for i in range(len(b)):
        if i == 0:
            tr = b[i]["h"] - b[i]["l"]
        else:
            pc = b[i - 1]["c"]
            tr = max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - pc), abs(b[i]["l"] - pc))
        trs.append(tr)
        if i == n - 1:
            out[i] = sum(trs) / n
        elif i >= n:
            out[i] = (out[i - 1] * (n - 1) + tr) / n
    return out


def rsi(c, n):
    out = [None] * len(c)
    ag = al = 0.0
    for i in range(1, len(c)):
        ch = c[i] - c[i - 1]
        up, dn = max(ch, 0.0), max(-ch, 0.0)
        if i <= n:
            ag += up / n
            al += dn / n
            if i < n:
                continue
        else:
            ag = (ag * (n - 1) + up) / n
            al = (al * (n - 1) + dn) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def in_uptrend(c, s200, i):
    """Price above 200-SMA AND 200-SMA rising over the last 10 trading days."""
    if i < 210 or s200[i] is None or s200[i - 10] is None:
        return False
    return c[i] > s200[i] and s200[i] > s200[i - 10]


# ---------------------------------------------------------------- strategies
# Returns list of (entry_index, exit_index, stop_atr_mult_or_None)

def rsi2_baseline(b, c):
    s200, s5, r = sma(c, 200), sma(c, 5), rsi(c, 2)
    out, i = [], 200
    while i < len(b) - 1:
        if c[i] > s200[i] and r[i] is not None and r[i] < 10:
            j = i + 1
            while j < len(b) - 1 and c[j] <= s5[j] and j - i < 10:
                j += 1
            out.append((i, j, None))
            i = j + 1
        else:
            i += 1
    return out


def rsi2_upgraded(b, c, stop_mult=2.5):
    """Upward-sloping 200-SMA + deeper oversold filter (RSI(2) < 8) + ATR catastrophe stop."""
    s200, s5, r = sma(c, 200), sma(c, 5), rsi(c, 2)
    out, i = [], 210
    while i < len(b) - 1:
        if in_uptrend(c, s200, i) and r[i] is not None and r[i] < 8 and c[i] < c[i - 1]:
            j = i + 1
            while j < len(b) - 1 and c[j] <= s5[j] and j - i < 8:
                j += 1
            out.append((i, j, stop_mult))
            i = j + 1
        else:
            i += 1
    return out


def ibs_upgraded(b, c, stop_mult=2.5):
    """Upward-sloping 200-SMA + IBS < 0.2 + ATR catastrophe stop."""
    s200 = sma(c, 200)
    val = [(x["c"] - x["l"]) / (x["h"] - x["l"]) if x["h"] > x["l"] else 0.5 for x in b]
    out, i = [], 210
    while i < len(b) - 1:
        if in_uptrend(c, s200, i) and val[i] < 0.2:
            j = i + 1
            while j < len(b) - 1 and val[j] <= 0.8 and j - i < 5:
                j += 1
            out.append((i, j, stop_mult))
            i = j + 1
        else:
            i += 1
    return out


def rsi2_ibs_combo(b, c, stop_mult=2.5):
    """High-conviction confluence: uptrend + RSI(2) < 15 AND IBS < 0.25."""
    s200, s5, r = sma(c, 200), sma(c, 5), rsi(c, 2)
    val = [(x["c"] - x["l"]) / (x["h"] - x["l"]) if x["h"] > x["l"] else 0.5 for x in b]
    out, i = [], 210
    while i < len(b) - 1:
        if in_uptrend(c, s200, i) and r[i] is not None and r[i] < 15 and val[i] < 0.25:
            j = i + 1
            while j < len(b) - 1 and c[j] <= s5[j] and j - i < 8:
                j += 1
            out.append((i, j, stop_mult))
            i = j + 1
        else:
            i += 1
    return out


# ---------------------------------------------------------------- backtest engine

def trades_for(b, a14, setups, o, next_open=False):
    out = []
    for i, j, stop_mult in setups:
        if next_open:
            if i + 1 > j:
                continue
            start_idx = i + 1
            entry, ed = b[start_idx]["o"], day_of(b[start_idx]["t"])
        else:
            start_idx = i
            entry, ed = b[i]["c"], day_of(b[i]["t"])

        unit_atr = a14[i] or (b[i]["h"] - b[i]["l"]) or 10.0
        stop_dist = (stop_mult * unit_atr) if stop_mult else (2.5 * unit_atr)
        stop_price = (entry - stop_dist) if stop_mult else None

        exit_idx = j
        exit_price = b[j]["c"]
        stopped = False

        # Simulate intraday stop-loss check from the day after entry up to planned exit
        if stop_price is not None:
            for k in range(start_idx + 1, j + 1):
                if b[k]["o"] <= stop_price:
                    # Gapped below stop at open
                    exit_idx = k
                    exit_price = b[k]["o"]
                    stopped = True
                    break
                if b[k]["l"] <= stop_price:
                    exit_idx = k
                    exit_price = stop_price
                    stopped = True
                    break

        xd = day_of(b[exit_idx]["t"])
        nights = max(0, (xd - ed).days)
        cost = max(b[i]["spread"], o["spread_min"]) + o["slip"]
        funding = entry * o["funding"] / 100 / 365 * nights
        net_pts = exit_price - entry - cost - funding
        r_mult = net_pts / stop_dist

        out.append({
            "d": ed,
            "pts": net_pts,
            "r": r_mult,
            "nights": nights,
            "funding": funding,
            "stopped": stopped,
        })
    return out


def stats(tr):
    if not tr:
        return None
    p = [t["pts"] for t in tr]
    rs = [t["r"] for t in tr]
    w = [x for x in p if x > 0]
    months = {}
    for t in tr:
        months[(t["d"].year, t["d"].month)] = months.get((t["d"].year, t["d"].month), 0) + t["r"]
    return {
        "n": len(p),
        "win": len(w) / len(p),
        "per_pts": sum(p) / len(p),
        "per_r": sum(rs) / len(rs),
        "total_pts": sum(p),
        "total_r": sum(rs),
        "worst_pts": min(p),
        "worst_r": min(rs),
        "green_m": sum(1 for v in months.values() if v > 0) / len(months),
        "nights": sum(t["nights"] for t in tr) / len(tr),
        "fund": sum(t["funding"] for t in tr) / len(tr),
        "stops": sum(1 for t in tr if t["stopped"]),
    }


def main(offline):
    o = options()
    epic = o.get("EPIC", bot.DEFAULTS["EPIC"])
    risk_gbp = float(o.get("RISK_GBP", "50"))
    stop_mult = float(o.get("STOP_ATR_MULT", "2.5"))
    opt = {
        "spread_min": float(o["SPREAD_MIN_POINTS"]),
        "slip": float(o["SLIPPAGE_POINTS"]),
        "funding": float(o["FUNDING_LONG_PCT"]),
    }

    path = cache_path(epic)
    b = bot.load_bars(path)
    if not offline:
        ig = bot.IG(bot.load_login())
        print("Logging in to IG demo...")
        ig.login()
        if b:
            print("Fetching new daily prices since %s..." % day_of(b[-1]["t"]))
            new = ig.prices(epic, start=b[-1]["t"], resolution="DAY")
        else:
            print("Downloading the last %s daily bars for %s (first time only)..." % (o["DAILY_HISTORY_POINTS"], epic))
            new = ig.prices(epic, max_points=int(o["DAILY_HISTORY_POINTS"]), resolution="DAY")
        m = {day_of(x["t"]): x for x in b}
        m.update({day_of(x["t"]): x for x in new})
        b = [m[k] for k in sorted(m)]
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_utc", "open", "high", "low", "close", "spread"])
            for x in b:
                w.writerow([x["t"].strftime("%Y-%m-%dT%H:%M:%S"), x["o"], x["h"], x["l"], x["c"], x["spread"]])

    if len(b) < 400:
        print("Not enough daily history (%d days). Need at least 400." % len(b))
        return

    c = [x["c"] for x in b]
    a14 = atr(b, 14)
    first, last = day_of(b[0]["t"]), day_of(b[-1]["t"])
    mid = first + (last - first) / 2

    strats = [
        ("RSI(2) baseline (no stop)", lambda b, c: rsi2_baseline(b, c)),
        ("RSI(2) upgraded (slope + stop)", lambda b, c: rsi2_upgraded(b, c, stop_mult)),
        ("IBS upgraded (slope + stop)", lambda b, c: ibs_upgraded(b, c, stop_mult)),
        ("RSI(2) + IBS combo (slope + stop)", lambda b, c: rsi2_ibs_combo(b, c, stop_mult)),
    ]

    print("\nTesting on %d trading days of %s (%s to %s)." % (len(b), epic, first.strftime("%b %Y"), last.strftime("%b %Y")))
    print("Costs: min %g pt spread + %g pt slip + %g%% annual funding. Risk unit: £%g/R (stop = %gx ATR).\n"
          % (opt["spread_min"], opt["slip"], opt["funding"], risk_gbp, stop_mult))

    hdr = "  %-36s %6s %6s %8s %8s %8s %10s %10s"
    row = "  %-36s %6d %5.0f%% %+7.2fR %+7.2fR %+7.1f %10s %10s"
    print(hdr % ("Strategy", "Trades", "Win %", "R/trade", "Worst R", "Pts/tr", "Total £%g/R" % risk_gbp, "Halves"))
    print("  " + "-" * 102)

    results = {}
    for name, fn in strats:
        setups = fn(b, c)
        for label, nxt in (("", False), (" (next morning)", True)):
            tr = trades_for(b, a14, setups, opt, nxt)
            m = stats(tr)
            if not m:
                continue
            h1, h2 = stats([t for t in tr if t["d"] < mid]), stats([t for t in tr if t["d"] >= mid])
            ok = bool(h1 and h2 and h1["per_r"] > 0 and h2["per_r"] > 0)
            print(row % (
                name + label, m["n"], m["win"] * 100, m["per_r"], m["worst_r"],
                m["per_pts"], bot.money(m["total_r"] * risk_gbp), "YES" if ok else "no"
            ))
            if not nxt:
                results[name] = (m, ok, tr)

    years = sorted({t["d"].year for _, (_, _, tr) in results.items() for t in tr})
    print("\nR-multiples made each year (1R = £%g, volatility-normalized):" % risk_gbp)
    print("  %-6s" % "Year" + "".join("%32s" % n[:30] for n in results))
    for y in years:
        print("  %-6d" % y + "".join("%32.1f" % sum(t["r"] for t in tr if t["d"].year == y) for _, (_, _, tr) in results.items()))

    print("\nVERDICT")
    passed = [n for n, (m, ok, _) in results.items() if m["n"] >= 30 and m["per_r"] > 0 and ok]
    for n, (m, ok, _) in results.items():
        tag = "PASS" if n in passed else "FAIL"
        print("  %-5s %s: %+.2fR/trade (%+.1f pts), %.0f%% wins, worst %.2fR (%.0f pts), stops hit: %d"
              % (tag, n, m["per_r"], m["per_pts"], m["win"] * 100, m["worst_r"], m["worst_pts"], m["stops"]))


if __name__ == "__main__":
    try:
        main("--offline" in sys.argv)
    except bot.IGError as e:
        print("\nIG problem:", e)
