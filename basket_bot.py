"""
Basket bot (IG DEMO only). Runs from GitHub on a schedule and decides what to do from the current time.

  OVERNIGHT BASKET  (Sunday-Thursday nights)
    11pm UK : for each basket market that FELL today, BUY. (After IG's 10pm funding cut-off, and after the US
              futures' 10-11pm break, so no overnight funding is charged.) Safety stop on every trade.
    2pm UK  : sell them all, before the US open.
  EXPIRY FRIDAY  (3rd Friday of each month)
    8am UK        : SELL Germany 40 (France removed 18 Dec). Close ~4:25pm UK.
    9:30am NY     : SELL US 500, US Tech 100, Russell 2000.   Close ~3:50pm NY.

Every trade is logged to strategy_trades.csv with IG's REAL spread at entry, so we learn the true costs.
Commands:  python basket_bot.py auto      (what GitHub runs)
           python basket_bot.py auto --dry   (show what it would do, place nothing)
           python basket_bot.py status
"""
import csv
import datetime as dt
import json
import os
import sys
from zoneinfo import ZoneInfo

import bot

LDN, NY = ZoneInfo("Europe/London"), ZoneInfo("America/New_York")
STATE = os.path.join(bot.HERE, "strategy_state.json")
LOG = os.path.join(bot.HERE, "strategy_trades.csv")

# name, epic guess, search term. The bot checks each epic on IG and searches if the guess is wrong.
BASKET = [("US 500", "IX.D.SPTRD.DAILY.IP", "US 500"), ("US Tech 100", "IX.D.NASDAQ.DAILY.IP", "US Tech 100"),
          ("Russell 2000", "IX.D.RUSSELL.DAILY.IP", "US Russell 2000"), ("Gold", "MT.D.GC.Month1.IP", "Gold"),
          ("EUR/GBP", "CS.D.EURGBP.TODAY.IP", "EUR/GBP"),
          ("USD/CAD", "CS.D.USDCAD.TODAY.IP", "USD/CAD"), ("EUR/JPY", "CS.D.EURJPY.TODAY.IP", "EUR/JPY")]
# The tested rule (night_test.py): buy only if the price is lower than 24 hours earlier, measured on Yahoo's hourly prices,
# and the round-trip cost the test assumed (bp). At 11pm IG's spreads are often far wider than that (e.g. EUR/JPY 10bp
# instead of 1.5bp), which would wipe out the edge: so the bot waits for the spread to come back to normal.
BASKET_YAHOO = {"US 500": "ES=F", "US Tech 100": "NQ=F", "Russell 2000": "RTY=F", "Gold": "GC=F",
                "EUR/GBP": "EURGBP=X", "USD/CAD": "CAD=X", "EUR/JPY": "EURJPY=X"}
BASKET_COST_BP = {"US 500": 2.5, "US Tech 100": 2.5, "Russell 2000": 4.0, "Gold": 2.0, "EUR/GBP": 1.5, "USD/CAD": 1.5, "EUR/JPY": 1.5}
SPREAD_SLACK = 1.5  # enter only while the spread is at most 1.5x the cost the test assumed
GIVE_UP_AT = (23, 50)  # still too wide by 23:50 UK -> no trade in that market tonight


def move_24h(name):
    """% change over the last 24 hours on Yahoo's hourly prices (exactly how the test decided 'down'). None if unavailable."""
    sym = BASKET_YAHOO.get(name)
    if not sym:
        return None
    try:
        import yfinance as yf
        df = yf.download(sym, period="5d", interval="1h", progress=False, auto_adjust=True)
        if df is None or df.empty:
            return None
        if df.columns.nlevels > 1:
            df.columns = df.columns.get_level_values(0)
        df = df.dropna()
        last_t, last = df.index[-1], float(df["Close"].iloc[-1])
        before = df[df.index <= last_t - dt.timedelta(hours=24)]
        if before.empty:
            return None
        return (last / float(before["Close"].iloc[-1]) - 1) * 100
    except Exception:  # noqa: BLE001
        return None


EXPIRY_EU = [("Germany 40", "IX.D.DAX.DAILY.IP", "Germany 40")]  # France 40 removed 18 Dec (user: "it is just a big loser")
EXPIRY_EU_CLOSE_TOO = ["France 40"]  # still close an expiry trade opened before the removal
EXPIRY_US = BASKET[:3]

DEFAULTS = {"START_BANKROLL_GBP": 100, "MAX_MARGIN_PCT_PER_TRADE": 30, "MAX_MARGIN_PCT_TOTAL": 90, "PAUSE_BELOW_PCT": 50,
            "BASKET_STOP_PCT": 3.0, "FX_STOP_PCT": 1.0, "EXPIRY_STOP_PCT": 1.5, "BASKET_MAX_TRADES": 8,
            # black-swan safety
            "GUARANTEED_STOPS": 1,        # 1 = IG guaranteed stops on overnight/expiry/day trades: the loss can't go past the stop, even on a gap
            "DAILY_LOSS_LIMIT_PCT": 5,    # a day's closed losses reach 5% of the pot -> no new trades until tomorrow
            "MAX_RISK_PCT_TOTAL": 35,     # all open trades together may lose at most 35% of the pot if every stop is hit
            "CRASH_SKIP_PCT": 4}          # overnight basket won't buy a market that fell more than 4% today (panic day)
START_DATE = "2026-12-14"  # trades before this date don't count towards the £100 bankroll


def cfg():
    d = dict(DEFAULTS)
    for k, v in bot.read_kv(bot.SETTINGS_FILE).items() if os.path.exists(bot.SETTINGS_FILE) else []:
        if k in d:
            try:
                d[k] = float(v)
            except ValueError:
                pass
    return d


# ---------------------------------------------------------------- state and log

def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"open": [], "done": {}, "epics": {}}


def save_state(st):
    st["done"] = {k: v for k, v in st["done"].items() if k >= (dt.date.today() - dt.timedelta(days=40)).isoformat()[:10] or not k[:4].isdigit()}
    with open(STATE, "w") as f:
        json.dump(st, f, indent=1, sort_keys=True)


def log(row):
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["strategy", "market", "direction", "stake_gbp_per_pt", "opened_uk", "open_level", "spread_at_open",
                        "spread_bp", "closed_uk", "close_level", "points", "profit_gbp", "result_bp", "how_closed"])
        w.writerow(row)


# ---------------------------------------------------------------- IG helpers

class Order:  # what bot.IG.open() needs
    expiry = "DFB"
    currency = "GBP"
    epic = None
    stake = 0


