"""
HIDDEN SCALPS - less-known short-term effects with a structural reason, on 3 years of 1-minute prices, after IG's
spread. TRAIN before the split, judged on the unseen TEST period. Places no trades. Writes results/scalp-hidden.txt

  london breakout : FX range 00:00-07:00 UK (Asian night); follow the first break 07:00-10:00; stop at the range
                    middle or other side; target 1-2x the range; out by 12:00
  us-open -> EU   : direction of the first US 5-minute bar (9:30-9:35 New York) traded on Germany 40 / France 40 /
                    FTSE 100, held 15-60 minutes
  gotobi          : USD/JPY on the 5th/10th/15th/20th/25th/30th - buy 00:00 UK (9:00 Tokyo), sell at the 9:55 fix;
                    also sell after the fix 00:55-02:00
  gap fill        : cash open far from the last cash close -> bet the gap closes (target = last close), first hour
  EU last 30      : Europe's day-so-far direction continues 16:00-16:30 UK
  10am reversal   : US first-half-hour move fades 10:00-10:30 New York
  round numbers   : price within a small distance of a round number -> bet it touches it
  month-end fix   : last weekday of the month, USD sold at the 4pm fix if US stocks rose this month (and vice versa)
"""
import calendar
import datetime as dt
import os
import statistics as stats
import sys
from zoneinfo import ZoneInfo

import scalp_long_test as L
import scalp_research as R

SPLIT = dt.datetime(2025, 7, 1, tzinfo=dt.timezone.utc)
NY, TOKYO = ZoneInfo("America/New_York"), ZoneInfo("Asia/Tokyo")
SPREAD = {"usa500idxusd": 0.71, "usatechidxusd": 0.46, "deuidxeur": 0.59, "fraidxeur": 1.46, "gbridxgbp": 0.93,
          "eurusd": 0.65, "gbpusd": 0.90, "usdjpy": 0.70, "ausidxaud": 1.2}
NAMES = {"usa500idxusd": "US 500", "usatechidxusd": "US Tech 100", "deuidxeur": "Germany 40", "fraidxeur": "France 40",
         "gbridxgbp": "FTSE 100", "eurusd": "EUR/USD", "gbpusd": "GBP/USD", "usdjpy": "USD/JPY", "ausidxaud": "Australia 200"}


def bp(a, b, side):
    return (b - a) * side / a * 1e4


def days(b, tz):
    out = {}
    for i, x in enumerate(b):
        lt = x["t"].astimezone(tz)
        out.setdefault(lt.date(), {})[(lt.hour, lt.minute)] = i
    return out


def london_breakout(b, cost):
    res = {}
    D = days(b, L.LDN)
    for stop_mode in ("mid", "other side"):
        for tm in (1, 2):
            for mode in ("follow", "fade"):
                xs = []
                for d, mi in D.items():
                    if d.weekday() >= 5:
                        continue
                    a, z = mi.get((0, 0)), mi.get((6, 59))
                    s7, e10, e12 = mi.get((7, 0)), mi.get((10, 0)), mi.get((11, 59))
                    if None in (a, z, s7, e10, e12) or z - a < 300:
                        continue
                    hi, lo = max(x["h"] for x in b[a:z + 1]), min(x["l"] for x in b[a:z + 1])
                    rng = hi - lo
                    if rng <= 0:
                        continue
                    for i in range(s7, e10):
                        side = 1 if b[i]["c"] > hi else -1 if b[i]["c"] < lo else 0
                        if side:
                            if mode == "fade":
                                side = -side
                            e = b[i + 1]["o"]
                            if stop_mode == "mid":
                                stop = (hi + lo) / 2
                            else:
                                stop = lo if side > 0 else hi
                            if mode == "fade":
                                stop = e - side * rng * 0.5
                            tgt = e + side * tm * rng
                            if (e - stop) * side <= 0:
                                break
                            xs.append((b[i]["t"], R.exit_path(b, i + 1, side, stop, tgt, e12) - cost))
                            break
                res["london breakout %s, stop %s, target %dx range" % (mode, stop_mode, tm)] = xs
    return res


def us_open_bar(us):
    """{date (NY): +1/-1} direction of the first US 5-minute bar."""
    out = {}
    for d, mi in days(us, NY).items():
        a, z = mi.get((9, 30)), mi.get((9, 34))
        if a is not None and z is not None and z - a == 4 and us[z]["c"] != us[a]["o"]:
            out[d] = 1 if us[z]["c"] > us[a]["o"] else -1
    return out


