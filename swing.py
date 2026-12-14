"""
Test three high-win-rate swing strategies on years of daily prices from your IG DEMO account.

  python swing.py             Download daily prices (first time) and test.
  python swing.py --offline   Re-test on the prices already downloaded.

All three are long-only (buy, then sell) and hold for days, so IG's spread is a small part of each trade.
Costs included: spread, slippage, and IG's overnight funding charge for every night a trade is held.
This is a test only. Nothing here places trades, and past results don't promise future ones.
"""
import csv
import datetime as dt
import os
import sys

import bot

HERE = bot.HERE
OPTS = {"SPREAD_MIN_POINTS": "1", "SLIPPAGE_POINTS": "1", "FUNDING_LONG_PCT": "6.5", "DAILY_HISTORY_POINTS": "1500"}


def options():
    d = dict(OPTS)
    if os.path.exists(bot.SETTINGS_FILE):
        d.update({k: v for k, v in bot.read_kv(bot.SETTINGS_FILE).items() if k in OPTS or k in ("EPIC", "STAKE")})
    return d


def cache_path(epic):
    return os.path.join(HERE, "prices_DAY_" + epic.replace(".", "_") + ".csv")


def day_of(t):
    return (t + dt.timedelta(hours=12)).date()  # IG stamps daily bars near midnight; this lands on the trading day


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


# ---------------------------------------------------------------- strategies: each returns (entry_index, exit_index) pairs

def rsi2(b, c):
    s200, s5, r = sma(c, 200), sma(c, 5), rsi(c, 2)
    out, i = [], 200
    while i < len(b) - 1:
        if c[i] > s200[i] and r[i] is not None and r[i] < 10:
            j = i + 1
            while j < len(b) - 1 and c[j] <= s5[j] and j - i < 10:  # sell on the first close above the 5-day average
                j += 1
            out.append((i, j))
            i = j + 1
        else:
            i += 1
    return out


def ibs(b, c):
    s200 = sma(c, 200)
    val = [(x["c"] - x["l"]) / (x["h"] - x["l"]) if x["h"] > x["l"] else 0.5 for x in b]
    out, i = [], 200
    while i < len(b) - 1:
        if c[i] > s200[i] and val[i] < 0.2:
            j = i + 1
            while j < len(b) - 1 and val[j] <= 0.8 and j - i < 5:  # sell when it closes near the day's high
                j += 1
            out.append((i, j))
            i = j + 1
        else:
            i += 1
    return out


def turn_of_month(b, c):
    months = {}
    for i, x in enumerate(b):
        d = day_of(x["t"])
        months.setdefault((d.year, d.month), []).append(i)
    keys = sorted(months)
    out = []
    for k, nk in zip(keys, keys[1:]):
        cur, nxt = months[k], months[nk]
        if len(cur) >= 2 and len(nxt) >= 3:
            out.append((cur[-2], nxt[2]))  # buy at the close 2 trading days before month end, sell at the 3rd day's close
    return out[1:]  # the first month may be partial


STRATS = [("RSI(2) dip-buy", rsi2), ("IBS close-near-low", ibs), ("Turn of the month", turn_of_month)]


# ---------------------------------------------------------------- test

def trades_for(b, pairs, o, next_open=False):
    out = []
    for i, j in pairs:
        if next_open:
            if i + 1 > j:
                continue
            entry, ed = b[i + 1]["o"], day_of(b[i + 1]["t"])
        else:
            entry, ed = b[i]["c"], day_of(b[i]["t"])
        xd = day_of(b[j]["t"])
        nights = max(0, (xd - ed).days)
        cost = max(b[i]["spread"], o["spread_min"]) + o["slip"]
        funding = entry * o["funding"] / 100 / 365 * nights
        out.append({"d": ed, "pts": b[j]["c"] - entry - cost - funding, "nights": nights, "funding": funding})
    return out