def resolve(ig, st, name, guess, term):
    if st["epics"].get(name) == "CS.D.USCGC.TODAY.IP":  # Spot Gold's smallest bet needs ~£183: use gold futures (~£7)
        del st["epics"][name]
    if name in st["epics"]:
        return st["epics"][name]
    epic = None
    for g in (guess, guess.replace(".DAILY.", ".CASH."), guess.replace(".CASH.", ".DAILY.")):
        try:
            ig.req("GET", "/markets/" + g, 3)
            epic = g
            break
        except bot.IGError as e:
            if "allowance" in str(e):
                raise
    if not epic:
        d = ig.req("GET", "/markets", 1, params={"searchTerm": term})
        for m in d.get("markets", []):
            if m.get("expiry") == "DFB" and m.get("instrumentName", "").lower().startswith(term.lower()):
                epic = m["epic"]
                break
    if epic:
        st["epics"][name] = epic
    return epic


def snapshot(ig, epic):
    d = ig.req("GET", "/markets/" + epic, 3)
    sn, rules, ins = d.get("snapshot", {}), d.get("dealingRules", {}), d.get("instrument", {})
    mf = ins.get("marginFactor")
    mf = float(mf) / 100 if mf and ins.get("marginFactorUnit", "PERCENTAGE") == "PERCENTAGE" else 0.05
    gs = rules.get("minControlledRiskStopDistance") or {}
    mid = (sn.get("bid") or 0) / 2 + (sn.get("offer") or 0) / 2
    gstop = float(gs.get("value") or 0) * (mid / 100 if gs.get("unit") == "PERCENTAGE" else 1)
    return {"bid": sn.get("bid"), "offer": sn.get("offer"), "pct": sn.get("percentageChange"),
            "status": sn.get("marketStatus"), "min": float((rules.get("minDealSize") or {}).get("value") or 0.5),
            "margin": mf, "min_gstop": gstop}


WIPED = {"expiry-friday"}  # 21 Dec, user: "wipe them from the history": rows stay in the CSV files but never count


def _wiped(path, r):
    """Expiry Friday and the day breakout were stopped and wiped from the pot and the dashboard on 21 Dec (user)."""
    return os.path.basename(path) == "day_trades.csv" or r.get("strategy") in WIPED


def _profits():
    """Every closed trade's £ result since START_DATE, from all three bots' logs."""
    out = []
    for path, pcol, dcol in ((LOG, "profit_gbp", "closed_uk"), (os.path.join(bot.HERE, "day_trades.csv"), "profit_gbp", "date")):
        if os.path.exists(path):
            with open(path) as f:
                out += [float(r[pcol]) for r in csv.DictReader(f)
                        if r.get(pcol) and r.get(dcol, "")[:10] >= START_DATE and r.get("strategy") != "test" and not _wiped(path, r)]
    if os.path.exists(bot.TRADE_LOG):  # swing trades: points x stake
        with open(bot.TRADE_LOG) as f:
            for r in csv.DictReader(f):
                if r.get("direction", "").startswith("SWING") and r.get("date_time_uk", "")[:10] >= START_DATE and r.get("points"):
                    out.append(float(r["points"]) * float(r["stake"]))
    return out


def bankroll():
    """Compounding balance: £100 start plus every closed trade's profit or loss."""
    return cfg()["START_BANKROLL_GBP"] + sum(_profits())


def scale():
    """How many times IG's minimum bet to use: grows with the bankroll, never below 1."""
    return max(1.0, bankroll() / cfg()["START_BANKROLL_GBP"])


def paused():
    c = cfg()
    return bankroll() < c["START_BANKROLL_GBP"] * c["PAUSE_BELOW_PCT"] / 100


CARRY = os.path.join(bot.HERE, "compound_carry.json")


def _carry():
    try:
        with open(CARRY) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def carry_peek(key, exact, minimum):
    """Exact compounding with IG's 1p steps: each market keeps a running tab of the fraction of a penny it
    was owed; when the tab reaches 1p, that bet is 1p bigger. On average the bet is exactly min x pot/£100."""
    base = max(minimum, int(exact * 100 + 1e-9) / 100)
    if exact <= minimum or not key:
        return round(base, 2)
    return round(base + 0.01, 2) if _carry().get(key, 0) + exact - base >= 0.01 - 1e-9 else round(base, 2)


def carry_commit(key, exact, minimum, stake):
    """Call once the bet is really placed."""
    if not key:
        return
    d = _carry()
    d[key] = 0.0 if exact <= minimum else round(min(0.01, max(-0.01, d.get(key, 0) + exact - stake)), 6)
    with open(CARRY, "w") as f:
        json.dump(d, f, indent=1, sort_keys=True)


def size_for(sn, mid, carry_key=None):
    """IG's minimum bet x the compounding scale (with the penny carry), kept within the per-trade margin cap.
    None if even the minimum is too big."""
    c, b = cfg(), bankroll()
    cap = b * c["MAX_MARGIN_PCT_PER_TRADE"] / 100
    per_pt_margin = mid * sn["margin"]
    if sn["min"] * per_pt_margin > cap:
        return None
    stake = carry_peek(carry_key, sn["min"] * scale(), sn["min"])
    stake = min(stake, max(sn["min"], int(cap / per_pt_margin * 100) / 100))
    return stake


def money_msg(stake, level, stop, margin, max_loss, cost, balance, in_use, extra=""):
    """What a new trade does to your balance, in plain words."""
    return ("£%.2f/pt at %s, safety stop %s\n"
            "Uses £%.2f of your balance as margin (held by IG, returned when the trade closes)\n"
            "Most you can lose: £%.2f (if the stop is hit)\n"
            "Cost: £%.2f spread%s\n"
            "Balance £%.2f, in use now £%.2f, free £%.2f"
            % (stake, level, stop, margin, max_loss, cost, (", " + extra) if extra else "", balance, in_use, balance - in_use))


def open_margin(ig):
    """Margin IG is holding on all open positions (5% of exposure: a cautious estimate)."""
    ps = ig.req("GET", "/positions", 2).get("positions", [])
    return sum(float(p["position"]["size"]) * float(p["position"]["level"]) * 0.05 for p in ps)


def room_for(ig, add):
    c = cfg()
    return open_margin(ig) + add <= bankroll() * c["MAX_MARGIN_PCT_TOTAL"] / 100


def open_risk():
    """£ lost if every open overnight/expiry/day trade hit its stop."""
    risk = sum(abs(float(x.get("level") or 0) - float(x.get("stopLevel") or x.get("level") or 0)) * float(x["size"])
               for x in load_state().get("open", []))
    try:
        with open(os.path.join(bot.HERE, "day_state.json")) as f:
            for m in json.load(f).get("markets", {}).values():
                if m.get("dealId") and not m.get("closed"):
                    risk += abs(float(m["entry"]) - float(m.get("stopLevel") or m["entry"])) * float(m["size"])
    except (OSError, ValueError, KeyError):
        pass
    return risk


