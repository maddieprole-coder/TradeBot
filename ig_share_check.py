"""
IG SHARE CHECK (IG DEMO, read only - places no trades): for some UK and US shares, what is IG's smallest
spread bet, how much margin does it need, and how wide is the spread? Writes results/ig-share-check.txt
"""
import datetime as dt
import os

import bot

SHARES = ["Lloyds", "Barclays", "Vodafone", "BP", "Rolls-Royce", "HSBC", "Tesco", "Glencore", "Ocado", "easyJet",
          "Apple", "Tesla", "Nvidia", "AMD", "Ford", "Intel", "Palantir", "Snap", "Carnival", "Nio"]


def main():
    ig = bot.IG(bot.load_login())
    ig.login()
    out = ["IG SHARE CHECK (demo, read only). Made %s UTC" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
           "%-12s %-34s %-30s %8s %10s %8s %9s %8s %s" % ("search", "IG name", "epic", "min bet", "price", "margin%",
                                                       "min margin", "spread", "status")]
    for term in SHARES:
        try:
            d = ig.req("GET", "/markets", 1, params={"searchTerm": term})
            ms = [m for m in d.get("markets", []) if m.get("expiry") == "DFB" and m.get("instrumentType") == "SHARES"]
            if not ms:
                out.append("%-12s (no share spread bet found)" % term)
                continue
            m = ms[0]
            det = ig.req("GET", "/markets/" + m["epic"], 3)
            ins, rules, sn = det["instrument"], det["dealingRules"], det["snapshot"]
            mn = float((rules.get("minDealSize") or {}).get("value") or 0)
            bid, off = sn.get("bid"), sn.get("offer")
            mid = (bid + off) / 2 if bid and off else None
            bands = ins.get("marginDepositBands") or []
            mf = float(bands[0]["margin"]) if bands else float(ins.get("marginFactor") or 0)
            need = mn * mid * mf / 100 if mid else None
            spr = (off - bid) / mid * 1e4 if mid else None
            out.append("%-12s %-34s %-30s %8s %10s %8s %9s %8s %s" % (
                term, ins.get("name", "")[:34], m["epic"][:30], mn, mid, mf,
                "£%.0f" % need if need else "-", "%.1fbp" % spr if spr else "-", sn.get("marketStatus")))
        except bot.IGError as e:
            out.append("%-12s error: %s" % (term, str(e)[:120]))
    out.append("min margin = smallest bet x price (in points) x margin%. The scalp pot is £100.")
    text = "\n".join(out)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/ig-share-check.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
