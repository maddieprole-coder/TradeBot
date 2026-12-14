"""
Tune the one strategy that passed (RSI(2) dip-buying) with walk-forward testing, so tuning can't just fit the past.

  Tune on 2008-2013 -> trade 2014-2017 (unseen)
  Tune on 2008-2017 -> trade 2018-2021 (unseen)
  Tune on 2008-2021 -> trade 2022-today (unseen)

The tuned strategy is judged ONLY on the unseen years, against the current settings over the same years.
Also: tune on 2022-today only, then check those settings on 2008-2021, which they never saw.
Entries are 'next morning', with spread, slippage and overnight funding. This only tests; it never trades.
"""
import datetime as dt
import itertools

import bot
import markets
import stocks

RISK_GBP = 50
LEVELS = (5, 10, 15, 20)
EXITS = ("5-day average", "RSI above 50", "RSI above 70")
STOPS = (2.0, 2.5, 3.0, None)
TRENDS = (100, 200)
CURRENT = (10, "5-day average", 2.5, 200)
WINDOWS = [(dt.date(2014, 1, 1), dt.date(2018, 1, 1)), (dt.date(2018, 1, 1), dt.date(2022, 1, 1)), (dt.date(2022, 1, 1), dt.date(2100, 1, 1))]


def run(b, cost, ind, lvl, exit_rule, stop, trend):
    c, s100, s200, s5, r, A = ind
    st = s100 if trend == 100 else s200
    out, i = [], 200
    while i < len(b) - 2:
        if not (st[i] is not None and c[i] > st[i] and r[i] is not None and r[i] < lvl and A[i] > 0):
            i += 1
            continue
        k = i + 1
        entry = b[k]["o"]
        stop_px = entry - stop * A[i] if stop else None
        j = k
        while True:
            if stop_px is not None and b[j]["l"] <= stop_px:
                px = min(stop_px, b[j]["o"])
                break
            done = c[j] > s5[j] if exit_rule == "5-day average" else r[j] > (50 if "50" in exit_rule else 70)
            if done or j - k >= 9 or j >= len(b) - 1:
                px = c[j]
                break
            j += 1
        nights = (b[j]["t"].date() - b[k]["t"].date()).days
        side = cost * entry if cost < 0.05 else cost
        gross = px - entry - 2 * side
        fund = entry * stocks.FUNDING / 100 / 365 * nights
        out.append({"d": b[k]["t"].date(), "r": (gross - fund) / (2 * A[i])})
        i = j + 1
    return out


def summ(tr):
    if not tr:
        return {"n": 0, "per": 0.0, "total": 0.0, "win": 0.0, "worst": 0.0}
    r = [t["r"] for t in tr]
    return {"n": len(r), "per": sum(r) / len(r), "total": sum(r), "win": sum(1 for x in r if x > 0) / len(r), "worst": min(r)}


def name(v):
    return "RSI<%d, sell %s, %s, %d-day trend" % (v[0], v[1], "stop %.1fx" % v[2] if v[2] else "no stop", v[3])