def safety_block(new_risk):
    """Black-swan rules. Returns why a new trade must NOT be opened, or None if it's fine."""
    c, b = cfg(), bankroll()
    lost = profit_today()["day"]["gbp"]
    if lost <= -b * c["DAILY_LOSS_LIMIT_PCT"] / 100:
        return "daily loss limit: lost £%.2f today (limit %.0f%% of the pot) - no new trades until tomorrow" % (-lost, c["DAILY_LOSS_LIMIT_PCT"])
    r = open_risk()
    if r + new_risk > b * c["MAX_RISK_PCT_TOTAL"] / 100:
        return "risk cap: open trades could already lose £%.2f at their stops; this one adds £%.2f (cap %.0f%% of the pot = £%.2f)" % (
            r, new_risk, c["MAX_RISK_PCT_TOTAL"], b * c["MAX_RISK_PCT_TOTAL"] / 100)
    return None


def open_guarded(ig, side, stop_d, epic, stake, sn):
    """Open with an IG guaranteed stop if switched on (falls back to a normal stop if IG won't allow one here)."""
    if cfg()["GUARANTEED_STOPS"]:
        res = ig.open(Order(), side, stop_d=max(stop_d, sn.get("min_gstop", 0) * 1.05), epic=epic, stake=stake, guaranteed=True)
        if res.get("dealStatus") == "ACCEPTED":
            res["guaranteed"] = True
            return res
        print("    guaranteed stop not available here (%s) - using a normal stop" % res.get("reason", res))
    return ig.open(Order(), side, stop_d=stop_d, epic=epic, stake=stake)


def open_trade(ig, st, strategy, name, epic, side, stop_pct, dry):
    sn = snapshot(ig, epic)
    if sn["status"] != "TRADEABLE" or not sn["bid"] or not sn["offer"]:
        print("  %-13s not tradeable right now (%s)" % (name, sn["status"]))
        return
    mid = (sn["bid"] + sn["offer"]) / 2
    spread = sn["offer"] - sn["bid"]
    ckey = "main|" + name
    stake = size_for(sn, mid, ckey)
    if stake is None:
        print("  %-13s skipped: IG's smallest bet needs £%.0f margin, too much for a £%.0f bankroll" % (name, sn["min"] * mid * sn["margin"], bankroll()))
        return
    if not room_for(ig, stake * mid * 0.05):
        print("  %-13s skipped: would take total margin over %.0f%% of the bankroll" % (name, cfg()["MAX_MARGIN_PCT_TOTAL"]))
        return
    stop_d = max(round(mid * stop_pct / 100, 1), 1.0)
    if cfg()["GUARANTEED_STOPS"]:
        stop_d = max(stop_d, round(sn.get("min_gstop", 0) * 1.05, 1))
    why = safety_block(stake * stop_d)
    if why:
        print("  %-13s skipped: %s" % (name, why))
        return
    print("  %-13s %s £%.2f/pt at ~%.1f (margin ~£%.0f, exposure ~£%.0f), spread %.2f pts (%.1fbp), stop %.1f pts away (max loss ~£%.0f)"
          % (name, side, stake, mid, stake * mid * sn["margin"], stake * mid, spread, spread / mid * 1e4, stop_d, stake * stop_d))
    if dry:
        return
    res = open_guarded(ig, side, stop_d, epic, stake, sn)
    if res.get("dealStatus") != "ACCEPTED":
        print("    IG rejected it: %s" % res.get("reason", res))
        return
    carry_commit(ckey, sn["min"] * scale(), sn["min"], stake)
    st["open"].append({"strategy": strategy, "market": name, "epic": epic, "dealId": res["dealId"], "direction": side,
                       "size": stake, "level": res.get("level") or mid, "spread": spread, "stopLevel": res.get("stopLevel"),
                       "guaranteed": bool(res.get("guaranteed")),
                       "opened": dt.datetime.now(LDN).strftime("%Y-%m-%d %H:%M")})
    print("    done: deal %s at %s" % (res["dealId"], res.get("level")))
    label = {"overnight": "overnight basket", "expiry-friday": "expiry Friday"}.get(strategy, strategy)
    mg = stake * mid * sn["margin"]
    bot.notify("%s %s (%s)" % (side, name, label), money_msg(stake, res.get("level"), res.get("stopLevel"), mg, stake * stop_d,
                                                             spread * stake, bankroll(), open_margin(ig),
                                                             "no overnight funding" + (", GUARANTEED stop" if res.get("guaranteed") else "")),
               "arrow_up" if side == "BUY" else "arrow_down")


def close_trades(ig, st, strategy, dry, markets=None):
    mine = [x for x in st["open"] if x["strategy"] == strategy and (markets is None or x["market"] in markets)]
    if not mine:
        print("  nothing open for %s" % strategy)
        return
    live = {p["position"]["dealId"]: p for p in ig.req("GET", "/positions", 2).get("positions", [])}
    for x in mine:
        now = dt.datetime.now(LDN).strftime("%Y-%m-%d %H:%M")
        d = 1 if x["direction"] == "BUY" else -1
        if x["dealId"] not in live:
            lvl, how = x.get("stopLevel"), "gone: safety stop hit or closed on IG"
        elif dry:
            print("  would close %s %s" % (x["market"], x["direction"]))
            continue
        else:
            res = ig.close(x["dealId"], x["direction"], x["size"])
            if res.get("dealStatus") != "ACCEPTED":
                print("  %s: IG would not close it: %s" % (x["market"], res.get("reason", res)))
                continue
            lvl, how = res.get("level"), "planned exit"
        pts = (float(lvl) - x["level"]) * d if lvl else None
        gbp = pts * x["size"] if pts is not None else None
        bp = pts / x["level"] * 1e4 if pts is not None else None
        log([strategy, x["market"], x["direction"], x["size"], x["opened"], x["level"], round(x["spread"], 3),
             round(x["spread"] / x["level"] * 1e4, 2), now, lvl, None if pts is None else round(pts, 2),
             None if gbp is None else round(gbp, 2), None if bp is None else round(bp, 2), how])
        print("  closed %-13s %s: %s pts = %s (%s)" % (x["market"], x["direction"], "?" if pts is None else "%+.1f" % pts,
                                                     "?" if gbp is None else bot.money(gbp), how))
        bot.notify("CLOSED %s %s" % (x["market"], "?" if gbp is None else bot.money(gbp)),
                   "%s pts (%s, %s)\nMargin of £%.2f returned to your balance.\nResult after costs: %s (spread cost was £%.2f)\nBalance now £%.2f"
                   % ("?" if pts is None else "%+.1f" % pts, strategy, how, x["size"] * x["level"] * 0.05,
                      "?" if gbp is None else bot.money(gbp), x["spread"] * x["size"], bankroll() + (gbp or 0)),
                   "white_check_mark" if (gbp or 0) > 0 else "x")
        st["open"].remove(x)


# ---------------------------------------------------------------- the schedule

def third_friday(d):
    first = d.replace(day=1)
    return first + dt.timedelta(days=(4 - first.weekday()) % 7 + 14)


