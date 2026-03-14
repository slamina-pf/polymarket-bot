"""
Flask web dashboard for the Polymarket copy bot.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from flask import Flask, jsonify, render_template, request
import database as db
import config

app = Flask(__name__)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.route("/")
def dashboard():
    return render_template("dashboard.html")


# ---------------------------------------------------------------------------
# API endpoints consumed by the dashboard JS
# ---------------------------------------------------------------------------

@app.route("/api/stats")
def api_stats():
    stats = db.get_stats()
    wallet = db.get_wallet_balance()
    initial = config.INITIAL_WALLET_BALANCE
    stats["wallet_balance"]    = round(wallet, 4)
    stats["initial_balance"]   = initial
    stats["total_pnl"]         = round(stats["realized_pnl"] + stats["unrealized_pnl"], 4)
    stats["total_return_pct"]  = round((stats["total_pnl"] / initial) * 100, 2) if initial else 0
    stats["max_active_trades"] = config.MAX_ACTIVE_TRADES
    stats["simulation_mode"]   = config.SIMULATION_MODE
    return jsonify(stats)


@app.route("/api/trades")
def api_trades():
    status_filter = request.args.get("status", "all")
    trades = db.get_all_trades(limit=300)
    if status_filter != "all":
        trades = [t for t in trades if t["status"] == status_filter]
    return jsonify(trades)


@app.route("/api/leaderboard")
def api_leaderboard():
    return jsonify(db.get_leaderboard_cache())


@app.route("/api/wallet_history")
def api_wallet_history():
    return jsonify(db.get_wallet_history(limit=100))


@app.route("/api/bot_status")
def api_bot_status():
    # bot_manager is injected from main.py
    from web.app import bot_manager
    if bot_manager is None:
        return jsonify({"status": "not_started", "last_run": None, "last_error": None})
    return jsonify({
        "status":     bot_manager.status,
        "last_run":   bot_manager.last_run.isoformat() if bot_manager.last_run else None,
        "last_error": bot_manager.last_error,
    })


@app.route("/api/force_run", methods=["POST"])
def api_force_run():
    from web.app import bot_manager
    if bot_manager:
        bot_manager.force_run()
        return jsonify({"ok": True, "message": "Cycle triggered"})
    return jsonify({"ok": False, "message": "Bot not running"}), 400


@app.route("/api/trader_stats")
def api_trader_stats():
    return jsonify(db.get_all_trader_stats())


@app.route("/api/blacklist")
def api_blacklist():
    return jsonify(db.get_blacklisted_traders())


# Module-level reference set by main.py
bot_manager = None
