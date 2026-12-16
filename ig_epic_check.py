"""IG EPIC CHECK (demo, read only, no trades): can the scalp bot find each ORB / trial market, and what does its
smallest bet need? Writes results/ig-epic-check.txt"""
import datetime as dt
import os

import basket_bot as bb
import bot
import scalp


def main():
    ig = bot.IG(bot.load_login())
    ig.login()
    names = sorted(set(scalp.ORB) | {c[0] for c in scalp.TRIAL.values()} | scalp.GOTOBI)
    names += [n for n in os.environ.get("EXTRA", "EU Stocks 50,Spain 35").split(",") if n and n not in names]
    out = ["IG EPIC CHECK %s UTC" % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M")]
    for name in names:
        m = next((m for m in scalp.MARKETS if m[0] == name), None) or {"EU Stocks 50": (name, "IX.D.STXE.DAILY.IP", "EU Stocks 50")}.get(name)
        if not m:
            out.append("%-16s NOT IN MARKETS" % name)
            continue
        try:
            epic = bb.resolve(ig, {"epics": {}}, name, m[1], m[2])
            if not epic:
                out.append("%-16s no epic found (searched %r)" % (name, m[2]))
                continue
            sn = bb.snapshot(ig, epic)
            mid = (sn["bid"] + sn["offer"]) / 2 if sn["bid"] else 0
            out.append("%-16s %-24s min £%s/pt  margin %.0f%%  smallest-bet margin £%.0f  spread %.2f  %s"
                       % (name, epic, sn["min"], sn["margin"] * 100, sn["min"] * mid * sn["margin"],
                          (sn["offer"] or 0) - (sn["bid"] or 0), sn["status"]))
        except bot.IGError as e:
            out.append("%-16s error %s" % (name, str(e)[:120]))
    text = "\n".join(out)
    print(text)
    os.makedirs("results", exist_ok=True)
    open("results/ig-epic-check.txt", "w").write(text + "\n")


if __name__ == "__main__":
    main()