def expiry_on():
    """EXPIRY_FRIDAY=0 in settings.txt: no new expiry-Friday trades (closes still run). Off from 21 Dec (user)."""
    return bot.read_kv(bot.SETTINGS_FILE).get("EXPIRY_FRIDAY", "1").strip() != "0"


def jobs(now_utc):
    """Which jobs are due now. Generous windows, because GitHub's schedule can run late."""
    lt, ny = now_utc.astimezone(LDN), now_utc.astimezone(NY)
    out = []
    if lt.weekday() in (6, 0, 1, 2, 3) and lt.hour == 23:
        out.append(("overnight-open", lt.date()))
    if lt.weekday() < 5 and 14 <= lt.hour < 16:
        out.append(("overnight-close", lt.date()))
    if lt.date() == third_friday(lt.date()):
        if 8 <= lt.hour < 10 and expiry_on():
            out.append(("expiry-eu-open", lt.date()))
        if (lt.hour, lt.minute) >= (16, 15) and lt.hour < 18:
            out.append(("expiry-eu-close", lt.date()))
    if ny.date() == third_friday(ny.date()):
        if (ny.hour, ny.minute) >= (9, 30) and ny.hour < 11 and expiry_on():
            out.append(("expiry-us-open", ny.date()))
        if (ny.hour, ny.minute) >= (15, 40) and ny.hour < 18:
            out.append(("expiry-us-close", ny.date()))
    return out


def run(dry=False, now_utc=None, ig=None):
    if os.path.exists(bot.STOP_FILE):
        if ig is None:
            print("STOP.txt found - basket bot paused.")
        return
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    due = jobs(now_utc)
    st = load_state()
    if not due:
        if ig is None:
            print("UK time %s. Nothing due." % now_utc.astimezone(LDN).strftime("%a %d %b %H:%M"))
        return
    if all(st["done"].get("%s %s" % (day.isoformat(), job)) for job, day in due):
        if ig is None:
            print("UK time %s. Already done: %s" % (now_utc.astimezone(LDN).strftime("%a %d %b %H:%M"), ", ".join(j for j, _ in due)))
        return
    print("UK time %s. Due: %s" % (now_utc.astimezone(LDN).strftime("%a %d %b %H:%M"), ", ".join(j for j, _ in due)))
    c = cfg()
    if ig is None:
        ig = bot.IG(bot.load_login())
        info = ig.login()
        print("Connected to IG DEMO (%s)%s" % (info.get("currentAccountId"), " - DRY RUN, no orders" if dry else ""))
    print("Bankroll £%.2f -> bets %.2f x IG's minimum" % (bankroll(), scale()))
    for job, day in due:
        key = "%s %s" % (day.isoformat(), job)
        if job.endswith("-open") and paused():
            print("%s: PAUSED - bankroll below the safety level, no new trades" % job)
            continue
        if st["done"].get(key):
            print("%s: already done today" % job)
            continue
        print("\n%s:" % job)
        if job == "overnight-open":
            hd = st.setdefault("handled", {}).setdefault(key, [])
            mv = st.setdefault("moves", {}).setdefault(key, {})
            late = (now_utc.astimezone(LDN).hour, now_utc.astimezone(LDN).minute) >= GIVE_UP_AT
            waiting = []
            for name, guess, term in BASKET:
                if name in hd:
                    continue
                if sum(1 for x in st["open"] if x["strategy"] == "overnight") >= c["BASKET_MAX_TRADES"]:
                    hd.append(name)
                    continue
                epic = resolve(ig, st, name, guess, term)
                if not epic:
                    print("  %-13s not found on IG, skipped" % name)
                    hd.append(name)
                    continue
                if any(x["epic"] == epic and x["strategy"] == "overnight" for x in st["open"]):
                    print("  %-13s already holding one" % name)
                    hd.append(name)
                    continue
                if name not in mv:
                    mv[name] = move_24h(name)
                m24 = mv[name]
                if m24 is None:
                    print("  %-13s couldn't get the last 24 hours' prices - no trade" % name)
                    hd.append(name)
                    continue
                if m24 >= 0:
                    print("  %-13s up %.2f%% over 24 hours - no trade" % (name, m24))
                    hd.append(name)
                    continue
                if m24 <= -c["CRASH_SKIP_PCT"]:
                    print("  %-13s fell %.2f%% in 24 hours - a panic day, skipped for safety" % (name, m24))
                    hd.append(name)
                    continue
                sn = snapshot(ig, epic)
                if sn["status"] != "TRADEABLE" or not sn["bid"]:
                    if late:
                        print("  %-13s still not tradeable at %02d:%02d - no trade tonight" % ((name,) + GIVE_UP_AT))
                        hd.append(name)
                    else:
                        waiting.append("%s (not open yet)" % name)
                    continue
                mid = (sn["bid"] + sn["offer"]) / 2
                sp_bp = (sn["offer"] - sn["bid"]) / mid * 1e4
                cap = BASKET_COST_BP.get(name, 3) * SPREAD_SLACK
                if sp_bp > cap:
                    if late:
                        print("  %-13s spread still %.1fbp (limit %.1fbp) at %02d:%02d - no trade tonight" % ((name, sp_bp, cap) + GIVE_UP_AT))
                        hd.append(name)
                    else:
                        waiting.append("%s (spread %.1fbp, waiting for %.1fbp)" % (name, sp_bp, cap))
                    continue
                print("  %-13s down %.2f%% over 24 hours, spread %.1fbp (limit %.1fbp)" % (name, m24, sp_bp, cap))
                open_trade(ig, st, "overnight", name, epic, "BUY", c["FX_STOP_PCT"] if (epic.startswith("CS.D.") and "/" in name) else c["BASKET_STOP_PCT"], dry)
                hd.append(name)
            if waiting:
                print("  waiting: " + "; ".join(waiting))
                if not dry:
                    save_state(st)
                continue  # not done yet: try again in 20 seconds
        elif job == "overnight-close":
            close_trades(ig, st, "overnight", dry)
        elif job in ("expiry-eu-open", "expiry-us-open"):
            for name, guess, term in (EXPIRY_EU if job == "expiry-eu-open" else EXPIRY_US):
                epic = resolve(ig, st, name, guess, term)
                if epic:
                    open_trade(ig, st, "expiry-friday", name, epic, "SELL", c["EXPIRY_STOP_PCT"], dry)
        elif job in ("expiry-eu-close", "expiry-us-close"):
            close_trades(ig, st, "expiry-friday", dry, [n for n, _, _ in (EXPIRY_EU if job == "expiry-eu-close" else EXPIRY_US)] + (EXPIRY_EU_CLOSE_TOO if job == "expiry-eu-close" else []))
        if not dry:
            st["done"][key] = True
    if not dry:
        save_state(st)


