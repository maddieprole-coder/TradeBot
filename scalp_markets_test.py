"""
WHICH MARKETS SHOULD THE SCALPER TRADE? Replays scalp.py's exact rules on all the intraday history Yahoo gives
(1-minute bars: last ~30 days; 5-minute bars: last ~60 days), each market only in its busy hours, after IG's spread.
  5-min RSI 30/70 and Stochastic 20/80: target = stop = max(ATR, 3 spreads), out after 20 minutes
  1-min momentum: move 1.5x-6x usual + breaks last 5 bars' high/low, target = stop = max(2x avg range, 3 spreads), out after 3 min
Entry at the next bar's open. If target and stop are both inside one bar we count the STOP (cautious).
Writes results/scalp-markets-test.txt
"""
import datetime as dt
import math
import os
import statistics as stats

import pandas as pd
import yfinance as yf

import scalp

# name, Yahoo, IG busy-hours spread in basis points (measured on IG demo), busy hours UTC
MARKETS = [("US 500", "ES=F", 0.71, 14.67, 21), ("US Tech 100", "NQ=F", 0.46, 14.67, 21), ("Wall Street", "YM=F", 0.50, 14.67, 21),
           ("Russell 2000", "RTY=F", 1.13, 14.67, 21), ("Germany 40", "^GDAXI", 0.59, 8.17, 16.25), ("France 40", "^FCHI", 1.46, 8.17, 16.25),
           ("EU Stocks 50", "^STOXX50E", 2.46, 8.17, 16.25), ("FTSE 100", "^FTSE", 0.93, 8.17, 16.25),
           ("Gold (futures)", "GC=F", 2.17, 13.5, 21), ("EUR/USD", "EURUSD=X", 0.65, 8, 17), ("GBP/USD", "GBPUSD=X", 0.90, 8, 17),
           ("USD/JPY", "JPY=X", 0.50, 8, 17), ("Oil - US Crude", "CL=F", 5.0, 13.5, 19.5), ("Oil - Brent", "BZ=F", 5.0, 8, 19.5),
           ("Natural Gas", "NG=F", 25.0, 13.5, 19.5),
           # Asia (UK night). Spreads: IG's standard Asian-hours spreads (Japan 225 7pts, Australia 200 1pt, Hong Kong 50 10pts)
           ("Japan 225", "^N225", 1.4, 0, 6), ("Japan 225 (futures)", "NIY=F", 1.4, 0, 6),
           ("Australia 200", "^AXJO", 1.2, 23, 29), ("Hong Kong 50", "^HSI", 4.0, 1.5, 8)]
ONLY = os.environ.get("ONLY")  # e.g. ONLY=Asia to test just the Asian markets


def bars(sym, interval, days):
    out, end = [], dt.datetime.utcnow()
    step = 7 if interval == "1m" else 59
    start = end - dt.timedelta(days=days)
    while start < end:
        e = min(start + dt.timedelta(days=step), end)
        try:
            df = yf.download(sym, start=start, end=e, interval=interval, progress=False, auto_adjust=False)
        except Exception:  # noqa: BLE001
            df = None
        if df is not None and not df.empty:
            if df.columns.nlevels > 1:
                df.columns = df.columns.get_level_values(0)
            out.append(df)
        start = e
    if not out:
        return []
    df = pd.concat(out)
    df = df[~df.index.duplicated()].sort_index()
    return [{"t": t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC"), "o": float(r["Open"]), "h": float(r["High"]),
             "l": float(r["Low"]), "c": float(r["Close"])} for t, r in df.iterrows() if r["Close"] == r["Close"] and r["High"] > 0]


def busy(t, h0, h1):
    h = t.hour + t.minute / 60
    if h1 > 24 and h < h1 - 24:  # session runs past midnight UTC (Australia)
        h += 24
    return t.weekday() < 6 and h0 <= h < h1


def play(b, i, side, d, hold, spread_px):
    """Enter at bar i's open (pay the spread), exit at target/stop/time. Returns result in price units after the spread."""
    if i >= len(b):
        return None
    e = b[i]["o"]
    tgt, stp = (e + d, e - d) if side > 0 else (e - d, e + d)
    for j in range(i, min(i + hold, len(b))):
        x = b[j]
        if j > i and (x["t"] - b[j - 1]["t"]).total_seconds() > 900:  # data gap: get out at the last price
            return (b[j - 1]["c"] - e) * side - spread_px
        hit_s = x["l"] <= stp if side > 0 else x["h"] >= stp
        hit_t = x["h"] >= tgt if side > 0 else x["l"] <= tgt
        if hit_s:
            return -d - spread_px
        if hit_t:
            return d - spread_px
    return (b[min(i + hold, len(b)) - 1]["c"] - e) * side - spread_px