def us_to_eu(b, cost, sig):
    res = {}
    D = days(b, NY)
    for H in (15, 30, 60):
        xs = []
        for d, side in sig.items():
            mi = D.get(d, {})
            i = mi.get((9, 35))
            if i is None or i + H >= len(b) or (b[i + H - 1]["t"] - b[i]["t"]).total_seconds() > H * 60 + 60:
                continue
            uk = b[i]["t"].astimezone(L.LDN).time()
            if uk >= dt.time(16, 30):  # European cash market already shut
                continue
            xs.append((b[i]["t"], bp(b[i]["o"], b[i + H - 1]["c"], side) - cost))
        res["US first 5-min bar -> trade it here, hold %dm" % H] = xs
    return res


def gotobi(b, cost):
    res = {"gotobi: buy 9:00 Tokyo, sell at the 9:55 fix": [], "gotobi: sell after the fix 9:55-11:00 Tokyo": [],
           "NOT gotobi (control): buy 9:00-9:55 Tokyo": []}
    for d, mi in days(b, TOKYO).items():
        if d.weekday() >= 5:
            continue
        last = calendar.monthrange(d.year, d.month)[1]
        is_g = d.day % 5 == 0 or d.day == last
        a, f, z = mi.get((9, 0)), mi.get((9, 55)), mi.get((11, 0))
        if None in (a, f, z):
            continue
        if is_g:
            res["gotobi: buy 9:00 Tokyo, sell at the 9:55 fix"].append((b[a]["t"], bp(b[a]["o"], b[f - 1]["c"], 1) - cost))
            res["gotobi: sell after the fix 9:55-11:00 Tokyo"].append((b[f]["t"], bp(b[f]["o"], b[z - 1]["c"], -1) - cost))
        else:
            res["NOT gotobi (control): buy 9:00-9:55 Tokyo"].append((b[a]["t"], bp(b[a]["o"], b[f - 1]["c"], 1) - cost))
    return res


def gap_fill(b, cost, tz, open_hm, close_hm):
    res = {}
    D = days(b, tz)
    prev = None
    keys = sorted(D)
    for minsz in (0.3, 0.6):
        xs = []
        prev = None
        for d in keys:
            mi = D[d]
            o, c = mi.get(open_hm), mi.get(close_hm)
            if d.weekday() < 5 and prev is not None and o is not None and o + 60 < len(b):
                g = (b[o]["o"] - prev) / prev * 100
                if abs(g) >= minsz:
                    side = -1 if g > 0 else 1
                    e = b[o]["o"]
                    stop = e - side * abs(e - prev)  # risk = the gap size
                    xs.append((b[o]["t"], R.exit_path(b, o, side, stop, prev, o + 59) - cost))
            if c is not None:
                prev = b[c]["c"]
        res["gap fill, gap over %.1f%%, first hour" % minsz] = xs
    return res


def eu_last30(b, cost):
    xs = []
    for d, mi in days(b, L.LDN).items():
        a, s, z = mi.get((8, 0)), mi.get((16, 0)), mi.get((16, 29))
        if d.weekday() < 5 and None not in (a, s, z) and z - s == 29:
            mv = b[s - 1]["c"] - b[a]["o"]
            if mv:
                side = 1 if mv > 0 else -1
                xs.append((b[s]["t"], bp(b[s]["o"], b[z]["c"], side) - cost))
    return {"EU last 30: day's direction 16:00-16:30": xs}


def ten_am(b, cost):
    res = {"10am reversal: fade 9:30-10:00 move, 10:00-10:30": [], "10am continue: follow it, 10:00-10:30": []}
    for d, mi in days(b, NY).items():
        a, t, z = mi.get((9, 30)), mi.get((10, 0)), mi.get((10, 29))
        if d.weekday() < 5 and None not in (a, t, z) and z - t == 29:
            mv = b[t - 1]["c"] - b[a]["o"]
            if mv:
                s = 1 if mv > 0 else -1
                res["10am reversal: fade 9:30-10:00 move, 10:00-10:30"].append((b[t]["t"], bp(b[t]["o"], b[z]["c"], -s) - cost))
                res["10am continue: follow it, 10:00-10:30"].append((b[t]["t"], bp(b[t]["o"], b[z]["c"], s) - cost))
    return res


def round_numbers(b, cost, step, h0, h1):
    res = {}
    for near in (0.1, 0.2):
        xs, free = [], 0
        for i in range(20, len(b) - 31):
            if i < free or not L.in_hours(b[i]["uk"], h0, h1):
                continue
            c = b[i]["c"]
            rn = round(c / step) * step
            dist = abs(c - rn)
            if 0 < dist <= near * step * 0.1 and abs(b[i - 1]["c"] - rn) > dist:  # moving towards it
                side = 1 if rn > c else -1
                e = b[i + 1]["o"]
                xs.append((b[i]["t"], R.exit_path(b, i + 1, side, e - side * dist * 2, rn, i + 30) - cost))
                free = i + 31
        res["round number magnet (within %.0f%% of a step)" % (near * 10)] = xs
    return res


