"""
Day strategy (IG DEMO only): Crabel's 'stretch' breakout on Germany 40, France 40 and EU Stocks 50.

  8:00am UK : read IG's own 8am opening price. stretch = 10-day average of min(high-open, open-low), from the
              last 10 sessions (as a % of the open). Buy level = open + stretch, sell level = open - stretch.
  all day   : watch IG's prices every 20 seconds. Whichever level breaks first, trade that way (one trade per market
              per day), with a safety stop at the OTHER level.
  4:00pm UK : close everything.

GitHub runs it in two parts (a job can last 6 hours): 7:40am-1:30pm and 1:20pm-4pm. The state is kept in
day_state.json between them. Every trade goes to day_trades.csv with IG's real spread.
Commands:  python day_bot.py run [--dry]      python day_bot.py status
"""
import csv
import datetime as dt
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

import bot
import basket_bot as bb

LDN = ZoneInfo("Europe/London")
STATE = os.path.join(bot.HERE, "day_state.json")
LOG = os.path.join(bot.HERE, "day_trades.csv")
# name, epic guess, IG search term, Yahoo symbol for the 10-day stretch (a fund with real traded prices)
MARKETS = [("Germany 40", "IX.D.DAX.DAILY.IP", "Germany 40", "EXS1.DE"),
           # France 40 removed 18 Dec (user): lost on 15, 16 and 17 Dec
           ("EU Stocks 50", "IX.D.STXE.DAILY.IP", "EU Stocks 50", "EXW1.DE")]
POLL_S = 20
PART1_END, PART2_START, CLOSE_AT = dt.time(13, 30), dt.time(13, 20), dt.time(16, 0)


def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(st):
    with open(STATE, "w") as f:
        json.dump(st, f, indent=1, sort_keys=True)


def log(row):
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["date", "market", "direction", "stake_gbp_per_pt", "open_8am", "stretch", "entry_time_uk", "entry",
                        "spread_at_entry", "spread_bp", "exit_time_uk", "exit", "points", "profit_gbp", "result_bp", "how_closed"])
        w.writerow(row)


def stretch_frac(sym, today):
    import yfinance as yf
    df = yf.download(sym, period="2mo", interval="1d", progress=False, auto_adjust=False)
    if df is None or df.empty:
        return None
    if df.columns.nlevels > 1:
        df.columns = df.columns.get_level_values(0)
    rows = [(t.date(), float(r["Open"]), float(r["High"]), float(r["Low"])) for t, r in df.iterrows()
            if t.date() < today and r["Open"] > 0]
    rows = rows[-10:]
    if len(rows) < 10:
        return None
    return sum(min(h - o, o - l) / o for _, o, h, l in rows) / 10