def check():
    """Find every market on IG and show price, spread and minimum stake. Places no trades."""
    import day_bot
    ig = bot.IG(bot.load_login())
    print("Connected to IG DEMO (%s). Checking markets - no trades.\n" % ig.login().get("currentAccountId"))
    st = {"open": [], "done": {}, "epics": {}}
    print("  %-13s %-26s %-11s %12s %9s %8s %14s" % ("Market", "IG epic", "Status", "Price", "Spread", "Min £/pt", "Min position"))
    seen = set()
    for name, guess, term in BASKET + EXPIRY_EU + [(n, g, t) for n, g, t, _ in day_bot.MARKETS]:
        if name in seen:
            continue
        seen.add(name)
        try:
            epic = resolve(ig, st, name, guess, term)
            if not epic:
                print("  %-13s NOT FOUND on IG (search '%s')" % (name, term))
                continue
            sn = snapshot(ig, epic)
        except bot.IGError as e:
            print("  %-13s IG said: %s" % (name, str(e)[:120]))
            continue
        if sn["bid"] and sn["offer"]:
            mid = (sn["bid"] + sn["offer"]) / 2
            sp = sn["offer"] - sn["bid"]
            print("  %-13s %-26s %-11s %12.2f %5.2f=%4.1fbp %7.2f %13s" % (name, epic, sn["status"], mid, sp, sp / mid * 1e4, sn["min"], "£%.0f" % (sn["min"] * mid)))
        else:
            print("  %-13s %-26s %-11s (no price now)" % (name, epic, sn["status"]))


def scan(ig=None):
    """What every strategy would do right now. Places no trades."""
    import day_bot
    c = cfg()
    if ig is None:
        ig = bot.IG(bot.load_login())
        ig.login()
    print("SCAN - UK time %s (updates every 5 minutes while the watcher runs)\n" % dt.datetime.now(LDN).strftime("%a %d %b %H:%M:%S"))
    st = load_state()
    used = open_margin(ig)
    print("BANKROLL: £%.2f (started £%.0f, %d closed trades) -> bets are %.2f x IG's minimum%s"
          % (bankroll(), c["START_BANKROLL_GBP"], len(_profits()), scale(), "  ** PAUSED: below the safety level **" if paused() else ""))
    print("MONEY IN USE NOW: £%.2f held as margin on open trades (all bots), free £%.2f\n" % (used, bankroll() - used))
    print("OVERNIGHT BASKET (from 11pm UK buys the markets that are DOWN over the last 24 hours, once spreads are normal):")
    for name, guess, term in BASKET:
        epic = resolve(ig, st, name, guess, term)
        sn = snapshot(ig, epic)
        mid = (sn["bid"] + sn["offer"]) / 2 if sn["bid"] else None
        stake = size_for(sn, mid) if mid else None
        m24 = move_24h(name)
        verdict = "no price history" if m24 is None else "would BUY tonight" if m24 < 0 else "up - no trade"
        if stake is None and mid:
            verdict += " (but skipped: IG's minimum bet needs £%.0f margin - too big for the bankroll)" % (sn["min"] * mid * sn["margin"])
        sp_bp = (sn["offer"] - sn["bid"]) / mid * 1e4 if mid else 0
        cap = BASKET_COST_BP.get(name, 3) * SPREAD_SLACK
        print("  %-13s %+6.2f%% in 24h  %s%s  spread %.1fbp (needs <= %.1fbp at 11pm)" % (name, m24 or 0, verdict,
              "  [£%.2f/pt]" % stake if stake and "BUY" in verdict else "", sp_bp, cap))
    print("\nDAY STRATEGY (Crabel breakout, Europe, 8am-4pm UK):")
    try:
        day_bot.scan(ig)
    except bot.IGError as e:
        print("  (couldn't check: %s)" % ("IG's weekly price-data allowance is used up" if "allowance" in str(e) else str(e)[:100]))
    d = dt.date.today()
    tf = third_friday(d)
    if tf < d:
        nxt = d.replace(day=28) + dt.timedelta(days=7)
        tf = third_friday(nxt.replace(day=1))
    try:
        import scalp
        print("\n" + scalp.summary())
    except Exception as e:  # noqa: BLE001
        print("\n(scalp summary unavailable: %s)" % str(e)[:80])
    print("\nEXPIRY FRIDAY: next one is %s%s" % (tf.strftime("%a %d %b"), " (QUARTERLY - historically the strongest)" if tf.month in (3, 6, 9, 12) else ""))
    save_state(st)


def test_trade(name="Russell 2000", hold_s=60):
    """One tiny round trip on IG DEMO to prove orders work end to end. Not counted in the bankroll."""
    import time
    ig = bot.IG(bot.load_login())
    print("Connected to IG DEMO (%s). TEST TRADE on %s.\n" % (ig.login().get("currentAccountId"), name))
    st = load_state()
    g = next(x for x in BASKET if x[0] == name)
    epic = resolve(ig, st, *g)
    sn = snapshot(ig, epic)
    print("Price now: bid %s / offer %s (spread %.2f pts), status %s, IG minimum bet £%s/pt"
          % (sn["bid"], sn["offer"], sn["offer"] - sn["bid"], sn["status"], sn["min"]))
    if sn["status"] != "TRADEABLE":
        print("Market is not open for trading right now - try again during market hours.")
        return
    mid = (sn["bid"] + sn["offer"]) / 2
    stop_d = round(mid * 0.02, 1)
    res = ig.open(Order(), "BUY", stop_d=stop_d, epic=epic, stake=sn["min"])
    print("OPEN : %s  deal %s  level %s  stop %s  (reason: %s)" % (res.get("dealStatus"), res.get("dealId"), res.get("level"),
                                                                 res.get("stopLevel"), res.get("reason")))
    if res.get("dealStatus") != "ACCEPTED":
        return
    opened = dt.datetime.now(LDN).strftime("%Y-%m-%d %H:%M")
    print("Holding for %d seconds..." % hold_s)
    time.sleep(hold_s)
    cl = ig.close(res["dealId"], "BUY", sn["min"])
    print("CLOSE: %s  level %s  (reason: %s)" % (cl.get("dealStatus"), cl.get("level"), cl.get("reason")))
    if cl.get("dealStatus") == "ACCEPTED":
        pts = float(cl["level"]) - float(res["level"])
        print("\nResult: %+.2f pts x £%s/pt = %s. Real cost of the round trip (spread) was about £%.2f."
              % (pts, sn["min"], bot.money(pts * sn["min"]), (sn["offer"] - sn["bid"]) * sn["min"]))
        log(["test", name, "BUY", sn["min"], opened, res["level"], round(sn["offer"] - sn["bid"], 3),
             round((sn["offer"] - sn["bid"]) / mid * 1e4, 2), dt.datetime.now(LDN).strftime("%Y-%m-%d %H:%M"), cl["level"],
             round(pts, 2), round(pts * sn["min"], 2), round(pts / mid * 1e4, 2), "test trade"])
        print("Everything works: GitHub -> IG demo -> order -> close -> log.")
    save_state(st)


