"""
Tracks EVERY strategy from the trade logs and writes results/tracker.txt (the watcher refreshes it every 5 minutes).

  Main bankroll (compounds): overnight basket, expiry Friday, day breakout (Crabel), US 500 swing (RSI 2)
  Scalping experiment (separate £100 pot): RSI 30/70, Stochastic 20/80, 1-min momentum
For each: trades, win rate, total and average £, IG's real average spread, best/worst, last 7 days, and a verdict.
"""
import csv
import datetime as dt
import os
from zoneinfo import ZoneInfo

import bot

LDN = ZoneInfo("Europe/London")
START = "2026-12-14"
H = bot.HERE


def rows():
    out = []  # (group, strategy, date, profit, spread_bp, cost_gbp)
    p = os.path.join(H, "strategy_trades.csv")
    if os.path.exists(p):
        for r in csv.DictReader(open(p)):
            if r["profit_gbp"] and r["strategy"] != "test" and r["closed_uk"][:10] >= START:
                name = {"overnight": "Overnight basket", "expiry-friday": "Expiry Friday"}.get(r["strategy"], r["strategy"])
                out.append(("main", name, r["closed_uk"][:10], float(r["profit_gbp"]), float(r["spread_bp"] or 0),
                            float(r["spread_at_open"] or 0) * float(r["stake_gbp_per_pt"] or 0)))
    p = os.path.join(H, "day_trades.csv")
    if os.path.exists(p):
        for r in csv.DictReader(open(p)):
            if r["profit_gbp"] and r["date"] >= START:
                out.append(("main", "Day breakout (Crabel)", r["date"], float(r["profit_gbp"]), float(r["spread_bp"] or 0),
                            float(r["spread_at_entry"] or 0) * float(r["stake_gbp_per_pt"] or 0)))
    if os.path.exists(bot.TRADE_LOG):
        for r in csv.DictReader(open(bot.TRADE_LOG)):
            if r.get("direction", "").startswith("SWING") and r["date_time_uk"][:10] >= START and r.get("points"):
                out.append(("main", "US 500 swing (RSI 2)", r["date_time_uk"][:10], float(r["points"]) * float(r["stake"]), 0.0, 0.0))
    p = os.path.join(H, "scalp_trades.csv")
    if os.path.exists(p):
        for r in csv.DictReader(open(p)):
            if r["profit_gbp"]:
                e = float(r["entry"]) or 1
                out.append(("scalp", r["strategy"], r["date_uk"], float(r["profit_gbp"]), float(r["spread"] or 0) / e * 1e4,
                            float(r["spread"] or 0) * float(r["stake"] or 0)))
    return out


def verdict(v):
    n = len(v)
    tot = sum(v)
    if n < 30:
        return "too early (%d of 30+ trades needed)" % n
    m = tot / n
    sd = (sum((x - m) ** 2 for x in v) / (n - 1)) ** 0.5
    t = m / sd * n ** 0.5 if sd else 0
    if t >= 2:
        return "WORKING (t=%.1f)" % t
    if t <= -2:
        return "LOSING - consider switching off (t=%.1f)" % t
    return "unclear so far (t=%.1f)" % t


def report():
    rs = rows()
    week = (dt.datetime.now(LDN).date() - dt.timedelta(days=7)).isoformat()
    lines = ["TRACKER - every strategy, real IG demo fills. Updated %s UK" % dt.datetime.now(LDN).strftime("%a %d %b %H:%M"), ""]
    for group, title, start in (("main", "MAIN BANKROLL (compounds)", 100.0), ("scalp", "SCALPING EXPERIMENT (separate pot)", 100.0)):
        g = [r for r in rs if r[0] == group]
        lines.append("%s: £%.2f (started £%.0f, %+.2f after £%.2f of costs)" % (title, start + sum(r[3] for r in g), start,
                                                                              sum(r[3] for r in g), sum(r[5] for r in g)))
        lines.append("  %-24s %6s %6s %9s %8s %8s %8s %8s %8s %9s  %s" % ("Strategy", "Trades", "Wins", "Total £", "Avg £", "Costs £", "Spread", "Best", "Worst", "Last 7d", "Verdict"))
        names = sorted({r[1] for r in g})
        if not names:
            lines.append("  (no closed trades yet)")
        for n in names:
            v = [r[3] for r in g if r[1] == n]
            sp = [r[4] for r in g if r[1] == n and r[4]]
            lines.append("  %-24s %6d %5.0f%% %+9.2f %+8.2f %8.2f %6.1fbp %+8.2f %+8.2f %+9.2f  %s" % (
                n, len(v), sum(1 for x in v if x > 0) / len(v) * 100, sum(v), sum(v) / len(v), sum(r[5] for r in g if r[1] == n),
                sum(sp) / len(sp) if sp else 0, max(v), min(v), sum(r[3] for r in g if r[1] == n and r[2] >= week), verdict(v)))
        lines.append("")
    days = sorted({r[2] for r in rs})[-10:]
    if days:
        lines.append("BY DAY (last 10 trading days):")
        for d in days:
            m = sum(r[3] for r in rs if r[2] == d and r[0] == "main")
            s = sum(r[3] for r in rs if r[2] == d and r[0] == "scalp")
            lines.append("  %s   main %+7.2f   scalp %+7.2f   trades %d" % (d, m, s, sum(1 for r in rs if r[2] == d)))
        lines.append("")
    lines.append("'Total £' is AFTER costs. 'Costs £' = the spread paid (IG's only charge here: trades avoid overnight funding).")
    lines.append("'Verdict' needs 30+ trades. t = how sure we are it isn't luck (2+ = fairly sure).")
    return "\n".join(lines)


def write():
    os.makedirs(os.path.join(H, "results"), exist_ok=True)
    with open(os.path.join(H, "results", "tracker.txt"), "w") as f:
        f.write(report() + "\n")


if __name__ == "__main__":
    print(report())
