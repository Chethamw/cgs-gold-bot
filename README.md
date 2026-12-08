# CGS Gold Bot (free Telegram signals)

This bot checks gold every 15 minutes and sends you a Telegram message when the
**Claude Gold Sniper** rules give a **BUY** or **SELL** signal, and again when the trade ends
(target hit, stop hit, or "exit early").

It runs for free on GitHub, even when your computer is off.

## One-time setup (about 10 minutes)

### 1. Make your Telegram bot
1. Open Telegram and search for **@BotFather** (blue tick).
2. Send `/newbot`. Give it a name (for example *My Gold Bot*) and a username ending in `bot`.
3. BotFather sends you a **token** (looks like `123456789:ABCdef...`). Keep it secret. Never share it.
4. Open your new bot (BotFather gives you a link) and press **START**, or send it `hi`.

### 2. Give the token to GitHub (secret)
1. In this repository, click **Settings** → **Secrets and variables** → **Actions**.
2. Click **New repository secret**.
3. Name: `TELEGRAM_BOT_TOKEN` · Secret: paste your token · **Add secret**.

### 3. Turn it on
1. Click the **Actions** tab. If asked, click **I understand my workflows, go ahead and enable them**.
2. Click **CGS gold bot** → **Run workflow** → mode **test** → **Run workflow**.
3. In a minute you get a test message in Telegram. Done!

After that it runs by itself, Monday to Friday (India/Sri Lanka time):

| Signals | When | Checked every |
| --- | --- | --- |
| **1h** (best tested) | any time | 5 minutes |
| 15m | 12:30–23:15 IST (London / New York open) | 5 minutes |
| 5m quick | starts **OFF** — tap **5m ON** to start | 5 minutes |

Why: on 2.4 years of gold data the 1h signal at any time was the only one that stayed
positive in every test (82 trades, about 1 in 3 wins, +28R). 5m signals were not reliable.
Past results are no promise. Practise on a demo account first.

The first normal run sends "CGS gold bot is ON". The repository is **public**, so GitHub
Actions minutes are free and unlimited. Your bot token stays hidden in GitHub Secrets, and
your chat id is stored scrambled (only your token can read it).

## ON/OFF buttons in Telegram
Under the chat you get three buttons (or type them, or pick them from the / menu):

| Button | What it does |
| --- | --- |
| **5m OFF** | Stop 5m quick signals. 1h and 15m signals keep coming. |
| **5m ON** | Start 5m quick signals again (from now, no old ones). |
| **Status** | Shows what is ON. |

The bot reads your button at its next check, so the answer comes in about 5 minutes
(Monday to Friday only). Only your own chat can switch it.

## Your settings
Open `.github/workflows/cgs-bot.yml`, click the pencil, and change:

| Setting | Default | Meaning |
| --- | --- | --- |
| `MONEY` | 20 | Dollars in your account |
| `ACCOUNT` | Cent | `Cent` or `Standard` (Exness account type) |
| `RISK_PCT` | 1 | % you are OK to lose on one trade |
| `SK_NEED` | 3 | SK zones needed (1, 2 or 3). 3 tested best: 1h 26 trades, 50% wins, +25R vs 82 trades, 35%, +28R with 2 — same profit, far smaller losing streaks |
| `TIMEFRAMES` | 1h,15m,5m | Remove one to stop it, e.g. `1h` alone = only 1h signals |
| `SESSION_1H` | any | `any` = any time (tested best), `ok` = London/New York open |
| `SESSION_5M` | any | `any` = any time, `ok` = London/New York open, `best` = 18:30–22:30 IST only |

Do not make the repository private again without cutting the schedule: a private repository
gets only 2,000 free minutes a month and GitHub would pause the bot.

## Read this
- Prices come from **gold futures (GC=F)**, free from Yahoo Finance. They are a few dollars
  different from Exness. Use the **$ distances** in the message from your Exness price.
- GitHub sometimes runs late (5–20 minutes). Old signals are marked **LATE**.
- This is a learning tool, not financial advice. It also loses trades. Always use the Stop.
  Practise on a demo account first.