def git_save(msg, files=None):
    """Commit and push state, logs and the scan (only inside GitHub Actions)."""
    import subprocess
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    files = [f for f in (files or ("strategy_state.json", "strategy_trades.csv", "results/scan.txt", "results/tracker.txt", "scalp_state.json", "scalp_trades.csv",
                                     "pretend_state.json", "pretend_trades.csv", "compound_carry.json", "day_state.json", "tp_review.csv")) if os.path.exists(os.path.join(bot.HERE, f))]
    sh = lambda *a: subprocess.run(a, cwd=bot.HERE, capture_output=True, text=True)  # noqa: E731
    sh("git", "add", *files)
    if sh("git", "diff", "--cached", "--quiet").returncode == 0:
        return
    sh("git", "commit", "-q", "-m", msg + " [skip ci]")
    for _ in range(4):
        if sh("git", "pull", "--rebase", "--autostash", "-q").returncode == 0 and sh("git", "push", "-q").returncode == 0:
            return


class _Tee:
    """Copy everything the watcher prints into a short list for the live dashboard."""
    def __init__(self, out):
        self.out, self.buf, self.lines = out, "", []

    def write(self, s):
        self.out.write(s)
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.lines.append(dt.datetime.now(LDN).strftime("%H:%M:%S ") + line)
                del self.lines[:-80]
        return len(s)

    def flush(self):
        self.out.flush()


def _rows(path, n=40):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))[-n:]


_ig_acct = {}
_marks = {}  # dealId -> live profit/loss of open overnight/expiry trades (refreshed every 5 minutes)


def mark_open(ig):
    """Current price and profit/loss of each open overnight/expiry trade (1 request per market)."""
    _marks.clear()
    for x in load_state().get("open", []):
        try:
            sn = snapshot(ig, x["epic"])
        except bot.IGError:
            continue
        if not sn["bid"]:
            continue
        now_px = sn["bid"] if x["direction"] == "BUY" else sn["offer"]
        pts = (now_px - float(x["level"])) * (1 if x["direction"] == "BUY" else -1)
        _marks[x["dealId"]] = {"now": now_px, "pts": round(pts, 2), "gbp": round(pts * float(x["size"]), 2),
                               "t": dt.datetime.now(LDN).strftime("%H:%M")}


def ig_account(ig):
    """IG's real demo balance for the account the bots trade on (1 request; called every 5 minutes)."""
    cur = _ig_acct.get("id")
    for a in ig.req("GET", "/accounts", 1).get("accounts", []):
        if a.get("accountId") == cur:
            b = a.get("balance") or {}
            _ig_acct.update({"balance": b.get("balance"), "open_pl": b.get("profitLoss"),
                             "available": b.get("available"), "margin": b.get("deposit")})


def _scalp_counts(r):
    try:
        import scalp
        return scalp.counted(r)
    except Exception:  # noqa: BLE001
        return True


def profit_today():
    """Trades closed today (UK date) from the FULL logs, split into scalping and day trading. Matches IG's own totals."""
    day = dt.datetime.now(LDN).strftime("%Y-%m-%d")
    out = {"scalp": [0.0, 0], "day": [0.0, 0], "asia": [0.0, 0], "pretend": [0.0, 0]}
    for grp, path, dcol in (("day", LOG, "closed_uk"), ("scalp", os.path.join(bot.HERE, "scalp_trades.csv"), "date_uk"),
                            ("pretend", os.path.join(bot.HERE, "pretend_trades.csv"), "date_uk"),
                            ("day", os.path.join(bot.HERE, "day_trades.csv"), "date")):
        if os.path.exists(path):
            with open(path) as f:
                for r in csv.DictReader(f):
                    if str(r.get(dcol, "")).startswith(day) and r.get("profit_gbp", "") != "" and r.get("strategy") != "test" \
                            and (grp != "scalp" or _scalp_counts(r)) and not _wiped(path, r):
                        g = "asia" if grp == "scalp" and r.get("strategy", "").endswith("(Asia)") else grp
                        out[g][0] += float(r["profit_gbp"])
                        out[g][1] += 1
    return {k: {"gbp": round(v[0], 2), "n": v[1]} for k, v in out.items()}


def daily_totals():
    """Profit after costs per UK day, for each group, from the FULL logs (the running total for the calendar)."""
    out = {"scalp": {}, "day": {}, "asia": {}, "pretend": {}}
    for grp, path, dcol in (("day", LOG, "closed_uk"), ("scalp", os.path.join(bot.HERE, "scalp_trades.csv"), "date_uk"),
                            ("pretend", os.path.join(bot.HERE, "pretend_trades.csv"), "date_uk"),
                            ("day", os.path.join(bot.HERE, "day_trades.csv"), "date")):
        if os.path.exists(path):
            with open(path) as f:
                for r in csv.DictReader(f):
                    if r.get("profit_gbp", "") == "" or r.get("strategy") == "test" or (grp == "scalp" and not _scalp_counts(r)) or _wiped(path, r):
                        continue
                    d = str(r.get(dcol, ""))[:10]
                    g = "asia" if grp == "scalp" and r.get("strategy", "").endswith("(Asia)") else grp
                    x = out[g].setdefault(d, [0.0, 0, 0])
                    x[0] += float(r["profit_gbp"])
                    x[1] += 1
                    x[2] += float(r["profit_gbp"]) > 0
    return {g: {d: [round(v[0], 2), v[1], v[2]] for d, v in days.items()} for g, days in out.items()}


def _pretend(n):
    try:
        import pretend
        d = {"pot": round(pretend.pot(), 2), "open": list(pretend.load()["open"].values()), "feed": pretend.FEED[-n:],
             "trades": _rows(pretend.LOG, 40)}
        if n > 10:
            d["promotion"] = pretend.promotion()
        return d
    except Exception:  # noqa: BLE001
        return {}


def _sc_start():
    try:
        import scalp
        return round(scalp.start_pot(), 2)
    except Exception:  # noqa: BLE001
        return None


def _fast_pot():
    try:
        import scalp
        return round(scalp.fast_pot(), 2)
    except Exception:  # noqa: BLE001
        return None


