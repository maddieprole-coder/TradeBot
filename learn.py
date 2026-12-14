"""
Learn from the stock-market results the honest way (walk-forward test):
  1. Try a fixed set of RSI(2) improvements, including a 'perfect storm' where several signals line up, on the EARLY years only (2008 to mid-2017) and pick the best.
  2. Check that pick on the LATER years (mid-2017 to today), which it never saw, against the current rules.
  3. Check whether the markets that did best early kept doing best later (if not, picking markets is luck).
Entries are 'next morning' (matching how the bot will trade), with spread, slippage and overnight funding.
This only tests; it never trades.
"""
import datetime as dt
import itertools

import bot
import markets
import stocks

SPLIT = dt.date(2017, 7, 1)
RISK_GBP = 50
# Entry filters, each with published research behind it. Every version also needs: uptrend (above the 200-day
# average) and a sharp dip (RSI(2) below 10, or below 5 for 'Deeper dip').
FILTERS = ("RSI(2) alone", "Deeper dip (RSI<5)", "+ close near low", "+ 3 down days", "+ fear spike",
           "+ turn of month", "Perfect storm (2+ extras)", "Perfect storm (3+ extras)")
EXITS = ("5-day average", "RSI above 70")
STOPS = (2.5,)                        # the stop kept the profit and cut the worst losses on indices
BASE = ("RSI(2) alone", "5-day average", 2.5)  # the rules that passed


def extras(b, ind, i, fear):
    """How many of the four extra signals are on at day i."""
    c = ind[0]
    x = b[i]
    near_low = x["h"] > x["l"] and (x["c"] - x["l"]) / (x["h"] - x["l"]) < 0.3
    down3 = i >= 3 and c[i] < c[i - 1] < c[i - 2] < c[i - 3]
    scared = fear.get(x["t"].date(), False)
    tom = ind[5][i]
    return {"+ close near low": near_low, "+ 3 down days": down3, "+ fear spike": scared, "+ turn of month": tom}


def entry_ok(b, ind, i, filt, fear):
    c, s200, s5, r, A, _ = ind
    if not (s200[i] is not None and c[i] > s200[i] and r[i] is not None):
        return False
    if filt == "Deeper dip (RSI<5)":
        return r[i] < 5
    if r[i] >= 10:
        return False
    if filt == "RSI(2) alone":
        return True
    e = extras(b, ind, i, fear)
    if filt.startswith("Perfect storm"):
        return sum(e.values()) >= (2 if "2+" in filt else 3)
    return e[filt]


def month_edges(b):
    """True on the last 3 and first 3 trading days of each month."""
    pos = {}
    for i, x in enumerate(b):
        pos.setdefault((x["t"].year, x["t"].month), []).append(i)
    flag = [False] * len(b)
    for idx in pos.values():
        for i in idx[:3] + idx[-3:]:
            flag[i] = True
    return flag


def run(b, cost, ind, filt, exit_rule, stop, fear):
    c, s200, s5, r, A, _ = ind
    out, i = [], 200
    while i < len(b) - 2:
        if not entry_ok(b, ind, i, filt, fear):
            i += 1
            continue
        k = i + 1
        entry = b[k]["o"]
        j, exit_px = k, None
        stop_px = entry - stop * A[i] if stop else None
        while True:
            if stop_px is not None and b[j]["l"] <= stop_px:
                exit_px = min(stop_px, b[j]["o"])
                break
            done = (c[j] > s5[j]) if exit_rule == "5-day average" else (r[j] > 70)
            if done or j - k >= 9 or j >= len(b) - 1:
                exit_px = c[j]
                break
            j += 1
        nights = (b[j]["t"].date() - b[k]["t"].date()).days
        side = cost * entry if cost < 0.05 else cost
        gross = exit_px - entry - 2 * side
        fund = entry * stocks.FUNDING / 100 / 365 * nights
        out.append({"d": b[k]["t"].date(), "r": (gross - fund) / (2 * A[i]), "r0": gross / (2 * A[i]), "nights": nights})
        i = j + 1
    return out


def summ(tr):
    if not tr:
        return {"n": 0, "per": 0.0, "total": 0.0, "win": 0.0, "worst": 0.0, "fund": 0.0}
    r = [t["r"] for t in tr]
    return {"n": len(r), "per": sum(r) / len(r), "total": sum(r), "win": sum(1 for x in r if x > 0) / len(r),
            "worst": min(r), "fund": sum(t["r0"] - t["r"] for t in tr) / len(r)}


