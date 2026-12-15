"""Print 1-minute bid prices (Dukascopy) around given UK times for a few markets. Places no trades."""
import datetime as dt
import os
import sys

import scalp_long_test as L

out = []
for inst in sys.argv[2:]:
    b = L.load(inst)
    for hm in sys.argv[1].split(","):
        h, m = map(int, hm.split(":"))
        x = [y for y in b if y["uk"].date() == dt.date(2026, 12, 15) and (y["uk"].hour, y["uk"].minute) == (h, m)]
        out.append("%s %s UK: %s" % (inst, hm, x[0]["c"] if x else "no data"))
text = "\n".join(out)
print(text)
os.makedirs("results", exist_ok=True)
open("results/price-at.txt", "w").write(text + "\n")