def ig_8am(ig, epic, today):
    """IG's own price at 8:00am UK (the open of the 8:00 one-minute bar). Costs ~5 points of IG's allowance."""
    target = dt.datetime(today.year, today.month, today.day, 8, tzinfo=LDN).astimezone(dt.timezone.utc)
    for a in (target, target.astimezone(LDN).replace(tzinfo=None)):  # IG's from/to: try UTC, then UK clock time
        a = a.replace(tzinfo=None)
        q = {"resolution": "MINUTE", "from": (a - dt.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S"),
             "to": (a + dt.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S"), "pageSize": 0}
        d = ig.req("GET", "/prices/" + epic, 3, params=q)
        for p in d.get("prices", []):
            b = bot.to_bar(p)
            if b and b["t"] == target:
                return b["o"]
    return None


def already_broke(ig, epic, today, up, dn):
    """If we start late: did today's price already reach a level since 8am? Uses IG hourly bars (a few points)."""
    now = dt.datetime.now(dt.timezone.utc)
    start = dt.datetime(today.year, today.month, today.day, 8, tzinfo=LDN).astimezone(dt.timezone.utc)
    if now - start < dt.timedelta(minutes=15):
        return None
    q = {"resolution": "HOUR", "from": start.strftime("%Y-%m-%dT%H:%M:%S"), "to": now.strftime("%Y-%m-%dT%H:%M:%S"), "pageSize": 0}
    try:
        got = ig.req("GET", "/prices/" + epic, 3, params=q).get("prices", [])
    except bot.IGError:
        return "possibly (can't check: IG's weekly data allowance is used up)" if now - start > dt.timedelta(minutes=20) else None
    bars = [b for b in (bot.to_bar(p) for p in got) if b and b["t"] >= start]
    for b in bars:
        if b["h"] >= up and b["l"] <= dn:
            return "both ways at %s" % b["t"].astimezone(LDN).strftime("%H:%M")
        if b["h"] >= up:
            return "UP at %s" % b["t"].astimezone(LDN).strftime("%H:%M")
        if b["l"] <= dn:
            return "DOWN at %s" % b["t"].astimezone(LDN).strftime("%H:%M")
    return None


def scan(ig):
    """Show today's levels (as saved by the day bot) against live prices. Uses no price-history allowance."""
    now = dt.datetime.now(LDN)
    st = load()
    if st.get("date") != now.date().isoformat():
        print("  (levels not set yet - the day bot sets them at 8am UK on weekdays)")
        return
    for name, m in st.get("markets", {}).items():
        sn = bb.snapshot(ig, m["epic"])
        mid = (sn["bid"] + sn["offer"]) / 2 if sn["bid"] else 0
        where = "ABOVE the buy level" if mid >= m["up"] else "BELOW the sell level" if mid <= m["dn"] else "between the levels"
        trade = ("in a %s trade from %s" % (m["dir"], m["entry"])) if m.get("dealId") and not m.get("closed") else \
            "closed for today" if m.get("closed") else "done for today" if m["traded"] else "waiting for a break"
        print("  %-13s BUY above %.1f / SELL below %.1f, now %.1f (%s) - %s" % (name, m["up"], m["dn"], mid, where, trade))


def setup(ig, st, today, dry):
    print("Setting up today's levels:")
    st.clear()
    st.update({"date": today.isoformat(), "markets": {}})
    bstate = bb.load_state()
    for name, guess, term, ysym in MARKETS:
        epic = bb.resolve(ig, bstate, name, guess, term)
        if not epic:
            print("  %-13s not found on IG" % name)
            continue
        try:
            o = ig_8am(ig, epic, today)
        except bot.IGError as e:
            print("  %-13s IG wouldn't give the 8am price (%s)" % (name, "weekly data allowance used up" if "allowance" in str(e) else str(e)[:80]))
            o = None
        if not o and dt.datetime.now(LDN).time() < dt.time(8, 20):
            sn = bb.snapshot(ig, epic)
            if sn["bid"]:
                o = (sn["bid"] + sn["offer"]) / 2
                print("  %-13s using the live price at %s as the open: %.1f" % (name, dt.datetime.now(LDN).strftime("%H:%M"), o))
        fr = stretch_frac(ysym, today)
        if not o or not fr:
            print("  %-13s couldn't get %s - no trade today" % (name, "IG's 8am price" if not o else "the 10-day stretch"))
            continue
        s = o * fr
        st["markets"][name] = {"epic": epic, "open": o, "stretch": round(s, 2), "up": round(o + s, 1), "dn": round(o - s, 1),
                               "traded": False}
        print("  %-13s 8am %.1f, stretch %.1f pts (%.2f%%): BUY above %.1f, SELL below %.1f" % (name, o, s, fr * 100, o + s, o - s))
        broke = already_broke(ig, epic, today, o + s, o - s)
        if broke:
            st["markets"][name]["traded"] = True
            print("  %-13s already broke %s earlier today - the rule is first break only, so no trade today" % ("", broke))
    if not dry:
        save(st)
        bb.git_save("Day bot levels", ["day_state.json"])


def check(ig, st, dry):
    for name, m in st["markets"].items():
        if m["traded"]:
            continue
        sn = bb.snapshot(ig, m["epic"])
        if sn["status"] != "TRADEABLE" or not sn["bid"]:
            continue
        side = "BUY" if sn["offer"] >= m["up"] else "SELL" if sn["bid"] <= m["dn"] else None
        if not side:
            continue
        mid = (sn["bid"] + sn["offer"]) / 2
        stop_d = round(abs(mid - (m["dn"] if side == "BUY" else m["up"])), 1)
        stake = bb.size_for(sn, mid, "main|" + name)
        if stake is None or bb.paused() or not bb.room_for(ig, stake * mid * 0.05):
            why = "paused (bankroll too low)" if bb.paused() else "IG's smallest bet is too big for the bankroll" if stake is None else "total margin cap reached"
            print("%s %s broke, but skipped: %s" % (dt.datetime.now(LDN).strftime("%H:%M"), name, why))
            m["traded"] = True
            save(st)  # remember the skip (without this it logged the same skip every 20 seconds)
            continue
        print("%s %s broke %s: %s £%.2f/pt at ~%.1f, stop %.1f pts away (spread %.2f)"
              % (dt.datetime.now(LDN).strftime("%H:%M:%S"), name, "UP" if side == "BUY" else "DOWN", side, stake, mid, stop_d,
                 sn["offer"] - sn["bid"]))
        m["traded"] = True
        stop_d = max(stop_d, 1.0, round(sn.get("min_gstop", 0) * 1.05, 1) if bb.cfg()["GUARANTEED_STOPS"] else 0)
        why = bb.safety_block(stake * stop_d)
        if why:
            print("  skipped: %s" % why)
            continue
        if dry:
            continue
        res = bb.open_guarded(ig, side, stop_d, m["epic"], stake, sn)
        if res.get("dealStatus") != "ACCEPTED":
            print("  IG rejected it: %s" % res.get("reason", res))
            continue
        bb.carry_commit("main|" + name, sn["min"] * bb.scale(), sn["min"], stake)
        m.update({"dealId": res["dealId"], "dir": side, "size": stake, "entry": res.get("level") or mid,
                  "stopLevel": res.get("stopLevel"), "spread": sn["offer"] - sn["bid"],
                  "entry_time": dt.datetime.now(LDN).strftime("%H:%M")})
        save(st)
        bot.notify("%s %s (day breakout)" % (side, name), bb.money_msg(stake, m["entry"], m.get("stopLevel"), stake * mid * sn["margin"],
                                                                      stake * stop_d, m["spread"] * stake, bb.bankroll(), bb.open_margin(ig)),
                   "arrow_up" if side == "BUY" else "arrow_down")
        bb.git_save("Day bot trade", ["day_state.json", "day_trades.csv"])


TAKE_PROFIT_GBP = 2.5  # (raised from £2, 17 Dec) 17 Dec, user: day trades too: close any day trade over £2 in open profit


def take_profit(ig, st):
    """Close any open day trade whose profit at the closing price is over TAKE_PROFIT_GBP."""
    hit = set()
    for name, m in st.get("markets", {}).items():
        if not m.get("dealId") or m.get("closed"):
            continue
        sn = bb.snapshot(ig, m["epic"])
        if sn["status"] != "TRADEABLE" or not sn["bid"]:
            continue
        d = 1 if m["dir"] == "BUY" else -1
        if ((sn["bid"] if d > 0 else sn["offer"]) - m["entry"]) * d * m["size"] > TAKE_PROFIT_GBP:
            hit.add(name)
    if hit:
        close_all(ig, st, False, only=hit, label="over £%g profit: taken" % TAKE_PROFIT_GBP)


def close_all(ig, st, dry, only=None, label="4pm close"):
    live = {p["position"]["dealId"] for p in ig.req("GET", "/positions", 2).get("positions", [])}
    for name, m in st.get("markets", {}).items():
        if not m.get("dealId") or m.get("closed") or (only is not None and name not in only):
            continue
        d = 1 if m["dir"] == "BUY" else -1
        if m["dealId"] not in live:
            lvl, how = m.get("stopLevel"), "stop hit (the other level)"
        elif dry:
            print("would close", name)
            continue
        else:
            res = ig.close(m["dealId"], m["dir"], m["size"])
            if res.get("dealStatus") != "ACCEPTED":
                print("  %s: IG would not close it: %s" % (name, res.get("reason", res)))
                continue
            lvl, how = res.get("level"), label
        pts = (float(lvl) - m["entry"]) * d if lvl else None
        log([st["date"], name, m["dir"], m["size"], m["open"], m["stretch"], m["entry_time"], m["entry"], round(m["spread"], 2),
             round(m["spread"] / m["entry"] * 1e4, 2), dt.datetime.now(LDN).strftime("%H:%M"), lvl,
             None if pts is None else round(pts, 1), None if pts is None else round(pts * m["size"], 2),
             None if pts is None else round(pts / m["entry"] * 1e4, 2), how])
        print("closed %-13s %s: %s pts (%s)" % (name, m["dir"], "?" if pts is None else "%+.1f" % pts, how))
        bot.notify("CLOSED %s %s" % (name, "?" if pts is None else bot.money(pts * m["size"])),
                   "%s pts (day breakout, %s)\nMargin of £%.2f returned to your balance.\nResult after costs: %s (spread cost was £%.2f)\nBalance now £%.2f"
                   % ("?" if pts is None else "%+.1f" % pts, how, m["size"] * m["entry"] * 0.05,
                      "?" if pts is None else bot.money(pts * m["size"]), m["spread"] * m["size"], bb.bankroll() + (pts or 0) * m["size"]),
                   "white_check_mark" if (pts or 0) > 0 else "x")
        m["closed"] = True
    if not dry:
        save(st)
        bb.git_save("Day bot closed", ["day_state.json", "day_trades.csv"])


def run(dry=False):
    if os.path.exists(bot.STOP_FILE):
        print("STOP.txt found - day bot paused.")
        return
    now = dt.datetime.now(LDN)
    if now.weekday() >= 5 or now.time() < dt.time(7, 30):
        print("Not a trading time (%s)." % now.strftime("%a %H:%M"))
        return
    today = now.date()
    st = load()
    if st.get("date") != today.isoformat() and now.time() >= CLOSE_AT:
        print("After 4pm and nothing set up today.")
        return
    ig = bot.IG(bot.load_login())
    print("Connected to IG DEMO (%s)%s" % (ig.login().get("currentAccountId"), " - DRY RUN" if dry else ""))
    end = dt.datetime.combine(today, PART1_END if now.time() < PART2_START else CLOSE_AT, LDN)
    while dt.datetime.now(LDN) < dt.datetime.combine(today, dt.time(8, 1), LDN):
        time.sleep(15)
    if st.get("date") != today.isoformat():
        setup(ig, st, today, dry)
    print("Watching until %s UK..." % end.strftime("%H:%M"))
    last_login = time.time()
    while dt.datetime.now(LDN) < end:
        if not all(m["traded"] for m in st["markets"].values()):
            try:
                check(ig, st, dry)
            except (bot.IGError, OSError) as e:
                print("  (IG hiccup: %s - carrying on)" % str(e)[:120])
        if time.time() - last_login > 3 * 3600:  # keep the session fresh
            ig.login()
            last_login = time.time()
        time.sleep(POLL_S)
    if end.time() == CLOSE_AT:
        close_all(ig, st, dry)
    print("Done for this part.")


# The watcher now runs the day strategy itself (GitHub often skips this job's own timers).
# Today's separate job runs until 13:30; the watcher takes over after that.
HANDOVER = dt.datetime(2026, 12, 15, 13, 31, tzinfo=LDN)
_pulled = []


def tick(ig):
    """One 20-second step of the day strategy, called by the watcher."""
    now = dt.datetime.now(LDN)
    if now.weekday() >= 5 or now.time() < dt.time(8, 1) or now < HANDOVER or os.path.exists(bot.STOP_FILE):
        return
    if not _pulled and os.environ.get("GITHUB_ACTIONS"):  # pick up anything the separate day job saved
        import subprocess
        subprocess.run(["git", "pull", "--rebase", "--autostash", "-q"], cwd=bot.HERE, capture_output=True)
        _pulled.append(1)
    st, today = load(), now.date()
    off = bot.read_kv(bot.SETTINGS_FILE).get("DAY_BREAKOUT", "1").strip() == "0"  # 0 = no new day trades (open ones still close)
    if st.get("date") != today.isoformat():
        if off:
            return
        if now.time() < CLOSE_AT:
            setup(ig, st, today, False)
        return
    if now.time() >= CLOSE_AT:
        if any(m.get("dealId") and not m.get("closed") for m in st["markets"].values()):
            close_all(ig, st, False)
        return
    if not off and not all(m["traded"] for m in st["markets"].values()):
        check(ig, st, False)
    if any(m.get("dealId") and not m.get("closed") for m in st["markets"].values()):
        take_profit(ig, st)


def status():
    st = load()
    print("Today (%s):" % st.get("date"))
    for n, m in st.get("markets", {}).items():
        print("  %-13s levels %s / %s, %s" % (n, m["up"], m["dn"], ("%s at %s" % (m.get("dir"), m.get("entry"))) if m.get("dealId") else "no trade yet"))
    if os.path.exists(LOG):
        with open(LOG) as f:
            rows = [r for r in csv.DictReader(f) if r["profit_gbp"]]
        if rows:
            print("%d closed day trades, total %s, average spread %.1fbp" % (len(rows), bot.money(sum(float(r["profit_gbp"]) for r in rows)),
                                                                           sum(float(r["spread_bp"]) for r in rows) / len(rows)))


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if a[:1] == ["run"]:
            run("--dry" in a)
        elif a[:1] == ["status"]:
            status()
        else:
            print(__doc__)
    except bot.IGError as e:
        print("\nIG problem:", e)
        sys.exit(1)