def stats(tr):
    if not tr:
        return None
    p = [t["pts"] for t in tr]
    w = [x for x in p if x > 0]
    months = {}
    for t in tr:
        months[(t["d"].year, t["d"].month)] = months.get((t["d"].year, t["d"].month), 0) + t["pts"]
    return {"n": len(p), "win": len(w) / len(p), "per": sum(p) / len(p), "total": sum(p), "worst": min(p),
            "green_m": sum(1 for v in months.values() if v > 0) / len(months),
            "nights": sum(t["nights"] for t in tr) / len(tr), "fund": sum(t["funding"] for t in tr) / len(tr)}


def main(offline):
    o = options()
    epic, stake = o.get("EPIC", bot.DEFAULTS["EPIC"]), float(o.get("STAKE", "1"))
    opt = {"spread_min": float(o["SPREAD_MIN_POINTS"]), "slip": float(o["SLIPPAGE_POINTS"]), "funding": float(o["FUNDING_LONG_PCT"])}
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
    first, last = day_of(b[0]["t"]), day_of(b[-1]["t"])
    mid = first + (last - first) / 2
    print("\nTesting on %d trading days of %s (%s to %s)." % (len(b), epic, first.strftime("%b %Y"), last.strftime("%b %Y")))
    print("Costs per trade: spread (at least %g pt) + %g pt slippage + overnight funding at %g%% a year.\n"
          % (opt["spread_min"], opt["slip"], opt["funding"]))

    hdr = "  %-36s %6s %6s %9s %8s %8s %9s %12s"
    row = "  %-36s %6d %5.0f%% %9.2f %8.1f %7.0f%% %9s %12s"
    print(hdr % ("Strategy", "Trades", "Win %", "Pts/trade", "Worst", "Green mo", "Total £%g" % stake, "Both halves"))
    print("  " + "-" * 102)
    results = {}
    for name, fn in STRATS:
        pairs = fn(b, c)
        for label, nxt in (("", False), (" (buy next morning)", True)):
            tr = trades_for(b, pairs, opt, nxt)
            m = stats(tr)
            if not m:
                print("  %-36s %6d" % (name + label, 0))
                continue
            h1, h2 = stats([t for t in tr if t["d"] < mid]), stats([t for t in tr if t["d"] >= mid])
            ok = bool(h1 and h2 and h1["per"] > 0 and h2["per"] > 0)
            print(row % (name + label, m["n"], m["win"] * 100, m["per"], m["worst"], m["green_m"] * 100,
                         bot.money(m["total"] * stake), "YES" if ok else "no"))
            if not nxt:
                results[name] = (m, ok, tr)

    years = sorted({t["d"].year for _, (_, _, tr) in results.items() for t in tr})
    print("\nPoints made each year (after all costs):")
    print("  %-6s" % "Year" + "".join("%22s" % n for n in results))
    for y in years:
        print("  %-6d" % y + "".join("%22.0f" % sum(t["pts"] for t in tr if t["d"].year == y) for _, (_, _, tr) in results.items()))

    print("\nVERDICT")
    passed = [n for n, (m, ok, _) in results.items() if m["n"] >= 30 and m["per"] > 0 and ok]
    for n, (m, ok, _) in results.items():
        if n in passed:
            print("  PASS  %s: %+.1f points a trade, %.0f%% wins, made money in both halves." % (n, m["per"], m["win"] * 100))
        elif m["n"] < 30:
            print("  ?     %s: only %d trades - too few to judge." % (n, m["n"]))
        else:
            print("  FAIL  %s: %+.1f points a trade%s." % (n, m["per"], "" if m["per"] <= 0 else ", but lost money in one half"))
        print("        Average hold %.1f nights; overnight funding cost %.1f points a trade. Worst single trade %.0f points." % (m["nights"], m["fund"], m["worst"]))
    if passed:
        print("\n  Next step: run the passing strategy on DEMO for at least a month before trusting it.")
        print("  The 'buy next morning' row shows whether it still works if your order fills later than planned.")
    else:
        print("\n  None passed. Don't trade these on this market with these costs.")
    print("\n  High win rates usually come with occasional big losses - check the Worst column before trusting any of them.")


if __name__ == "__main__":
    try:
        main("--offline" in sys.argv)
    except bot.IGError as e:
        print("\nIG problem:", e)
