"""
TODAY'S STOCKS IN PLAY: the top 5 UK and US shares by the paper's rule (first-5-minute volume vs its 14-day
average), plus the biggest gaps, and how the 5-min ORB on each is doing so far. Prices: Dukascopy (may lag a
little). Places no trades. Writes results/picks-today.txt
"""
import datetime as dt
import glob
import os
import sys

import scalp_stocks as S


def main():
    day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    lines = ["STOCKS IN PLAY on %s (made %s UTC). ORB so far = first-bar direction, stop at the other end of the bar,"
             " from 6th minute to the latest price, before costs." % (day, dt.datetime.utcnow().strftime("%H:%M"))]
    for mkt, tag in (("UK", "gbgbx"), ("US", "ususd")):
        jobs = [(f, mkt) for f in sorted(glob.glob(os.path.join(S.DATA, "*%s.csv" % tag)))]
        recs = []
        for f in jobs:
            sym, rs = S.load_stock(f)
            for r in rs:
                if r["d"] == day:
                    r["sym"] = sym.replace(tag, "").upper()
                    recs.append(r)
        lines.append("")
        if not recs:
            lines.append("%s: no data for today yet (market not open, or the first hour not in the data yet)" % mkt)
            continue
        for title, key, pool in (("TOP 5 BY FIRST-5-MIN VOLUME vs normal (the paper's rule, needs 1x or more)", "rvol",
                                  [r for r in recs if r["rvol"] >= 1]),
                                 ("TOP 5 BY OPENING GAP", "gap", recs)):
            lines.append("%s - %s (%d shares had data)" % (mkt, title, len(recs)))
            for r in sorted(pool, key=lambda r: -r[key])[:5]:
                so_far = r["res"].get("bar stop, hold")
                lines.append("   %-6s volume %4.1fx  gap %+5.2f%%  first bar %5.2f%% %-4s  ORB so far %s" % (
                    r["sym"], r["rvol"], r["gap"] * 100, r["barp"] * 100, "UP" if r.get("side", 0) > 0 else "DOWN",
                    "%+.0fbp" % so_far if so_far is not None else "-"))
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/picks-today.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
