"""
GOLD BOLLINGER-BAND SCALPS - every common way to scalp gold with Bollinger Bands (20 bars, 2 standard deviations),
on 1-minute and 5-minute bars, 3 years of prices, after IG's spread. TRAIN before the split, judged on the unseen
TEST period. Places no trades. Writes results/scalp-gold-bb.txt

  fade        : bar closes outside a band -> bet it comes back; target the middle band; stop 1 band-width further out;
                out after 12 bars
  fade+RSI    : same, only if RSI(14) is also extreme (below 30 / above 70)
  breakout    : bar closes outside a band -> go WITH it; stop at the middle band; target 2x the risk; out after 12 bars
  squeeze     : bands the narrowest of the last 100 bars, then a close outside -> go with it (as breakout)
  walk the band: 3 closes in a row outside the same band -> go with it (trend), stop middle, out after 12 bars
Hours (UK): London 08:00-12:00 and the US overlap 13:30-17:00, when gold is busiest.
"""
import datetime as dt
import os
import statistics as stats

import scalp_long_test as L
import scalp_research as R

COSTS = (0.75, 2.0)  # IG spot gold ~0.3 pts on ~£4,000 = ~0.75bp; the gold future the bot can afford is wider


def rsi_series(c, n=14):
    out = [None] * len(c)
    g = l = 0.0
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        gi, li = max(d, 0), max(-d, 0)
        if i <= n:
            g += gi / n
            l += li / n
            if i == n:
                out[i] = 100 - 100 / (1 + g / l) if l else 100
        else:
            g = (g * (n - 1) + gi) / n
            l = (l * (n - 1) + li) / n
            out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def busy(x):
    m = x["uk"].hour * 60 + x["uk"].minute
    return x["t"].weekday() < 5 and (8 * 60 <= m < 12 * 60 or 13 * 60 + 30 <= m < 17 * 60)


def run(b, cost, H=12):
    c = [x["c"] for x in b]
    rs = rsi_series(c)
    res = {k: [] for k in ("fade", "fade+RSI", "breakout", "squeeze breakout", "walk the band")}
    widths = []
    busy_until = {}
    for i in range(20, len(b) - H - 1):
        w = c[i - 19:i + 1]
        m = sum(w) / 20
        sd = (sum((v - m) ** 2 for v in w) / 20) ** 0.5
        up, dn = m + 2 * sd, m - 2 * sd
        widths.append(up - dn)
        if not busy(b[i]) or sd <= 0 or (b[i + H]["t"] - b[i]["t"]).total_seconds() > (H + 2) * (b[1]["t"] - b[0]["t"]).total_seconds() * 1.5:
            continue
        out = 1 if c[i] > up else -1 if c[i] < dn else 0
        if not out:
            continue
        e = b[i + 1]["o"]
        last = i + H
        band = up - dn

        def add(key, side, stop, tgt):
            if busy_until.get(key, -1) >= i or (e - stop) * side <= 0:
                return
            busy_until[key] = last
            res[key].append((b[i]["t"], R.exit_path(b, i + 1, side, stop, tgt, last) - cost))

        add("fade", -out, e + out * band * 0.5, m)
        if rs[i] is not None and ((out > 0 and rs[i] > 70) or (out < 0 and rs[i] < 30)):
            add("fade+RSI", -out, e + out * band * 0.5, m)
        add("breakout", out, m, e + out * 2 * abs(e - m))
        if len(widths) > 100 and min(widths[-101:-1]) >= widths[-2] * 0.999:
            add("squeeze breakout", out, m, e + out * 2 * abs(e - m))
        if i >= 22 and all((c[j] > up) if out > 0 else (c[j] < dn) for j in (i - 2, i - 1)):
            add("walk the band", out, m, None)
    return res


def main():
    lines, picks = [], []
    p = lines.append
    p("GOLD BOLLINGER-BAND SCALPS - 3 years, AFTER IG's spread. Made %s UTC" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("TRAIN before %s, TEST after (unseen). Held up = positive on TRAIN (t 1.5+) and positive with t 2+ on TEST.\n" % R.SPLIT.date())
    fk = R.fake(400)
    R.judge("FAKE RANDOM PRICES, 1-min (cost 1bp: must show about -1)", run(fk, 1.0), p, [])
    del fk
    b1 = L.load("xauusd")
    if len(b1) < 5000:
        p("no gold data")
    else:
        b5 = L.to5(b1)
        for cost in COSTS:
            for nm, b in (("1-minute bars", b1), ("5-minute bars", b5)):
                res = run(b, cost)
                R.judge("GOLD, %s, spread %.2fbp" % (nm, cost), res, p, picks)
                for key in sorted(res):
                    v = [r for _, r in res[key]]
                    if v:
                        p("      %-20s all %s, before costs %+.2fbp" % (key, R.fmt(v), stats.mean(v) + cost))
                p("")
    p("VERDICT - held up (after IG's spread):")
    for w in picks:
        p("   %-40s %-24s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-gold-bb.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
