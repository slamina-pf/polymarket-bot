import os

# --- Your Wallet ---
MY_WALLET_ADDRESS = os.getenv("MY_WALLET_ADDRESS", "add your key from polymarket")

# --- Simulation Settings ---
SIMULATION_MODE = True  # Set to False when ready to execute real trades
INITIAL_WALLET_BALANCE = float(os.getenv("INITIAL_WALLET_BALANCE", "1000.0"))  # USDC

# --- Bot Settings ---
TRADE_PERCENTAGE = 0.05        # 5% of wallet per trade
MAX_ACTIVE_TRADES = 20         # Max simultaneous copied trades
CHECK_INTERVAL_MINUTES = 5     # How often to check for changes
TOP_USERS_COUNT = 100           # How many leaderboard users to follow
MIN_POSITION_VALUE = 10.0      # Ignore positions smaller than this (USDC)
MAX_TRADE_END_DAYS = 1         # Only bet on markets ending within 1 day
MIN_ENTRY_PRICE = 0.50         # Skip if odds are below 50% (too unlikely)
MAX_ENTRY_PRICE = 0.70         # Skip if odds are above 70% (no upside left)

# --- Auto Blacklist ---
BLACKLIST_MIN_TRADES = 5       # Minimum resolved trades before evaluating a trader
BLACKLIST_LOSS_THRESHOLD = 0.60  # Blacklist if loss rate >= 60%
BLACKLIST_DURATION_DAYS = 7    # How long a trader stays blacklisted

# --- Database ---
DB_PATH = os.path.join(os.path.dirname(__file__), "polymarket_bot.db")

# --- Web Dashboard ---
DASHBOARD_HOST = "0.0.0.0"
DASHBOARD_PORT = 5000
