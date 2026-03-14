# Polymarket Copy Bot

A simulation bot that copies trades from top Polymarket traders. Tracks performance in a local SQLite database and exposes a real-time dashboard. Designed to run in simulation mode for at least one week before switching to live execution.

---

## Features

- Copies open positions from the top N leaderboard traders
- Filters by entry price range, market end date, and minimum position size
- Auto-blacklists traders with a loss rate >= 60% over their last 5+ resolved trades (blocked for 7 days)
- Tracks realized and unrealized PnL per trade
- Closes positions automatically when the source trader exits or the market resolves
- Web dashboard with trade history, wallet balance chart, and bot status
- Single lock file (`bot.pid`) prevents duplicate instances

---

## Project Structure

```
polymarket-bot/
├── main.py              # Entry point — starts bot + Flask dashboard
├── config.py            # All settings (wallet, intervals, filters, blacklist)
├── bot.py               # BotManager — main loop and cycle logic
├── polymarket_api.py    # API wrapper (data-api, gamma-api, clob)
├── database.py          # SQLite layer (all DB operations)
├── requirements.txt     # Python dependencies
├── bot.log              # Full log file (auto-created on first run)
├── bot.pid              # Lock file (auto-created, prevents duplicate runs)
├── polymarket_bot.db    # SQLite database (auto-created on first run)
└── web/
    ├── app.py           # Flask routes and API endpoints
    └── templates/
        └── dashboard.html
```

---

## Requirements

- Python 3.9+
- pip packages: `flask`, `requests`

---

## Installation

```bash
git clone <repo-url>
cd polymarket-bot
pip install -r requirements.txt
```

---

## Configuration

All settings are in `config.py`. The most important ones:

```python
# Your wallet (used to avoid copying your own trades)
MY_WALLET_ADDRESS = "0x..."          # or set env var MY_WALLET_ADDRESS

# Mode — keep True until you have validated at least 1 week of simulation
SIMULATION_MODE = True

# Starting balance for simulation tracking
INITIAL_WALLET_BALANCE = 1000.0      # USDC

# Trade sizing
TRADE_PERCENTAGE = 0.05              # 5% of wallet per trade
MAX_ACTIVE_TRADES = 20

# Market filters
MAX_TRADE_END_DAYS = 1               # Only markets ending within 1 day
MIN_ENTRY_PRICE = 0.10               # Skip if probability < 10%
MAX_ENTRY_PRICE = 0.50               # Skip if probability > 50%
MIN_POSITION_VALUE = 10.0            # Ignore tiny source positions (USDC)

# How many top traders to follow
TOP_USERS_COUNT = 100

# Check interval
CHECK_INTERVAL_MINUTES = 5

# Auto-blacklist
BLACKLIST_MIN_TRADES = 5             # Min resolved trades before evaluating
BLACKLIST_LOSS_THRESHOLD = 0.60      # Blacklist if loss rate >= 60%
BLACKLIST_DURATION_DAYS = 7          # How long a trader stays blocked
```

You can also pass `MY_WALLET_ADDRESS` and `INITIAL_WALLET_BALANCE` as environment variables instead of editing the file.

---

## Running

```bash
python main.py
```

The dashboard will be available at `http://127.0.0.1:5000` (also on your local network at the IP shown in startup output).

Logs are written to both stdout and `bot.log`.

---

## Running on a VPS (recommended for 1-week validation)

### 1. Transfer files

```bash
scp -r ./polymarket-bot user@your-vps-ip:~/polymarket-bot
```

### 2. Install dependencies

```bash
ssh user@your-vps-ip
cd ~/polymarket-bot
pip install -r requirements.txt
```

### 3. Run with `screen` (persists after SSH disconnect)

```bash
screen -S polybot
python main.py
# Detach: Ctrl+A then D
# Reattach later: screen -r polybot
```

Or with `nohup`:

```bash
nohup python main.py > bot.log 2>&1 &
echo $! > bot.pid
```

### 4. Access the dashboard remotely

Forward port 5000 over SSH:

```bash
ssh -L 5000:127.0.0.1:5000 user@your-vps-ip
```

Then open `http://127.0.0.1:5000` in your local browser.

### 5. Stop the bot

```bash
kill $(cat bot.pid)
```

---

## Bot Cycle (every 5 minutes)

1. Fetch top N leaderboard traders
2. Evaluate each trader — auto-blacklist anyone with >= 60% loss rate over 5+ trades
3. Copy new open positions from non-blacklisted traders (respects all filters)
4. Detect when source traders close their positions → close ours
5. Refresh live prices and unrealized PnL for all active trades
6. Check market resolutions (won/lost) → update wallet balance

---

## Database Tables

| Table | Description |
|---|---|
| `wallet` | Balance history (one row per update) |
| `copied_trades` | Every trade copied, with status and PnL |
| `leaderboard_cache` | Last known snapshot of top traders |
| `trader_blacklist` | Auto-blocked traders with expiry timestamps |

---

## APIs Used

| API | Purpose |
|---|---|
| `data-api.polymarket.com/leaderboard` | Top traders by all-time PnL |
| `data-api.polymarket.com/positions` | Open positions per wallet |
| `gamma-api.polymarket.com/markets` | Market details and resolution status |
| `clob.polymarket.com/midpoint` | Live token prices |

All requests are read-only. No authentication required.

---

## Pre-deployment Checklist (after 1-week simulation)

- [ ] Review overall win rate and PnL in the dashboard
- [ ] Check `trader_blacklist` table — confirm bad traders are being caught
- [ ] Tune `MIN_ENTRY_PRICE` / `MAX_ENTRY_PRICE` based on which price buckets are profitable
- [ ] Verify wallet balance trajectory is positive over the week
- [ ] Set `SIMULATION_MODE = False` in `config.py`
- [ ] Fund the wallet address in `MY_WALLET_ADDRESS` with USDC on Polygon
- [ ] Implement on-chain execution in `bot.py` where `>> SIMULATION` log lines appear (`_copy_new_positions`, line ~193)
