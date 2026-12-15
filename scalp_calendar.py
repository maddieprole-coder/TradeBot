"""
CALENDAR FLOWS - published effects that come from money that must move at a set time (like Gotobi).
US 500 and US Tech 100 (plus Germany 40 for the turn of the month), 3 years of 1-minute prices, after IG's spread
and IG's overnight funding (~1.8bp a night). TRAIN before the split, TEST after. Places no trades.
Writes results/scalp-calendar.txt

  pre-FOMC drift   : (Lucca & Moench 2015) buy 14:00 New York the day before a Fed decision, sell at 14:00 on the day
                     (just before the 14:00 announcement); also a 9:30-14:00 same-day version (no overnight)
  turn of month    : buy at the close of the 2nd-last trading day of the month, sell at the close of the 3rd trading day
  intraday momentum: (Gao, Han, Li & Zhou 2018) the move from yesterday's 16:00 close to 10:00 today -> trade the
                     same way 15:30-16:00 New York. Also only on big first-half-hour moves.
"""
import datetime as dt
import os
from zoneinfo import ZoneInfo

import scalp_long_test as L
import scalp_research as R

NY, LDN = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")
FUND = 1.8
FOMC = ["2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18", "2024-11-07", "2024-12-18",
        "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
        "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09"]
MK = {"usa500idxusd": ("US 500", 0.71, NY, (9, 30), (15, 59)), "usatechidxusd": ("US Tech 100", 0.46, NY, (9, 30), (15, 59)),
      "deuidxeur": ("Germany 40", 0.59, LDN, (8, 0), (16, 29))}


def pre_fomc(b, cost):
    days = R.by_day_minute(b, NY)
    keys = sorted(days)
    out1, out2 = [], []
    for s in FOMC:
        d = dt.date.fromisoformat(s)
        if d not in days:
            continue
        prev = [k for k in keys if k < d and k.weekday() < 5]
        if not prev:
            continue
        a, z = days[prev[-1]].get((14, 0)), days[d].get((13, 59))
        o = days[d].get((9, 30))
        if a is not None and z is not None:
            out1.append((b[a]["t"], R.bp(b[a]["o"], b[z]["c"], 1) - cost - FUND * ((d - prev[-1]).days)))
        if o is not None and z is not None:
            out2.append((b[o]["t"], R.bp(b[o]["o"], b[z]["c"], 1) - cost))
    return {"pre-FOMC: 14:00 day before -> 14:00": out1, "pre-FOMC: 9:30 -> 14:00 same day": out2}


def turn_of_month(b, cost, tz, close_hm):
    days = R.by_day_minute(b, tz)
    keys = [k for k in sorted(days) if k.weekday() < 5 and close_hm in days[k]]
    out = []
    for i in range(2, len(keys) - 3):
        d, nxt = keys[i], keys[i + 1]
        if keys[i + 2].month != d.month and nxt.month == d.month:  # d = 2nd-last trading day of its month
            j = i + 2 + 2  # 3rd trading day of next month
            if j < len(keys) and keys[j].month != d.month:
                a, z = days[d][close_hm], days[keys[j]][close_hm]
                out.append((b[a]["t"], R.bp(b[a]["c"], b[z]["c"], 1) - cost - FUND * (keys[j] - d).days))
    return {"turn of month: 2nd-last close -> 3rd day close": out}


def intraday_mom(b, cost):
    days = R.by_day_minute(b, NY)
    keys = [k for k in sorted(days) if k.weekday() < 5]
    out, big = [], []
    for i in range(1, len(keys)):
        pc = days[keys[i - 1]].get((15, 59))
        t10, s, z = days[keys[i]].get((9, 59)), days[keys[i]].get((15, 30)), days[keys[i]].get((15, 59))
        if None in (pc, t10, s, z):
            continue
        mv = R.bp(b[pc]["c"], b[t10]["c"], 1)
        if not mv:
            continue
        side = 1 if mv > 0 else -1
        r = R.bp(b[s]["o"], b[z]["c"], side) - cost
        out.append((b[s]["t"], r))
        if abs(mv) > 50:
            big.append((b[s]["t"], r))
    return {"intraday momentum: first half hour -> last half hour": out, "intraday momentum, first move over 0.5%": big}


def judge(name, res, p):
    p(name)
    for k, xs in res.items():
        tr = [r for t, r in xs if t < R.SPLIT]
        te = [r for t, r in xs if t >= R.SPLIT]
        p("   %-52s TRAIN %s | TEST %s" % (k, R.fmt(tr), R.fmt(te)))
    p("")


def main():
    lines = []
    p = lines.append
    p("CALENDAR FLOWS - 3 years, AFTER IG's spread and overnight funding. Made %s UTC" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("TRAIN before %s, TEST after (unseen). Few trades = treat with care (FOMC: 8 a year, turn of month: 12 a year).\n" % R.SPLIT.date())
    fk = R.fake(800)
    judge("FAKE RANDOM PRICES (no pattern; must be about -cost)", {**intraday_mom(fk, 1.0), **turn_of_month(fk, 1.0, NY, (15, 59))}, p)
    for k, (nm, sp, tz, o, c) in MK.items():
        b = L.load(k)
        if len(b) < 5000:
            p("%s: no data\n" % nm)
            continue
        res = turn_of_month(b, sp, tz, c)
        if tz is NY:
            res.update(pre_fomc(b, sp))
            res.update(intraday_mom(b, sp))
        judge("%s (spread %.2fbp)" % (nm, sp), res, p)
        del b
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-calendar.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