def month_end_fix(fx, us, cost, usd_base):
    """Last weekday of the month at the London 4pm fix: if US stocks rose this month, funds sell USD (and buy it if
    they fell). Trade 15:30 -> 16:00 UK. usd_base: True if USD is the first currency (USD/JPY)."""
    xs = []
    Dfx, Dus = days(fx, L.LDN), days(us, L.LDN)
    months = {}
    for d in Dfx:
        if d.weekday() < 5:
            months.setdefault((d.year, d.month), []).append(d)
    for (y, m), ds in months.items():
        d = max(ds)
        mi, mu = Dfx[d], Dus.get(d, {})
        a, z = mi.get((15, 30)), mi.get((15, 59))
        first = min(ds)
        u0 = Dus.get(first, {}).get((14, 31)) or Dus.get(first, {}).get((15, 0))
        u1 = mu.get((15, 29))
        if None in (a, z, u0, u1):
            continue
        stocks_up = us[u1]["c"] > us[u0]["o"]
        usd_side = -1 if stocks_up else 1
        side = usd_side if usd_base else -usd_side
        xs.append((fx[a]["t"], bp(fx[a]["o"], fx[z]["c"], side) - cost))
    return {"month-end 4pm fix (USD vs stock month)": xs}


def judge(name, res, p, picks):
    rows = []
    for k, xs in res.items():
        tr = [r for t, r in xs if t < SPLIT]
        te = [r for t, r in xs if t >= SPLIT]
        if len(tr) >= 8 and len(te) >= 5:
            rows.append((k, tr, te))
    rows.sort(key=lambda r: -L.tstat(r[1]))
    p(name)
    for k, tr, te in rows:
        ok = stats.mean(tr) > 0 and stats.mean(te) > 0 and L.tstat(te) >= 2 and len(te) >= 20
        p("   %-52s TRAIN %s | TEST %s%s" % (k, R.fmt(tr), R.fmt(te), "  <- HELD UP" if ok else ""))
        if ok:
            picks.append((name, k, R.fmt(te)))
    p("")


def main():
    lines, picks = [], []
    p = lines.append
    p("HIDDEN SCALPS - less-known short-term effects, 3 years of 1-minute prices, AFTER IG's spread. Made %s UTC"
      % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("TRAIN before %s, TEST after (unseen). A winner must be positive on TRAIN and positive with t over 2 on TEST.\n" % SPLIT.date())
    fk = R.fake(900)
    fres = {}
    fres.update(london_breakout(fk, 1.0))
    fres.update(gap_fill(fk, 1.0, L.LDN, (8, 0), (16, 29)))
    fres.update(eu_last30(fk, 1.0))
    fres.update(round_numbers(fk, 1.0, 100.0, L.T(8, 0), L.T(16, 30)))
    judge("FAKE RANDOM PRICES (no pattern exists; cost 1bp)", fres, p, [])
    del fk
    data = {k: L.load(k) for k in NAMES}
    us = data.get("usa500idxusd") or []
    sig = us_open_bar(us) if us else {}
    for k, b in data.items():
        if len(b) < 5000:
            p("%s: no data\n" % NAMES[k])
            continue
        c = SPREAD[k]
        res = {}
        if k in ("eurusd", "gbpusd"):
            res.update(london_breakout(b, c))
            if us:
                res.update(month_end_fix(b, us, c, False))
        if k == "usdjpy":
            res.update(gotobi(b, c))
            if us:
                res.update(month_end_fix(b, us, c, True))
        if k in ("deuidxeur", "fraidxeur", "gbridxgbp"):
            res.update(us_to_eu(b, c, sig))
            res.update(gap_fill(b, c, L.LDN, (8, 0), (16, 29)))
            res.update(eu_last30(b, c))
        if k in ("usa500idxusd", "usatechidxusd"):
            res.update(gap_fill(b, c, NY, (9, 30), (15, 59)))
            res.update(ten_am(b, c))
        step = {"usa500idxusd": 100, "usatechidxusd": 500, "deuidxeur": 500, "fraidxeur": 100, "gbridxgbp": 100,
                "eurusd": 0.01, "gbpusd": 0.01, "usdjpy": 1.0, "ausidxaud": 100}[k]
        hrs = {"usa500idxusd": (L.T(14, 30), L.T(21, 0)), "usatechidxusd": (L.T(14, 30), L.T(21, 0)),
               "ausidxaud": (L.T(23, 5), L.T(5, 0)), "usdjpy": (L.T(0, 0), L.T(17, 0))}.get(k, (L.T(8, 0), L.T(16, 30)))
        res.update(round_numbers(b, c, step, *hrs))
        judge("%s (spread %.2fbp)" % (NAMES[k], c), res, p, picks)
    p("VERDICT - won on TRAIN and again on the unseen TEST period (t over 2, 20+ test trades), after IG's spread:")
    for w in picks:
        p("   %-14s %-52s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-hidden.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
