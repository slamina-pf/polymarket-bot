"""
Entry point.
Starts:
  1. BotManager (background thread)
  2. Flask dashboard (main thread)
"""

import logging
import sys
import os
import atexit

# --- Logging setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("bot.log", encoding="utf-8"),
    ],
)

import config
import database as db
from bot import BotManager
import web.app as web_app

LOCK_FILE = os.path.join(os.path.dirname(__file__), "bot.pid")


def acquire_lock():
    """Prevent multiple instances. Writes current PID to bot.pid."""
    if os.path.exists(LOCK_FILE):
        with open(LOCK_FILE) as f:
            old_pid = f.read().strip()
        # Check if that process is actually still running
        try:
            os.kill(int(old_pid), 0)
            print(f"ERROR: Bot already running (PID {old_pid}). Delete bot.pid to force restart.")
            sys.exit(1)
        except (OSError, ValueError):
            # Process is dead — stale lock, overwrite it
            pass
    with open(LOCK_FILE, "w") as f:
        f.write(str(os.getpid()))
    atexit.register(lambda: os.remove(LOCK_FILE) if os.path.exists(LOCK_FILE) else None)


def main():
    acquire_lock()

    print("=" * 60)
    print("  Polymarket Copy Bot")
    print(f"  PID      : {os.getpid()}")
    print(f"  Wallet   : {config.MY_WALLET_ADDRESS}")
    print(f"  Mode     : {'SIMULATION' if config.SIMULATION_MODE else 'LIVE'}")
    print(f"  Balance  : ${config.INITIAL_WALLET_BALANCE:.2f} USDC")
    print(f"  Interval : every {config.CHECK_INTERVAL_MINUTES} min")
    print(f"  Max trade window: {config.MAX_TRADE_END_DAYS} day(s)")
    print(f"  Max trades: {config.MAX_ACTIVE_TRADES}")
    print(f"  Dashboard: http://127.0.0.1:{config.DASHBOARD_PORT}")
    print("=" * 60)

    # Initialize DB
    db.init_db()

    # Start bot
    manager = BotManager()
    manager.start()

    # Inject bot_manager into web app so /api/bot_status can read it
    web_app.bot_manager = manager

    # Start Flask (blocking)
    web_app.app.run(
        host=config.DASHBOARD_HOST,
        port=config.DASHBOARD_PORT,
        debug=False,
        use_reloader=False,
    )


if __name__ == "__main__":
    main()
