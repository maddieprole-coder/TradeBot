"""
5-MIN ORB ON MORE MARKETS - the one scalp that held up (indices), tried on every other index, gold and FX
open that IG offers. 3 years of 1-minute prices, after IG's spread. TRAIN before the split, judged on the unseen
TEST period. Places no trades. Writes results/scalp-orb-more.txt
"""
import datetime as dt
import os
from zoneinfo import ZoneInfo

import scalp_long_test as L
import scalp_research as R

NY, LDN = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")
TKY, SYD, HK = ZoneInfo("Asia/Tokyo"), ZoneInfo("Australia/Sydney"), ZoneInfo("Asia/Hong_Kong")
# inst: (name, IG spread in bp (approx., busy hours), time zone, open, close)
MK = {
    "usa500idxusd": ("US 500 (live now)", 0.71, NY, (9, 30), (15, 59)),
    "usatechidxusd": ("US Tech 100 (live now)", 0.46, NY, (9, 30), (15, 59)),
    "deuidxeur": ("Germany 40 (live now)", 0.59, LDN, (8, 0), (16, 25)),
    "fraidxeur": ("France 40 (live now)", 1.46, LDN, (8, 0), (16, 25)),
    "usa30idxusd": ("Wall Street (US 30)", 0.55, NY, (9, 30), (15, 59)),
    "ussc2000idxusd": ("US Russell 2000", 1.3, NY, (9, 30), (15, 59)),
    "gbridxgbp": ("FTSE 100", 0.93, LDN, (8, 0), (16, 25)),
    "eusidxeur": ("EU Stocks 50", 2.0, LDN, (8, 0), (16, 25)),
    "espidxeur": ("Spain 35", 3.0, LDN, (8, 0), (16, 25)),
    "nldidxeur": ("Netherlands 25", 3.2, LDN, (8, 0), (16, 25)),
    "cheidxchf": ("Switzerland 20", 3.5, LDN, (8, 0), (16, 15)),
    "itaidxeur": ("Italy 40", 2.8, LDN, (8, 0), (16, 25)),
    "ausidxaud": ("Australia 200", 1.2, SYD, (10, 0), (15, 55)),
    "jpnidxjpy": ("Japan 225", 1.8, TKY, (9, 0), (14, 55)),
    "hkgidxhkd": ("Hong Kong 50", 3.0, HK, (9, 30), (15, 55)),
    "xauusd": ("Gold, US open", 0.75, NY, (8, 20), (13, 25)),
    "eurusd": ("EUR/USD, London open", 0.65, LDN, (8, 0), (16, 25)),
    "gbpusd": ("GBP/USD, London open", 0.90, LDN, (8, 0), (16, 25)),
    "usdjpy": ("USD/JPY, Tokyo open", 0.70, TKY, (9, 0), (14, 55)),
}


def main():
    lines, picks = [], []
    p = lines.append
    p("5-MIN ORB ON MORE MARKETS - 3 years of 1-minute prices, AFTER IG's spread. Made %s UTC"
      % dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M"))
    p("Direction of the first 5-minute bar; stop at its other end; target 2/5/10x the risk or hold to the close.")
    p("TRAIN before %s, TEST after (unseen). Held up = positive on TRAIN and positive with t over 2 on TEST.\n" % R.SPLIT.date())
    fk = R.fake(700)
    R.judge("FAKE RANDOM PRICES (cost 1bp: must show about -1)", R.orb5(fk, 1.0, LDN, (8, 0), (16, 25)), p, [])
    del fk
    for k, (nm, sp, tz, o, c) in MK.items():
        b = L.load(k)
        if len(b) < 5000:
            p("%s: no data\n" % nm)
            continue
        res = R.orb5(b, sp, tz, o, c)
        res.update({k2 + " (no cost)": [(t, r + sp) for t, r in v] for k2, v in R.orb5(b, sp, tz, o, c).items()
                    if "hold to close" in k2})
        R.judge("%s (spread %.2fbp)" % (nm, sp), res, p, picks)
        del b
    p("VERDICT - held up (after IG's spread):")
    picks = [w for w in picks if "no cost" not in w[1]]
    for w in picks:
        p("   %-40s %-36s TEST %s" % w)
    if not picks:
        p("   none")
    text = "\n".join(lines)
    print(text)
    os.makedirs("results", exist_ok=True)
    with open("results/scalp-orb-more.txt", "w") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()
