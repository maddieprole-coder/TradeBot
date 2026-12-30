"""BET SIZE TEST (no trades). The live scalps on 3 years of 1-minute prices, after IG's spread, with the live rules
(lock 0.5R at 3R; Germany 40 ORBs BUY only; US Tech 100 1-min ORB SELL only). For every 4-month window in the 3 years
(84 trading days, each start day in turn), the £100 pot is replayed with bets of 1x, 2x, 3x and 5x today's size,
compounding (bet = size x pot/£100), the £10 daily loss limit, and the bot's stop at half the pot (£50).
Writes results/bet-size-test.txt"""
import datetime as dt
import os

import scalp_be_test as B
import scalp_long_test as L
import scalp_research as R

ONE_SIDE = {("deuidxeur", "5-min ORB"): 1, ("deuidxeur", "30-min ORB"): 1, ("usatechidxusd", "1-min ORB"): -1}
DAYS = 84
SIZES = (1, 2, 3, 5)


def trades(inst, b):
    nm, sp, tz, o, c, stake, px = B.MK[inst]
    days = R.by_day_minute(b, tz)
    out = []
    for lab, N, mode, tm in B.LIVE[inst]:
        want = ONE_SIDE.get((inst, lab))
        for d, mi in days.items():
            if d.weekday() >= 5:
                continue
            i0, ic = mi.get(o), mi.get(c)
            if i0 is None or ic is None or ic - i0 < 120:
                continue
            iN = i0 + N
            if b[iN]["t"] - b[i0]["t"] != dt.timedelta(minutes=N):
                continue
            hi, lo = max(x["h"] for x in b[i0:iN]), min(x["l"] for x in b[i0:iN])
            if mode == "orb":
                oo, cc = b[i0]["o"], b[iN - 1]["c"]
                if cc == oo:
                    continue
                side, ie = (1 if cc > oo else -1), iN
                stop = lo if side > 0 else hi
            else:
                ie = None
                for i in range(iN, ic - 5):
                    side = 1 if b[i]["c"] > hi else -1 if b[i]["c"] < lo else 0
                    if side:
                        ie = i + 1
                        break
                if ie is None:
                    continue
                stop = (hi + lo) / 2
            if want and side != want:
                continue
            e = b[ie]["o"]
            risk = (e - stop) * side
            if risk <= 0:
                continue
            tgt = None if tm is None else e + side * tm * risk
            x = B.run(b, ie, side, stop, tgt, ic, [(e + side * 3 * risk, e + side * 0.5 * risk)])
            r = R.bp(e, x, side) - sp
            out.append((b[ie]["t"], r / 1e4 * px * stake))  # £ at a £100 pot, 1x
    return out


def replay(day_list, by_day, k):
    pot, low, halted = 100.0, 100.0, False
    for d in day_list:
        lost = 0.0
        for t, g in by_day.get(d, []):
            if halted or lost >= 10:
                break
            pl = g * k * pot / 100
            pot += pl
            lost += -pl if pl < 0 else 0
            low = min(low, pot)
            if pot < 50:
                halted = True
    return pot, low, halted


def main():
    allt = []
    for inst in B.LIVE:
        b = L.load(inst)
        if len(b) < 5000:
            continue
        allt += trades(inst, b)
        del b
    by_day = {}
    for t, g in sorted(allt):
        by_day.setdefault(t.date(), []).append((t, g))
    days = sorted({t.date() for t, g in allt})
    lines = ["BET SIZE TEST: £100 pot, every 4-month window (%d trading days) in the 3 years. Made %s UTC"
             % (DAYS, dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")),
             "Live rules: lock 0.5R at 3R, Germany BUY only, US Tech 1-min SELL only. %d trades on %d days." % (len(allt), len(days)),
             "Compounding, £10 daily loss limit, bot stops at £50. Margin limits NOT modelled (bigger bets need more margin).", ""]
    p = lines.append
    p("size | windows | median end | worst end | best end | reach £500 | reach £200 | lose money | fall to £50 (bot stops)")
    for k in SIZES:
        res = [replay(days[i:i + DAYS], by_day, k) for i in range(0, len(days) - DAYS)]
        ends = sorted(r[0] for r in res)
        n = len(res)
        pc = lambda f: "%3d%%" % round(100 * sum(1 for r in res if f(r)) / n)
        p(" %dx  |  %4d   |  £%6.0f   |  £%5.0f   | £%6.0f  |   %s     |   %s     |   %s     |   %s"
          % (k, n, ends[n // 2], ends[0], ends[-1], pc(lambda r: r[0] >= 500), pc(lambda r: r[0] >= 200),
             pc(lambda r: r[0] < 100), pc(lambda r: r[2])))
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    open("results/bet-size-test.txt", "w").write(text + "\n")


if __name__ == "__main__":
    main()
