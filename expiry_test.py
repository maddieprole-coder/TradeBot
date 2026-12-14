"""
Close-up on the options-expiry Friday drop (3rd Friday of each month).
Monthly index options settle at Friday's OPEN; after that, dealers unwind their hedges during the day.
Idea: SELL at the open on expiry Friday, buy back at the close. Day trade, no funding.
Checked by market, by period, by quarter vs other months, and the days around it.
"""
import datetime as dt
import odd_test as o

MKTS = o.US + [("Germany 40", "^GDAXI"), ("FTSE 100", "^FTSE"), ("Euro 50", "^STOXX50E"), ("France 40", "^FCHI")]


def line(label, xs):
    n, m, t = o.stat(xs)
    if n < 2:
        print("  %-46s %5d" % (label, n))
        return
    win = sum(1 for v in xs if v > 0) / n
    print("  %-46s %5d %4.0f%% %+8.2f %6.2f" % (label, n, win * 100, m, t))


def main():
    data = {n: o.dl(s) for n, s in MKTS}
    print("SELL at the open, buy back at the close (bp AFTER %.0fbp cost; on £10,000, 1bp = £1)" % o.DAY_COST)
    print("  %-46s %5s %5s %8s %6s" % ("", "Days", "Win%", "bp", "t"))
    for name, b in data.items():
        if len(b) < 500:
            print("  %s: no data" % name)
            continue
        print("\n %s (%s to %s)" % (name, b[0]["d"], b[-1]["d"]))
        exp = {}
        for i, x in enumerate(b):
            d = x["d"]
            tf = o.third_friday(d)
            exp.setdefault((d.year, d.month), None)
            r = -(x["c"] / x["o"] - 1) * 1e4 - o.DAY_COST
            if d == tf or (tf not in {y["d"] for y in b[max(0, i - 3):i + 4]} and d == tf - dt.timedelta(1)):
                exp[(d.year, d.month)] = (i, r)
        ev = [v for v in exp.values() if v]
        line("Expiry day: all", [r for _, r in ev])
        line("  quarterly (triple witching)", [r for i, r in ev if b[i]["d"].month in (3, 6, 9, 12)])
        line("  other months", [r for i, r in ev if b[i]["d"].month not in (3, 6, 9, 12)])
        for a, z in ((1994, 2004), (2005, 2014), (2015, 2020), (2021, 2026)):
            line("  %d-%d" % (a, z), [r for i, r in ev if a <= b[i]["d"].year <= z])
        for k, lab in ((-1, "Thursday before (same sell idea)"), (1, "Monday after (same sell idea)")):
            line(lab, [-(b[i + k]["c"] / b[i + k]["o"] - 1) * 1e4 - o.DAY_COST for i, _ in ev if 0 <= i + k < len(b)])
        line("Every other day (for comparison)", [-(x["c"] / x["o"] - 1) * 1e4 - o.DAY_COST for j, x in enumerate(b) if j not in {i for i, _ in ev}])


if __name__ == "__main__":
    main()
