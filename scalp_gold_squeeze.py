"""
GOLD SQUEEZE - LOOSER RULES FOR MORE TRADES. The 5-minute Bollinger squeeze breakout (stop at the middle band,
target 2x the risk, out after 12 bars) with looser "squeeze" rules, so it trades more often. 3 years, after IG's
spread (spot gold ~0.5 pts = ~1.4bp, seen live on 15 Dec 2026). Places no trades. Writes results/scalp-gold-squeeze.txt
  lookback N : the bands must be the narrowest of the last N bars (100 = the trial rule)
  within X%  : ... or within X% of that narrowest width
"""
import datetime as dt
import os
import statistics as stats

import scalp_gold_bb as G
import scalp_long_test as L
import scalp_research as R

COST = 1.4


def run(b, cost, look, tol, H=12):
    c = [x["c"] for x in b]
    widths, xs, busy_until = [], [], -1
    for i in range(20, len(b) - H - 1):
        w = c[i - 19:i + 1]
        m = sum(w) / 20
        sd = (sum((v - m) ** 2 for v in w) / 20) ** 0.5
        widths.append(4 * sd)
        if i <= busy_until or not G.busy(b[i]) or sd <= 0 or len(widths) <= look:
            continue
        if (b[i + H]["t"] - b[i]["t"]).total_seconds() > (H + 2) * 300 * 1.5:
            continue
        up, dn = m + 2 * sd, m - 2 * sd
        out = 1 if c[i] > up else -1 if c[i] < dn else 0
        if not out or widths[-2] > min(widths[-look - 1:-1]) * tol:
            continue
        e = b[i + 1]["o"]
        if (e - m) * out <= 0:
            continue
        busy_until = i + H
        xs.append((b[i]["t"], R.exit_path(b, i + 1, out, m, e + out * 2 * abs(e - m), i + H) - cost))
    return xs


def main():
    lines, picks = [], []
    p = lines.append
    p("GOLD SQUEEZE, LOOSER RULES - 5-minute bars, 3 years, AFTER a %.1fbp spread. Made %s UTC"
      % (COST, dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")))
    p("TRAIN before %s, TEST after (unseen). Trades a week = all trades / 156 weeks.\n" % R.SPLIT.date())
    b = L.to5(L.load("xauusd"))
    fk = L.to5(R.fake(400))
    res, fres = {}, {}
    for look in (100, 50, 30, 20):
        for tol in (1.0, 1.1, 1.25, 1.5):
            k = "narrowest of %3d bars, within %3d%%" % (look, round((tol - 1) * 100))
            res[k] = run(b, COST, look, tol)
            fres[k] = run(fk, 1.0, look, tol)
    p("FAKE RANDOM PRICES (cost 1bp, must be about -1):")
    for k, v in fres.items():
        p("   %-36s %s" % (k, R.fmt([r for _, r in v])))
    p("")
    p("GOLD:")
    for k, v in res.items():
        tr = [r for t, r in v if t < R.SPLIT]
        te = [r for t, r in v if t >= R.SPLIT]
        ok = len(tr) > 20 and len(te) > 20 and stats.mean(tr) > 0 and stats.mean(te) > 0
        p("   %-36s %4.1f a week | TRAIN %s | TEST %s%s" % (k, len(v) / 156, R.fmt(tr), R.fmt(te),
                                                          "  <- positive in both" if ok else ""))
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-gold-squeeze.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
