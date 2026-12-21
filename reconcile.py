"""
Compare what the bots logged with what IG actually booked (IG DEMO only).
IG's own transaction history is the truth: real fill prices, real profit/loss, real balance.
Writes results/reconcile.txt. Uses 2 IG requests (no price-data allowance).
"""
import csv
import datetime as dt
import os
import re

import bot

HERE = bot.HERE


def gbp(s):
    """IG writes money like 'E-0.16' / '£1.20' / '-0.16'."""
    m = re.search(r"-?\d[\d,]*\.?\d*", str(s or "").replace(",", ""))
    return float(m.group()) if m else 0.0


def ig_history(ig, since):
    d = ig.req("GET", "/history/transactions", 2, params={"type": "ALL_DEAL", "from": since + "T00:00:00", "pageSize": 0})
    return d.get("transactions", [])


def ours(day):
    rows = []
    for path, dcol, pcol, mcol in (("scalp_trades.csv", "date_uk", "profit_gbp", "market"),
                                   ("strategy_trades.csv", "closed_uk", "profit_gbp", "market"),
                                   ("day_trades.csv", "date", "profit_gbp", "market")):
        p = os.path.join(HERE, path)
        if os.path.exists(p):
            with open(p) as f:
                for r in csv.DictReader(f):
                    if str(r.get(dcol, "")).startswith(day) and r.get(pcol, "") != "":
                        rows.append((path.split("_")[0], r.get(mcol), float(r[pcol])))
    return rows


def main(day=None):
    from zoneinfo import ZoneInfo
    day = day or dt.datetime.now(ZoneInfo("Europe/London")).strftime("%Y-%m-%d")
    ig = bot.IG(bot.load_login())
    ig.login()
    acc = ig.req("GET", "/accounts", 1).get("accounts", [])
    tx = ig_history(ig, day)
    deals = [t for t in tx if t.get("transactionType") == "DEAL"]
    other = [t for t in tx if t.get("transactionType") != "DEAL"]
    mine = ours(day)
    out = []
    p = out.append
    p("RECONCILE %s (IG DEMO) - made %s UTC" % (day, dt.datetime.utcnow().strftime("%H:%M")))
    for a in acc:
        b = a.get("balance") or {}
        p("IG account %s: balance £%.2f, open P/L £%.2f, available £%.2f, deposit (margin) £%.2f"
          % (a.get("accountId"), b.get("balance", 0), b.get("profitLoss", 0), b.get("available", 0), b.get("deposit", 0)))
    import json
    known = set()
    for f, path in (("scalp_state.json", ("open",)), ("strategy_state.json", ("open",)), ("day_state.json", ("markets",))):
        try:
            st = json.load(open(f))
            v = st.get(path[0], {})
            for x in (v.values() if isinstance(v, dict) else v):
                if isinstance(x, dict) and x.get("dealId"):
                    known.add(x["dealId"])
        except Exception:  # noqa: BLE001
            pass
    p("")
    p("OPEN ON IG NOW (marked ORPHAN if no bot state knows it):")
    for q in ig.req("GET", "/positions", 2).get("positions", []):
        pos, mk = q["position"], q["market"]
        p("  %-7s %-28s %-4s %5s at %-9s opened %s  %s" % ("" if pos["dealId"] in known else "ORPHAN", mk.get("instrumentName", "")[:28],
          pos["direction"], pos["size"], pos["level"], pos.get("createdDate", "")[:16], pos["dealId"]))
    ig_total = sum(gbp(t.get("profitAndLoss")) for t in deals)
    p("")
    p("Closed trades: IG booked %d, our logs have %d" % (len(deals), len(mine)))
    p("Profit/loss:   IG says £%.2f, our logs say £%.2f, difference £%.2f" % (ig_total, sum(x[2] for x in mine), ig_total - sum(x[2] for x in mine)))
    if other:
        p("Other money moves on IG today (funding, fees, adjustments): £%.2f" % sum(gbp(t.get("profitAndLoss")) for t in other))
        for t in other:
            p("   %s %s %s" % (t.get("date"), t.get("transactionType"), t.get("profitAndLoss")))
    # per market
    p("")
    p("%-26s %8s %8s %8s %8s %8s" % ("By market", "IG n", "IG £", "log n", "log £", "diff £"))
    names = sorted({t.get("instrumentName", "?") for t in deals} | {x[1] for x in mine})
    for n in names:
        it = [gbp(t.get("profitAndLoss")) for t in deals if t.get("instrumentName", "") == n
              or (n and n.lower() in t.get("instrumentName", "").lower())]
        lt = [x[2] for x in mine if x[1] == n]
        if not it and not lt:
            continue
        p("%-26s %8d %8.2f %8d %8.2f %8.2f" % (n[:26], len(it), sum(it), len(lt), sum(lt), sum(it) - sum(lt)))
    p("")
    p("IG's own list (newest first):")
    for t in deals[:150]:
        p("  %s  %-28s size %-6s open %-10s close %-10s %s" % (t.get("dateUtc", t.get("date")), t.get("instrumentName", "")[:28], t.get("size"),
                                                            t.get("openLevel"), t.get("closeLevel"), t.get("profitAndLoss")))
    text = "\n".join(out)
    print(text)
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "reconcile.txt"), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else None)
