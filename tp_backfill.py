"""WAS £2.50 RIGHT? for the early closes before the live check existed (17-21 Dec). Places no trades.
Follows Dukascopy 1-minute bid prices (shifted to IG's level at the entry minute) from the early close until the
trade's own stop, target or time limit. Writes results/tp_review_past.csv (same columns as tp_review.csv)."""
import csv
import datetime as dt
import os
import sys

COLS = ["date_uk", "strategy", "market", "direction", "stake", "entry", "closed_at", "taken_exit", "taken_gbp",
        "held_until", "held_exit", "held_gbp", "held_how", "verdict", "difference_gbp"]
# day, strategy, market, data file, stake, IG entry, entry time, close time, taken exit, stop, target, end time (UK = UTC in Dec)
CASES = [("2026-12-17", "5-min ORB", "US Tech 100", "usatechidxusd", 0.01, 26828.2, "14:35", "15:07", 27084.8, 26728.3, 27827.2, "20:59"),
         ("2026-12-17", "Trial: US Tech 100 1-min ORB", "US Tech 100", "usatechidxusd", 0.01, 26794.3, "14:31", "15:07", 27087.8, 26731.2, 28056.3, "20:59"),
         ("2026-12-17", "Trial: US Tech 100 3-min ORB", "US Tech 100", "usatechidxusd", 0.01, 26798.5, "14:33", "15:07", 27087.8, 26728.9, 28190.5, "20:59"),
         ("2026-12-18", "Trial: Germany 40 30-min ORB", "Germany 40", "deuidxeur", 0.05, 25216.5, "08:30", "08:42", 25269.0, 25161.4, 26318.5, "16:25"),
         ("2026-12-21", "Trial: Germany 40 30-min ORB", "Germany 40", "deuidxeur", 0.05, 25632.0, "08:30", "08:38", 25685.0, 25591.0, 26452.0, "16:25"),
         ("2026-12-21", "5-min ORB", "Germany 40", "deuidxeur", 0.05, 25663.8, "08:05", "10:26", 25714.6, 25587.3, 26428.8, "16:25")]


def bars(path):
    out = {}
    with open(path) as f:
        for r in csv.DictReader(f):
            t = dt.datetime.fromtimestamp(int(float(r["timestamp"])) / 1000, dt.timezone.utc)
            out[t.strftime("%Y-%m-%d %H:%M")] = (float(r["high"]), float(r["low"]), float(r["close"]))
    return out


def main(data):
    rows, now = [], dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    for day, strat, mkt, inst, size, entry, t_in, t_out, taken, stop, limit, t_end in CASES:
        if "%s %s" % (day, t_end) > now:
            print("%s %s %s: not finished yet (runs to %s)" % (day, mkt, strat, t_end))
            continue
        b = bars(os.path.join(data, inst + ".csv"))
        k0 = "%s %s" % (day, t_in)
        if k0 not in b:
            print("%s %s %s: no price at the entry minute" % (day, mkt, strat))
            continue
        off = entry - b[k0][2]
        t = dt.datetime.strptime("%s %s" % (day, t_out), "%Y-%m-%d %H:%M") + dt.timedelta(minutes=1)
        end = dt.datetime.strptime("%s %s" % (day, t_end), "%Y-%m-%d %H:%M")
        out = how = None
        last, low = None, None
        while t <= end:
            k = t.strftime("%Y-%m-%d %H:%M")
            if k in b:
                hi, lo, cl = (x + off for x in b[k])
                last = cl
                if low is None or lo < low[0]:
                    low = (lo, k[11:])
                if lo <= stop:
                    out, how = stop, "its stop"
                    break
                if hi >= limit:
                    out, how = limit, "its target"
                    break
            t += dt.timedelta(minutes=1)
        if out is None:
            out, how = last, "its time limit"
        tk, hd = (taken - entry) * size, (out - entry) * size
        rows.append([day, strat, mkt, "BUY", size, entry, t_out, taken, round(tk, 2), t.strftime("%H:%M") if how != "its time limit" else t_end,
                     round(out, 1), round(hd, 2), how + " (estimated from 1-minute prices)", "right" if tk >= hd else "wrong", round(tk - hd, 2)])
        print(rows[-1])
        if low:
            print("   lowest after the early close: %.1f at %s = %.1f pts above its stop %.1f (%.1f pts below the early close)"
                  % (low[0], low[1], low[0] - stop, stop, taken - low[0]))
    os.makedirs("results", exist_ok=True)
    old = []
    if os.path.exists("results/tp_review_past.csv"):
        with open("results/tp_review_past.csv") as f:
            old = [r for r in csv.reader(f)][1:]
    keep = {(r[0], r[1], r[2]): r for r in old}
    keep.update({(r[0], r[1], r[2]): r for r in rows})
    with open("results/tp_review_past.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        w.writerows(sorted(keep.values()))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data")
