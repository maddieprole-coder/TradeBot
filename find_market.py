"""
Find IG DEMO markets by name and show the smallest bet and the margin it needs (no trades, no price-history allowance).
  python find_market.py gold
Writes results/find-<term>.txt
"""
import os
import sys

import bot


def main(terms):
    ig = bot.IG(bot.load_login())
    ig.login()
    out = []
    seen = set()
    for term in terms:
        for m in ig.req("GET", "/markets", 1, params={"searchTerm": term}).get("markets", []):
            if m["epic"] in seen:
                continue
            seen.add(m["epic"])
            try:
                d = ig.req("GET", "/markets/" + m["epic"], 3)
            except bot.IGError as e:
                out.append("%-34s %-38s error %s" % (m["epic"], m.get("instrumentName", "")[:38], str(e)[:60]))
                continue
            ins, rules, sn = d.get("instrument", {}), d.get("dealingRules", {}), d.get("snapshot", {})
            mn = float((rules.get("minDealSize") or {}).get("value") or 0)
            mf = float(ins.get("marginFactor") or 0) / 100 if ins.get("marginFactorUnit", "PERCENTAGE") == "PERCENTAGE" else None
            bid, offer = sn.get("bid"), sn.get("offer")
            mid = (bid + offer) / 2 if bid and offer else None
            need = mn * mid * mf if mid and mf else None
            out.append("%-34s %-38s %-8s min %-6s margin %-6s price %-10s spread %-6s => smallest bet needs %s  %s"
                       % (m["epic"], ins.get("name", m.get("instrumentName", ""))[:38], m.get("expiry", ""), mn,
                          "%.1f%%" % (mf * 100) if mf else "?", mid, round(offer - bid, 2) if mid else "?",
                          "£%.0f" % need if need else "?", sn.get("marketStatus", "")))
    out.sort(key=lambda l: float(l.split("needs £")[1].split()[0]) if "needs £" in l else 9e9)
    text = "IG DEMO markets matching %s, cheapest first\n\n" % ", ".join(terms) + "\n".join(out)
    print(text)
    os.makedirs(os.path.join(bot.HERE, "results"), exist_ok=True)
    with open(os.path.join(bot.HERE, "results", "find-%s.txt" % terms[0].replace(" ", "-")), "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main(sys.argv[1:] or ["gold"])