def main():
    print("Downloading daily prices...")
    data = {}
    for name, ysym, ssym, cost in stocks.INDICES + stocks.SHARES:
        b = markets.get(name, ysym, ssym, 0)
        if b:
            c = [x["c"] for x in b]
            data[name] = (b, cost, (c, markets.sma(c, 200), markets.sma(c, 5), markets.rsi(c, 2), markets.atr(b, 14), month_edges(b)))
    if not data:
        print("\nCouldn't download any prices. Try again in a few minutes.")
        return
    fear = {}
    vix = markets.get("VIX", "^VIX", "^vix", 0)
    if vix:
        vc = [x["c"] for x in vix]
        v20 = markets.sma(vc, 20)
        fear = {x["t"].date(): v20[i] is not None and vc[i] > 1.1 * v20[i] for i, x in enumerate(vix)}
    else:
        print("  (No VIX data: the fear-spike signal will be off.)")
    early_years = (SPLIT - dt.date(2008, 1, 1)).days / 365.25
    late_years = (dt.date.today() - SPLIT).days / 365.25

    results = {}
    for v in itertools.product(FILTERS, EXITS, STOPS):
        per_mkt = {n: run(b, cost, ind, *v, fear) for n, (b, cost, ind) in data.items()}
        allt = [t for tr in per_mkt.values() for t in tr]
        results[v] = (summ([t for t in allt if t["d"] < SPLIT]), summ([t for t in allt if t["d"] >= SPLIT]), per_mkt)

    name = lambda v: "%s, sell: %s" % (v[0], v[1])
    print("\n=== Step 1: LEARN on the early years (2008 to mid-2017), all 24 markets ===")
    print("  %-46s %6s %6s %9s %8s %11s" % ("Version", "Trades", "Win %", "R/trade", "Total R", "Funding/tr"))
    ranked = sorted(results, key=lambda v: (results[v][0]["n"] >= 100, results[v][0]["total"]), reverse=True)  # 100+ trades to count
    for v in ranked:
        e = results[v][0]
        tag = "  <- current rules" if v == BASE else ""
        print("  %-46s %6d %5.0f%% %+9.3f %+8.0f %11.3f%s" % (name(v), e["n"], e["win"] * 100, e["per"], e["total"], e["fund"], tag))
    best = ranked[0]

    print("\n=== Step 2: CHECK on the later years it never saw (mid-2017 to today) ===")
    print("  %-46s %6s %8s %6s %9s %8s %8s %12s" % ("Version (all with a 2.5x stop)", "Trades", "Per year", "Win %", "R/trade", "Total R", "Worst R", "Total £%d/R" % RISK_GBP))
    for label, v in (("Learned best", best), ("Current rules", BASE)):
        l = results[v][1]
        print("  %-46s %6d %8.0f %5.0f%% %+9.3f %+8.0f %+8.1f %12s" % (label + ": " + name(v)[:31], l["n"], l["n"] / late_years,
              l["win"] * 100, l["per"], l["total"], l["worst"], bot.money(l["total"] * RISK_GBP)))
    lb, lc = results[best][1], results[BASE][1]
    rank_late = sorted(results, key=lambda v: results[v][1]["total"], reverse=True)
    print("  (Out of %d versions, the learned best came #%d on the unseen years; the current rules came #%d.)"
          % (len(results), rank_late.index(best) + 1, rank_late.index(BASE) + 1))

    print("\n=== Step 3: Do the best markets stay the best? (current rules) ===")
    per_mkt = results[BASE][2]
    early = {n: summ([t for t in tr if t["d"] < SPLIT]) for n, tr in per_mkt.items()}
    late = {n: summ([t for t in tr if t["d"] >= SPLIT]) for n, tr in per_mkt.items()}
    order = sorted((n for n in early if early[n]["n"] >= 10), key=lambda n: early[n]["per"], reverse=True)
    half = len(order) // 2
    top, bottom = order[:half], order[half:]
    avg = lambda names: summ([t for n in names for t in per_mkt[n] if t["d"] >= SPLIT])
    print("  Best half of markets in early years:  %s" % ", ".join(top))
    print("    ...their later-years result:   %+.3fR a trade" % avg(top)["per"])
    print("  Worst half of markets in early years: %s" % ", ".join(bottom))
    print("    ...their later-years result:   %+.3fR a trade" % avg(bottom)["per"])

    print("\nWHAT WE LEARNED")
    if lb["n"] >= 30 and lb["per"] > lc["per"] and lb["total"] > lc["total"] and lb["per"] > 0 and best != BASE:
        print("  ADOPT: '%s' beat the current rules on years it never saw (%+.3fR vs %+.3fR a trade)." % (name(best), lb["per"], lc["per"]))
    elif best == BASE:
        print("  KEEP: the current rules were already the best on the early years, and held up later (%+.3fR a trade)." % lc["per"])
    else:
        print("  KEEP the current rules: the learned version looked better on the past but didn't make more on unseen years")
        print("  (%+.3fR vs %+.3fR a trade). That improvement was luck, not learning." % (lb["per"], lc["per"]))
    if lc["per"] <= 0:
        print("  WARNING: the current rules lost money on the unseen years (%+.3fR a trade). Don't trade them for real." % lc["per"])
    if avg(top)["per"] > avg(bottom)["per"] + 0.02:
        print("  MARKETS: the early winners stayed better, so focusing on stronger markets may help.")
    else:
        print("  MARKETS: the early winners did NOT stay clearly better, so trade all markets rather than picking favourites.")
    print("\n  Prices are from Yahoo/Stooq, not IG, and IG's costs are estimates, so treat this as a first filter.")


if __name__ == "__main__":
    main()