def study(label, data):
    print("\n" + "=" * 100)
    print("UNIVERSE: %s (%d markets)" % (label, len(data)))
    trades = {}
    for v in itertools.product(LEVELS, EXITS, STOPS, TRENDS):
        trades[v] = [t for (b, cost, ind) in data.values() for t in run(b, cost, ind, *v)]
    between = lambda tr, a, z: [t for t in tr if a <= t["d"] < z]

    print("\n  Walk-forward: tune on all earlier years, then trade the next years unseen")
    print("  %-14s %-56s %6s %9s   %s" % ("Unseen years", "Settings picked by tuning", "Trades", "R/trade", "Current settings"))
    tuned_oos, base_oos, picks = [], [], []
    for a, z in WINDOWS:
        train = {v: summ(between(tr, dt.date(2000, 1, 1), a)) for v, tr in trades.items()}
        best = max((v for v in train if train[v]["n"] >= 50), key=lambda v: train[v]["total"])
        picks.append(best)
        t_o, b_o = between(trades[best], a, z), between(trades[CURRENT], a, z)
        tuned_oos += t_o
        base_oos += b_o
        st, sb = summ(t_o), summ(b_o)
        span = "%d-%s" % (a.year, "now" if z.year > 2090 else str(z.year - 1))
        print("  %-14s %-56s %6d %+9.3f   %+.3f" % (span, name(best), st["n"], st["per"], sb["per"]))

    years = sum(((min(z, dt.date.today()) - a).days for a, z in WINDOWS)) / 365.25
    print("\n  All unseen years together (2014 to now):")
    print("  %-22s %6s %8s %6s %9s %8s %8s %12s" % ("", "Trades", "Per year", "Win %", "R/trade", "Total R", "Worst R", "Total £%d/R" % RISK_GBP))
    res = {}
    for lab, tr in (("Tuned (walk-forward)", tuned_oos), ("Current settings", base_oos)):
        m = summ(tr)
        res[lab] = m
        print("  %-22s %6d %8.0f %5.0f%% %+9.3f %+8.0f %+8.1f %12s" % (lab, m["n"], m["n"] / years, m["win"] * 100, m["per"], m["total"], m["worst"], bot.money(m["total"] * RISK_GBP)))

    full = {v: summ(tr) for v, tr in trades.items()}
    final = max((v for v in full if full[v]["n"] >= 50), key=lambda v: full[v]["total"])
    rank = sorted(full, key=lambda v: full[v]["total"], reverse=True)
    print("\n  Top 8 settings over ALL years (for information - this is where overfitting hides):")
    for v in rank[:8]:
        m = full[v]
        print("    %-58s %5d trades  %3.0f%% wins  %+.3fR/trade%s" % (name(v), m["n"], m["win"] * 100, m["per"], "  <- current" if v == CURRENT else ""))
    print("    Current settings rank #%d of %d." % (rank.index(CURRENT) + 1, len(rank)))

    # Recent tuning: tune on 2022-now only, then check those settings on 2008-2021, which they never saw
    R0 = dt.date(2022, 1, 1)
    recent = {v: summ(between(tr, R0, dt.date(2100, 1, 1))) for v, tr in trades.items()}
    rbest = max((v for v in recent if recent[v]["n"] >= 30), key=lambda v: recent[v]["total"])
    print("\n  Tuned on 2022-now only: %s" % name(rbest))
    print("  %-34s %6s %6s %9s %8s" % ("", "Trades", "Win %", "R/trade", "Total R"))
    for lab, v in (("Tuned settings, 2022-now (tuned on)", rbest), ("Current settings, 2022-now", CURRENT)):
        m = recent[v]
        print("  %-34s %6d %5.0f%% %+9.3f %+8.0f" % (lab, m["n"], m["win"] * 100, m["per"], m["total"]))
    old = {v: summ(between(trades[v], dt.date(2000, 1, 1), R0)) for v in (rbest, CURRENT)}
    for lab, v in (("Tuned settings, 2008-2021 (unseen)", rbest), ("Current settings, 2008-2021", CURRENT)):
        m = old[v]
        print("  %-34s %6d %5.0f%% %+9.3f %+8.0f" % (lab, m["n"], m["win"] * 100, m["per"], m["total"]))
    ro, co = old[rbest], old[CURRENT]
    if ro["per"] > 0 and ro["per"] >= co["per"]:
        print("  -> The 2022-now settings ALSO worked on the older years they never saw: a real improvement.")
    elif ro["per"] > 0:
        print("  -> The 2022-now settings still made money on older years, but less than the current settings.")
    else:
        print("  -> The 2022-now settings LOST money on older years: they fit recent luck, not a lasting pattern.")

    # how stable is each setting? count how often each value was picked
    same = len(set(picks)) == 1
    t, c = res["Tuned (walk-forward)"], res["Current settings"]
    print("\n  VERDICT for %s:" % label)
    if t["per"] > c["per"] + 0.005 and t["total"] > c["total"] and t["per"] > 0:
        print("    ADOPT TUNING: on unseen years, tuning made %+.3fR a trade vs %+.3fR for the current settings." % (t["per"], c["per"]))
        print("    Settings to use going forward (best over all years): %s" % name(final))
    else:
        print("    KEEP CURRENT SETTINGS: tuning made %+.3fR a trade on unseen years vs %+.3fR for the current ones." % (t["per"], c["per"]))
        print("    The 'better' settings were fitting the past. %s" % ("" if c["per"] > 0 else "And the current settings lost money on unseen years - don't trade them."))
    print("    Tuning picked %s settings each time%s." % ("the SAME" if same else "DIFFERENT", " (stable - a good sign)" if same else " (unstable - a warning sign)"))
    return t, c, final


def main():
    print("Downloading daily prices...")
    data = {}
    for nm, ysym, ssym, cost in stocks.INDICES + stocks.SHARES:
        b = markets.get(nm, ysym, ssym, 0)
        if b:
            c = [x["c"] for x in b]
            data[nm] = (b, cost, (c, markets.sma(c, 100), markets.sma(c, 200), markets.sma(c, 5), markets.rsi(c, 2), markets.atr(b, 14)))
    if not data:
        print("\nCouldn't download any prices. Try again in a few minutes.")
        return
    idx = {n: data[n] for n, *_ in stocks.INDICES if n in data}
    study("9 stock indices", idx)
    study("all 24 markets", data)
    print("\nPrices are from Yahoo/Stooq, not IG, and IG's costs are estimates, so treat this as a first filter.")


if __name__ == "__main__":
    main()
