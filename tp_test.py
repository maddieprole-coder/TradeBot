"""
DOES A TAKE-PROFIT HELP THE OVERNIGHT BASKET? (2 years of hourly prices, the same data and rules as night_test.py)
Rule: buy at 23:00 UK (22:00 if that's the first bar) only if the price is lower than 24 hours earlier; sell at 14:00 next day.
Safety stop 3% (1% for currencies). Each take-profit level is tested: if the price reaches it first, we sell there.
If the take-profit and the stop are both inside the same hour we count the STOP (cautious). Costs as in night_test.py.
Year 1 is used to pick the best TP, year 2 to check it (so we don't fool ourselves). Writes results/basket-take-profit.txt
"""
import datetime as dt
import math
import os

import night_test as N

BASKET = [("US 500", "ES=F", 0.00025, 3), ("US Tech 100", "NQ=F", 0.00025, 3), ("Russell 2000", "RTY=F", 0.0004, 3),
          ("Gold", "GC=F", 0.0002, 3), ("EUR/GBP", "EURGBP=X", 0.00015, 1), ("USD/CAD", "CAD=X", 0.00015, 1),
          ("EUR/JPY", "EURJPY=X", 0.00015, 1)]
TPS = [None, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0]  # % above the entry price; None = no take-profit (today's rule)


def trades(df, cost, stop_pct):
    bars = []
    for t, r in df.iterrows():
        o, h, l, c = (float(r[k]) for k in ("Open", "High", "Low", "Close"))
        if o > 0 and h >= l > 0 and not math.isnan(o):
            bars.append((t.to_pydatetime().astimezone(N.LDN), o, h, l, c))
    px = {(b[0].date(), b[0].hour): b[1] for b in bars}
    days = sorted({d for d, _ in px})
    out = []
    for d0, d1 in zip(days, days[1:]):
        if d0.weekday() in (4, 5) or (d1 - d0).days != 1:
            continue
        hour = 22 if (d0, 22) in px else 23
        a, b = px.get((d0, hour)), px.get((d1, N.EXIT_H))
        prev = px.get((d0 - dt.timedelta(1), hour)) or px.get((d0 - dt.timedelta(3), hour))
        if not (a and b and prev) or a >= prev:
            continue
        t0 = dt.datetime(d0.year, d0.month, d0.day, hour, tzinfo=N.LDN)
        t1 = dt.datetime(d1.year, d1.month, d1.day, N.EXIT_H, tzinfo=N.LDN)
        path = [x for x in bars if t0 <= x[0] < t1]
        res, hits = {}, {}
        for tp in TPS:
            hits[tp] = False
            stop, tgt = a * (1 - stop_pct / 100), (a * (1 + tp / 100) if tp else None)
            exit_px = b
            for _, o, h, l, c in path:
                if l <= stop:
                    exit_px = stop
                    break
                if tgt and h >= tgt:
                    exit_px = tgt
                    hits[tp] = True
                    break
            res[tp] = (exit_px / a - 1 - cost) * 1e4
        res["hits"] = hits
        out.append((d1, res))
    return out


def stat(xs):
    n = len(xs)
    if n < 2:
        return 0.0, 0.0
    m = sum(xs) / n
    sd = (sum((x - m) ** 2 for x in xs) / (n - 1)) ** 0.5
    return m, (m / sd * n ** 0.5 if sd else 0.0)


def main():
    allt = []
    for name, sym, cost, sp in BASKET:
        df = N.dl(sym)
        if df is not None:
            allt += [(d, name, r) for d, r in trades(df, cost, sp)]
    allt.sort()
    split = allt[len(allt) // 2][0]
    lines = ["OVERNIGHT BASKET: TAKE-PROFIT OR NOT? %d trades (down-day nights, all 7 markets), %s to %s, after costs"
             % (len(allt), allt[0][0], allt[-1][0]),
             "bp = 0.01%% of the trade. Year 1 = before %s, year 2 = from then on.\n" % split,
             "%-16s %9s %7s %9s %9s %10s" % ("Take-profit", "bp/trade", "t", "Year 1", "Year 2", "TP hit")]
    best, best1 = None, -9e9
    for tp in TPS:
        v = [r[tp] for _, _, r in allt]
        y1 = [r[tp] for d, _, r in allt if d < split]
        y2 = [r[tp] for d, _, r in allt if d >= split]
        m, t = stat(v)
        hit = sum(1 for _, _, r in allt if r["hits"][tp])
        lines.append("%-16s %+9.2f %+7.2f %+9.2f %+9.2f %9s" % ("none (now)" if tp is None else "+%.2f%%" % tp, m, t,
                                                              stat(y1)[0], stat(y2)[0], "-" if tp is None else "%.0f%%" % (100 * hit / len(allt))))
        if stat(y1)[0] > best1:
            best, best1 = tp, stat(y1)[0]
    y2_best = stat([r[best] for d, _, r in allt if d >= split])[0]
    y2_none = stat([r[None] for d, _, r in allt if d >= split])[0]
    lines.append("\nFair test: year 1 picks %s; in year 2 that made %+.2fbp a trade vs %+.2fbp with no take-profit."
                 % ("no take-profit" if best is None else "+%.2f%%" % best, y2_best, y2_none))
    lines.append("VERDICT: " + ("keep NO take-profit (time exit at 14:00)." if best is None or y2_best <= y2_none
                                else "ADD a +%.2f%% take-profit: it also did better in the year it wasn't picked on." % best))
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/basket-take-profit.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