def publish_live(tee, end, ig=None):
    """Write results/live.json and force-push it alone to the 'live' branch (no history, no clutter on main)."""
    import subprocess
    try:
        import scalp
        sc_open, sc_live, sc_pot = scalp.load().get("open", {}), scalp.LIVE, scalp.pot()
        sc_shadow = scalp.load().get("shadow", {})
    except Exception:  # noqa: BLE001
        sc_open, sc_live, sc_pot, sc_shadow = {}, {}, None, {}
    day = {}
    try:
        with open(os.path.join(bot.HERE, "day_state.json")) as f:
            day = json.load(f)
    except (OSError, ValueError):
        pass
    now = dt.datetime.now(dt.timezone.utc)
    scan_txt = ""
    try:
        with open(os.path.join(bot.HERE, "results", "scan.txt")) as f:
            scan_txt = f.read()
    except OSError:
        pass
    data = {
        "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "updated_uk": now.astimezone(LDN).strftime("%a %d %b %H:%M:%S"),
        "watcher_until_uk": end.astimezone(LDN).strftime("%H:%M"),
        "today": profit_today(), "daily": daily_totals(), "marks": _marks,
        "safety": {"open_risk": round(open_risk(), 2), "risk_cap": round(bankroll() * cfg()["MAX_RISK_PCT_TOTAL"] / 100, 2),
                   "loss_limit": round(bankroll() * cfg()["DAILY_LOSS_LIMIT_PCT"] / 100, 2), "guaranteed": bool(cfg()["GUARANTEED_STOPS"])},
        "bankroll": round(bankroll(), 2), "start_bankroll": cfg()["START_BANKROLL_GBP"], "scale": round(scale(), 2), "paused": paused(),
        "scalp_pot": None if sc_pot is None else round(sc_pot, 2), "scalp_start": _sc_start(),
        "open_main": load_state().get("open", []), "open_scalp": [dict(v, market=k.split("|")[0]) for k, v in sc_open.items()],
        "due_now": [j[0] for j in jobs(now)],
        "scalp_live": sc_live, "day": day,
        "trades_main": [r for r in _rows(LOG, 200) if not _wiped(LOG, r)][-40:], "trades_scalp": [r for r in _rows(os.path.join(bot.HERE, "scalp_trades.csv"), 400) if r.get("market") != "Gold"
                                          and not r.get("strategy", "").startswith("Fast:")][-40:],
        "trades_fast": [r for r in _rows(os.path.join(bot.HERE, "scalp_trades.csv"), 400) if r.get("strategy", "").startswith("Fast:")][-100:],
        "fast_pot": _fast_pot(),
        "tp_review": _rows(os.path.join(bot.HERE, "results", "tp_review_past.csv"), 100) + _rows(os.path.join(bot.HERE, "tp_review.csv"), 200),
        "tp_watch": list(sc_shadow.values()),
        "tp_replay": _rows(os.path.join(bot.HERE, "results", "tp_replay.csv"), 300),
        "trades_day": [],  # day breakout wiped 21 Dec
        "pretend": _pretend(60),
        "log": tee.lines[-60:], "scan": scan_txt,
    }
    path = os.path.join(bot.HERE, "results", "live.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, default=str)
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    sh = lambda *a, **k: subprocess.run(a, cwd=bot.HERE, capture_output=True, text=True, **k)  # noqa: E731
    blob = sh("git", "hash-object", "-w", path).stdout.strip()
    tree = sh("git", "mktree", input="100644 blob %s\tlive.json\n" % blob).stdout.strip()
    commit = sh("git", "commit-tree", tree, "-m", "live " + data["updated_uk"]).stdout.strip()
    if commit:
        sh("git", "push", "-f", "-q", "origin", commit + ":refs/heads/live")


LIVE_TOPIC = "tradebot-live-bcb4eb2e2880"  # public ntfy topic for instant dashboard updates on trades (no trading secrets in it)


def _squeeze(v, n):
    """Price chart packed small for ntfy: first price + whole-number steps of 0.1 from it (the page unpacks it)."""
    m = v.get("mins", [])[-n:]
    out = {k: x for k, x in v.items() if k != "mins"}
    if m:
        out["mz"] = [round(m[0], 1)] + [round((x - m[0]) * 10) for x in m[1:]]
    return out


def publish_quick(tee, end):
    """When a trade opens or closes: a small status message the dashboard receives instantly through ntfy."""
    import urllib.request
    try:
        import scalp
        sc_open, sc_live, sc_pot = scalp.load().get("open", {}), scalp.LIVE, scalp.pot()
    except Exception:  # noqa: BLE001
        sc_open, sc_live, sc_pot = {}, {}, None
    now = dt.datetime.now(dt.timezone.utc)
    d = {"quick": 1, "updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "updated_uk": now.astimezone(LDN).strftime("%a %d %b %H:%M:%S"),
         "watcher_until_uk": end.astimezone(LDN).strftime("%H:%M"), "bankroll": round(bankroll(), 2), "scale": round(scale(), 2),
         "paused": paused(), "today": profit_today(),
         "scalp_pot": None if sc_pot is None else round(sc_pot, 2), "scalp_start": _sc_start(), "open_main": load_state().get("open", []),
         "open_scalp": [dict(v, market=k.split("|")[0]) for k, v in sc_open.items()],
         "scalp_live": {k: _squeeze(v, 30) for k, v in sc_live.items()}, "log": tee.lines[-12:], "fast_pot": _fast_pot()}
    pr = _pretend(8)
    d["pretend_q"] = {"pot": pr.get("pot"), "n_open": len(pr.get("open", [])), "feed": pr.get("feed", [])}
    body = json.dumps(d, default=str, separators=(",", ":"))
    keep = 30
    while len(body.encode()) > 3900 and (d["log"] or keep > 5):
        if d["log"]:
            d["log"] = d["log"][1:]
        else:  # still too big (many markets): shorter price charts
            keep -= 5
            d["scalp_live"] = {k: _squeeze(v, keep) for k, v in sc_live.items()}
        body = json.dumps(d, default=str, separators=(",", ":"))
    req = urllib.request.Request("https://ntfy.sh/" + LIVE_TOPIC, data=body.encode(), method="POST")
    urllib.request.urlopen(req, timeout=5).read()


_START_HEAD = None


def new_code():
    """True if GitHub has newer .py or settings files than the ones this watcher is running."""
    import subprocess
    sh = lambda *a: subprocess.run(a, cwd=bot.HERE, capture_output=True, text=True)  # noqa: E731
    global _START_HEAD
    if _START_HEAD is None:  # the commit this watcher started on (its own saves pull new code in without loading it)
        _START_HEAD = sh("git", "rev-parse", "HEAD").stdout.strip()
    if sh("git", "fetch", "-q", "origin", "main").returncode != 0:
        return False
    diff = sh("git", "diff", "--name-only", _START_HEAD, "origin/main").stdout.split()
    return any(f.endswith(".py") or f == "settings.txt" for f in diff)


BUSY_UK = [(dt.time(7, 55), dt.time(8, 40)), (dt.time(13, 55), dt.time(15, 35)), (dt.time(22, 50), dt.time(23, 15)),
           (dt.time(0, 45), dt.time(1, 20))]  # opens, basket, gotobi: a shift change here misses trades (21 Dec)


def quiet_end(end):
    """Move the end of this shift to before a busy window, so the hand-over to the next shift never lands in one."""
    loc = end.astimezone(LDN)
    for a, b in BUSY_UK:
        if a <= loc.time() < b:
            early = loc.replace(hour=a.hour, minute=a.minute, second=0) - dt.timedelta(minutes=5)
            if early - dt.datetime.now(LDN) > dt.timedelta(minutes=30):
                return early.astimezone(dt.timezone.utc)
    return end


def watch(until_utc):
    """Check every 20 seconds until until_utc (HH:MM, UTC): act the moment a job is due; refresh the scan."""
    import contextlib
    import io
    import time
    end = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=48)  # a GitHub job can run 6 hours
    if os.environ.get("WATCH_END"):  # set by the workflow: when this GitHub job must finish
        end = min(end, dt.datetime.fromtimestamp(int(os.environ["WATCH_END"]), dt.timezone.utc))
    if until_utc != "auto":
        hh, mm = (int(x) for x in until_utc.split(":"))
        u = dt.datetime.now(dt.timezone.utc).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if u <= dt.datetime.now(dt.timezone.utc):
            u += dt.timedelta(days=1)
        end = min(end, u)
    end = quiet_end(end)
    import sys
    tee = sys.stdout = _Tee(sys.stdout)
    last_live = 0.0
    ig = bot.IG(bot.load_login())
    for attempt in range(10):  # IG sometimes refuses a login (e.g. after several restarts): wait and try again
        try:
            _ig_acct["id"] = ig.login().get("currentAccountId")
            break
        except (bot.IGError, OSError) as e:
            print("  IG login refused (%s) - trying again in %d s" % (str(e)[:120], 30 * (attempt + 1)))
            time.sleep(30 * (attempt + 1))
    else:
        raise bot.IGError("IG would not log in after 10 tries")
    print("Connected to IG DEMO (%s). Watching every 20 seconds until %s UK." % (_ig_acct["id"], end.astimezone(LDN).strftime("%H:%M")))
    flag = "/tmp/tradebot_started_note"
    if os.environ.get("GITHUB_EVENT_NAME") == "push" and not os.path.exists(flag):  # restarted by hand: say hello
        open(flag, "w").close()
        bot.notify("TradeBot is connected", "Test alert: notifications work.\nScanning IG demo every 20 seconds until %s UK.\n"
                   "Main balance £%.2f. You'll get an alert each time a trade opens or closes." % (end.astimezone(LDN).strftime("%H:%M"), bankroll()), "bell")
    last_scan = last_save = last_login = 0.0
    last_code = time.time()
    new_code()  # note the starting commit now, before any save pulls in newer code
    while dt.datetime.now(dt.timezone.utc) < end:
        if os.environ.get("GITHUB_ACTIONS") and time.time() - last_code > 120 and new_code():
            git_save("Watcher reload %s" % dt.datetime.now(LDN).strftime("%H:%M"))
            print("New code on GitHub - reloading the watcher.")
            return "reload"
        if time.time() - last_code > 120:
            last_code = time.time()
        t = time.time()
        try:
            if t - last_login > 3 * 3600:
                ig.login()
                last_login = t
            mt = lambda p: os.path.getmtime(p) if os.path.exists(p) else 0  # noqa: E731
            before = (mt(LOG), mt(STATE))
            run(ig=ig)
            try:
                import scalp
                before = before + (mt(scalp.LOG),)
                scalp.tick(ig)
            except (bot.IGError, OSError, KeyError, ValueError) as e:
                print("  (scalp hiccup: %s)" % str(e)[:120])
            try:
                import day_bot
                before = before + (mt(day_bot.LOG),)
                day_bot.tick(ig)
            except (bot.IGError, OSError, KeyError, ValueError) as e:
                print("  (day bot hiccup: %s)" % str(e)[:120])
            traded = (mt(LOG), mt(STATE), mt(os.path.join(bot.HERE, "scalp_trades.csv")),
                      mt(os.path.join(bot.HERE, "day_trades.csv"))) != before
            if t - last_scan > 300:  # every 5 minutes (IG limits requests per minute)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    scan(ig)
                os.makedirs(os.path.join(bot.HERE, "results"), exist_ok=True)
                with open(os.path.join(bot.HERE, "results", "scan.txt"), "w") as f:
                    f.write(buf.getvalue())
                import tracker
                tracker.write()
                try:
                    mark_open(ig)
                except Exception:  # noqa: BLE001
                    pass
                last_scan = t
            if traded or t - last_save > 600:
                git_save("Watcher %s" % dt.datetime.now(LDN).strftime("%H:%M"))
                last_save = t
            if traded or t - last_live > 55:  # dashboard: instantly on a trade, otherwise once a minute (ntfy: no GitHub limits)
                try:
                    publish_quick(tee, end)
                except Exception:  # noqa: BLE001 - never let the dashboard stop trading
                    pass
            if traded or t - last_live > 55:  # live dashboard: about once a minute
                try:
                    publish_live(tee, end)
                except Exception as e:  # noqa: BLE001 - the dashboard must never stop trading
                    print("  (dashboard hiccup: %s)" % str(e)[:100])
                last_live = t
        except (bot.IGError, OSError) as e:
            print("  (hiccup: %s - carrying on)" % str(e)[:150])
        nap = max(1, 20 - (time.time() - t))
        try:
            import scalp
            w = scalp.gotobi_wait()  # wake exactly at the 9:55 Tokyo fix on gotobi days
            if w is not None and w < nap:
                nap = w + 0.5
        except Exception:  # noqa: BLE001
            pass
        time.sleep(nap)
    git_save("Watcher end %s" % dt.datetime.now(LDN).strftime("%H:%M"))
    print("Watcher part finished.")