def five_min(b, sp_bp, h0, h1):
    res = {"RSI 30/70": [], "Stochastic 20/80": []}
    busy_until = -1
    for i in range(40, len(b) - 1):
        if not busy(b[i]["t"], h0, h1) or i <= busy_until:
            continue
        w = b[i - 39:i + 1]
        a = scalp.atr(w)
        if not a:
            continue
        spx = b[i]["c"] * sp_bp / 1e4
        d = max(a, 3 * spx)
        sig = None
        r0, r1 = scalp.rsi([x["c"] for x in w])
        if r0 is not None and r0 < 30 <= r1:
            sig = ("RSI 30/70", 1)
        elif r0 is not None and r0 > 70 >= r1:
            sig = ("RSI 30/70", -1)
        s5 = scalp.stoch(w)
        if not sig and s5:
            k0, d0, k1, d1 = s5
            if k0 <= d0 and k1 > d1 and k1 < 20:
                sig = ("Stochastic 20/80", 1)
            elif k0 >= d0 and k1 < d1 and k1 > 80:
                sig = ("Stochastic 20/80", -1)
        if sig:
            r = play(b, i + 1, sig[1], d, 4, spx)
            if r is not None:
                res[sig[0]].append((b[i]["t"], r / b[i]["c"] * 1e4))
                busy_until = i + 4
    return res


def one_min(b, sp_bp, h0, h1):
    out, busy_until = [], -1
    for i in range(22, len(b) - 1):
        if not busy(b[i]["t"], h0, h1) or i <= busy_until:
            continue
        w = b[i - 21:i]
        last, prev = b[i], b[i - 5:i]
        usual = sum(abs(x["c"] - x["o"]) for x in w[-20:]) / 20
        rng = sum(x["h"] - x["l"] for x in w[-20:]) / 20
        move = last["c"] - last["o"]
        if usual <= 0 or not (1.5 * usual < abs(move) <= scalp.SPIKE_SKIP * usual):
            continue
        side = 1 if move > 0 and last["c"] > max(x["h"] for x in prev) else -1 if move < 0 and last["c"] < min(x["l"] for x in prev) else 0
        if not side:
            continue
        spx = last["c"] * sp_bp / 1e4
        r = play(b, i + 1, side, max(2 * rng, 3 * spx), 3, spx)
        if r is not None:
            out.append((last["t"], r / last["c"] * 1e4))
            busy_until = i + 3
    return out


def summ(xs):
    if len(xs) < 2:
        return "%5d trades" % len(xs), None
    v = [x for _, x in xs]
    m, sd = stats.mean(v), stats.pstdev(v)
    t = m / (sd / math.sqrt(len(v))) if sd else 0
    h = len(v) // 2
    m1, m2 = stats.mean(v[:h]), stats.mean(v[h:])
    return ("%5d trades  win %3.0f%%  avg %+6.2fbp  t=%+5.2f  1st half %+6.2f  2nd half %+6.2f  per £100 of exposure: %+.2f a trade"
            % (len(v), 100 * sum(x > 0 for x in v) / len(v), m, t, m1, m2, m / 100)), (m, t, m1, m2)


def main():
    lines, score = [], []
    p = lines.append
    p("SCALP MARKETS TEST - scalp.py's exact rules on all the intraday history Yahoo offers, AFTER IG's spread")
    p("bp = basis points of the price (1bp = 0.01%%). t = how sure (|t| over 2 = probably real, not luck). Made %s UTC\n" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    for name, sym, sp, h0, h1 in MARKETS[-4:] if ONLY == "Asia" else MARKETS:
        b5 = bars(sym, "5m", 59)
        b1 = bars(sym, "1m", 29)
        p("%s (%s, spread %.2fbp)  data: %d five-minute bars from %s, %d one-minute bars from %s"
          % (name, sym, sp, len(b5), b5[0]["t"].date() if b5 else "-", len(b1), b1[0]["t"].date() if b1 else "-"))
        r5 = five_min(b5, sp, h0, h1) if b5 else {}
        r1 = one_min(b1, sp, h0, h1) if b1 else []
        allx = []
        for k, xs in list(r5.items()) + [("1-min momentum", r1)]:
            txt, st = summ(xs)
            p("   %-17s %s" % (k, txt))
            allx += xs
            if st:
                score.append((st[0], st[1], name, k, len(xs), st[2], st[3]))
        txt, st = summ(sorted(allx))
        p("   %-17s %s\n" % ("ALL THREE", txt))
    p("\nVERDICT - market + strategy pairs that made money after costs in BOTH halves of the data, with 30+ trades:")
    good = sorted([s for s in score if s[0] > 0 and s[5] > 0 and s[6] > 0 and s[4] >= 30], key=lambda s: -s[1])
    for m, t, name, k, n, m1, m2 in good:
        p("   %-16s %-17s avg %+5.2fbp t=%+.2f (%d trades)%s" % (name, k, m, t, n, "  <- strong" if t >= 2 else "  (could still be luck)"))
    if not good:
        p("   none")
    p("\nLOSERS (avg below zero):")
    for m, t, name, k, n, m1, m2 in sorted([s for s in score if s[0] <= 0], key=lambda s: s[1])[:15]:
        p("   %-16s %-17s avg %+5.2fbp t=%+.2f (%d trades)" % (name, k, m, t, n))
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "scalp-markets-test%s.txt" % ("-asia" if ONLY == "Asia" else "")), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
