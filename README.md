# TradeBot: IG demo scalping bot

A rules-based scalping bot for the FTSE 100 on an **IG demo account**. It only knows IG's demo address, so it cannot trade real money.

GitHub runs it for you: it starts itself on weekdays before each trading session (08:15–11:30 and 14:30–16:00 UK time) and stops after. Your computer can stay off.

## The strategy

- Trades **with the bigger trend** (average of the last 100 five-minute bars).
- Enters when price dips through the fast average and closes back across it.
- Skips quiet periods where IG's spread would eat the profit, and trades only in the busiest hours.
- Exits at the stop, the target, or after 5 minutes.
- Stops for the day after 8 trades, 40 points lost, or 3 losses in a row.

Every setting is in [`settings.txt`](settings.txt), with a note on each.

## Set up

1. **Add your IG demo login as secrets.** In this repo, go to **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `IG_API_KEY`, your demo API key
   - `IG_USERNAME`, your demo username
   - `IG_PASSWORD`, your demo password
   - `IG_ACCOUNT_ID` (optional), only if you have several demo accounts

   Secrets stay hidden, even in a public repo. Never put your login in a file here.
2. **Test the strategy first.** Go to **Actions → Old - test 5-minute scalp → Run workflow**. When it finishes, open the run and read the **VERDICT** at the bottom of the summary. It replays recent FTSE prices, including IG's spread.
3. **Only if the verdict is good, switch the bot on.** Go to **Settings → Secrets and variables → Actions → Variables → New repository variable**: name `BOT_ENABLED`, value `yes`.

## Swing strategies (test only)

`swing.py` tests three research-backed, high-win-rate swing strategies on about 6 years of daily FTSE prices, including spread, slippage and IG's overnight funding:

- **RSI(2) dip-buy:** in an uptrend, buy after a sharp short drop and sell on the first bounce.
- **IBS close-near-low:** buy when the index closes in the bottom 20% of its daily range; sell when it closes near the top.
- **Turn of the month:** hold from 2 days before month end to the 3rd trading day of the new month.

Run it from **Actions → Test FTSE swing strategies → Run workflow**. It only tests and never trades.

## Currencies, gold and US 500 (test only)

`markets.py` downloads 15+ years of free daily prices (Yahoo Finance, Stooq as backup) and tests:

- **Trend following** (breakout) on EUR/USD, GBP/USD, USD/JPY and gold, in R (1R = amount risked).
- The three dip strategies on the **US 500**.

It needs no IG login. Run it from **Actions → Test currencies, gold and US 500 → Run workflow (RSI(2) on 10 currency pairs and gold: "NEW - Test RSI(2) on currencies")**.

## Day to day

- **See what it did:** the **Actions** tab shows each session's run and its messages. Closed trades are saved to `bot_trades.csv`.
- **Switch it off:** change `BOT_ENABLED` to `no`. Any open trade keeps its stop and target at IG.
- **Change a setting:** edit `settings.txt` on GitHub (pencil icon), commit, then run the test again. Change one thing at a time.

## Run it on a Windows PC instead (optional)

Install Python from python.org (tick "Add python.exe to PATH"), download this repo as a ZIP, then double-click `1 - Install (run once)`, `2 - Test the strategy` and `3 - Run the demo bot`. The first run asks for your login in `my_login.txt`, which stays on your PC.

A good test result is not a promise. Run on demo for at least 4 weeks before even thinking about real money.