def status():
    st = load_state()
    print("Open basket-bot trades: %d" % len(st["open"]))
    for x in st["open"]:
        print("  %-14s %-13s %s £%s/pt at %s (opened %s)" % (x["strategy"], x["market"], x["direction"], x["size"], x["level"], x["opened"]))
    if os.path.exists(LOG):
        with open(LOG) as f:
            rows = list(csv.DictReader(f))
        by = {}
        for r in rows:
            if r["profit_gbp"]:
                by.setdefault(r["strategy"], []).append((float(r["profit_gbp"]), float(r["spread_bp"])))
        for k, v in by.items():
            print("%s: %d closed trades, total %s, average spread %.1fbp" % (k, len(v), bot.money(sum(x for x, _ in v)), sum(y for _, y in v) / len(v)))


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if a[:1] == ["auto"]:
            run(dry="--dry" in a)
        elif a[:1] == ["status"]:
            status()
        elif a[:1] == ["check"]:
            check()
        elif a[:1] == ["scan"]:
            scan()
        elif a[:1] == ["watch"]:
            if watch(a[1] if len(a) > 1 else "auto") == "reload":
                sys.exit(3)
        elif a[:1] == ["testtrade"]:
            test_trade()
        else:
            print(__doc__)
    except bot.IGError as e:
        print("\nIG problem:", e)
        sys.exit(1)
