"""THE £2.50 RULE ON EVERY SCALP SINCE 15 DEC (no trades). For each real scalp, follow Dukascopy 1-minute prices
(shifted to IG's level at the entry minute) from entry to its real exit. If its profit went over the take-profit level
first, the rule would have closed it there. Compare with what really happened. Writes results/tp-rule-test.txt"""
import csv
import datetime as dt
import os
import sys

INST = {"US Tech 100": "usatechidxusd", "Germany 40": "deuidxeur", "France 40": "fraidxeur", "EU Stocks 50": "eusidxeur",
        "US Russell 2000": "ussc2000idxusd", "US 500": "usa500idxusd"}
CLASSIC = ("RSI 30/70", "Stochastic 20/80", "1-min momentum")


def bars(path):
    out = {}
    with open(path) as f:
        for r in csv.DictReader(f):
            t = dt.datetime.fromtimestamp(int(float(r["timestamp"])) / 1000, dt.timezone.utc)
            out[t.strftime("%Y-%m-%d %H:%M")] = (float(r["high"]), float(r["low"]), float(r["close"]))
    return out


def main(data, levels=(2.0, 2.5, 3.0, 4.0, 5.0)):
    B = {m: bars(os.path.join(data, i + ".csv")) for m, i in INST.items() if os.path.exists(os.path.join(data, i + ".csv"))}
    with open("scalp_trades.csv") as f:
        rows = [r for r in csv.DictReader(f) if r["date_uk"] >= "2026-12-15" and r["profit_gbp"] and r["market"] in B
                and not r["strategy"].startswith("Fast:") and r["strategy"] not in CLASSIC]
    out, res = [], []
    for r in rows:
        b, d, size, entry = B[r["market"]], 1 if r["direction"] == "BUY" else -1, float(r["stake"]), float(r["entry"])
        k0 = "%s %s" % (r["date_uk"], r["entry_time"])
        if k0 not in b:
            out.append("  skip %s %s %s: no price at entry" % (r["date_uk"], r["market"], r["strategy"]))
            continue
        off = entry - b[k0][2]
        t = dt.datetime.strptime(k0, "%Y-%m-%d %H:%M") + dt.timedelta(minutes=1)
        end = dt.datetime.strptime("%s %s" % (r["date_uk"], r["exit_time"]), "%Y-%m-%d %H:%M")
        if end < t - dt.timedelta(minutes=1):
            end += dt.timedelta(days=1)
        peak = -9e9
        while t < end:
            k = t.strftime("%Y-%m-%d %H:%M")
            if k in b:
                hi, lo, _ = (x + off for x in b[k])
                peak = max(peak, ((hi if d > 0 else lo) - entry) * d * size - float(r["spread"]) * size)
            t += dt.timedelta(minutes=1)
        real = float(r["profit_gbp"])
        res.append((r, real, peak))
    out.insert(0, "THE TAKE-PROFIT RULE ON EVERY SCALP SINCE 15 DEC (%d trades, ORB and trial scalps). Made %s UTC"
               % (len(res), dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")))
    out.insert(1, "Real = what really happened. Peak = best open profit before the real exit (1-minute prices, after the spread).")
    out.append("")
    out.append("%-11s %-34s %-14s %-4s %8s %8s" % ("Day", "Strategy", "Market", "Side", "Real", "Peak"))
    for r, real, peak in res:
        out.append("%-11s %-34s %-14s %-4s %8.2f %8.2f" % (r["date_uk"], r["strategy"][:34], r["market"], r["direction"], real, peak))
    out.append("")
    out.append("If every trade had used a take-profit at this level (trades already closed by a take-profit count as they were):")
    out.append("%-10s %10s %8s %8s %10s" % ("Level", "Total £", "Helped", "Hurt", "vs no rule"))
    base = None
    for lvl in (None,) + tuple(levels):
        tot = helped = hurt = 0
        for r, real, peak in res:
            took = "taken" in r["how_closed"] or "by hand" in r["how_closed"]
            if lvl is None:  # no rule: an early close becomes unknown -> keep the real result (counted in tp_review)
                tot += real
                continue
            if peak >= lvl and not took:
                tot += lvl
                helped += lvl > real
                hurt += lvl < real
            else:
                tot += real
        if lvl is None:
            base = tot
            out.append("%-10s %10.2f %8s %8s %10s" % ("none", tot, "-", "-", "-"))
        else:
            out.append("%-10s %10.2f %8d %8d %+10.2f" % ("£%.2f" % lvl, tot, helped, hurt, tot - base))
    out.append("")
    out.append("Note: 'none' keeps the real result for trades the rule already closed; the separate 'Was £2.50 right?' check")
    out.append("shows what those would have made if held.")
    text = "\n".join(out)
    print(text)
    os.makedirs("results", exist_ok=True)
    open("results/tp-rule-test.txt", "w").write(text + "\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data")
