"""
Bot core logic.
- Every CHECK_INTERVAL_MINUTES:
    1. Fetch leaderboard top N users
    2. For each user get their open positions
    3. Copy new positions (if < MAX_ACTIVE_TRADES)
    4. Check if already-copied positions were closed by the source user → close ours
    5. Refresh current prices and PnL for all active trades
    6. Check if any market resolved (won/lost)
"""

import logging
import threading
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Set

import config
import database as db
import polymarket_api as api

logger = logging.getLogger(__name__)


class BotManager:
    def __init__(self):
        self._stop_event = threading.Event()
        self._thread: threading.Thread = None
        self.last_run: datetime = None
        self.last_error: str = None
        self.status: str = "stopped"
        self._last_history_fetch: datetime = None  # throttle: fetch history once per hour

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self):
        db.init_db()
        db.get_wallet_balance()  # seed wallet if first run
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="bot-loop")
        self._thread.start()
        self.status = "running"
        logger.info("Bot started (simulation=%s)", config.SIMULATION_MODE)

    def stop(self):
        self._stop_event.set()
        self.status = "stopped"
        logger.info("Bot stopped")

    def force_run(self):
        """Run one cycle immediately (called from dashboard)."""
        threading.Thread(target=self._cycle, daemon=True, name="bot-manual").start()

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def _loop(self):
        while not self._stop_event.is_set():
            self._cycle()
            interval = config.CHECK_INTERVAL_MINUTES * 60
            self._stop_event.wait(timeout=interval)

    def _cycle(self):
        try:
            logger.info("=== Bot cycle starting ===")
            self.status = "running - checking"

            # 1. Refresh leaderboard
            leaderboard = self._fetch_leaderboard()

            # 2. Fetch 30-day closed position history for all leaderboard traders (once/hour)
            self._fetch_trader_history(leaderboard)

            # 3. Evaluate traders and auto-blacklist poor performers
            self._evaluate_traders(leaderboard)

            # 3. For each top user, maybe copy their positions
            self._copy_new_positions(leaderboard)

            # 5. Check if source users closed their positions
            self._check_position_changes(leaderboard)

            # 6. Refresh prices + PnL on all active trades
            self._refresh_active_trades()

            # 7. Check market resolution (won/lost)
            self._check_resolutions()

            self.last_run = datetime.utcnow()
            self.last_error = None
            self.status = "running - idle"
            logger.info("=== Bot cycle complete ===")

        except Exception as e:
            self.last_error = str(e)
            self.status = "running - error"
            logger.exception("Cycle error: %s", e)

    # ------------------------------------------------------------------
    # Step 1: Leaderboard
    # ------------------------------------------------------------------

    def _fetch_leaderboard(self) -> List[Dict]:
        users = api.get_leaderboard(limit=config.TOP_USERS_COUNT)
        if not users:
            logger.warning("Leaderboard returned empty – using cached")
            return db.get_leaderboard_cache()
        db.update_leaderboard_cache(users)
        logger.info("Leaderboard fetched: %d users", len(users))
        return users

    # ------------------------------------------------------------------
    # Step 2: Fetch 30-day closed position history (throttled: once/hour)
    # ------------------------------------------------------------------

    def _fetch_trader_history(self, leaderboard: List[Dict]):
        now = datetime.utcnow()
        if self._last_history_fetch and (now - self._last_history_fetch).total_seconds() < 3600:
            return  # already fetched within the last hour

        logger.info("Fetching 90-day trade history for %d leaderboard traders…", len(leaderboard))
        start_ts = int((now - timedelta(days=90)).timestamp())
        fetched, total_pos, private_count = 0, 0, 0

        for user in leaderboard:
            address = user.get("proxyWallet", user.get("address", ""))
            name    = user.get("userName", user.get("name", user.get("pseudonym", address[:8])))
            if not address:
                continue

            # Skip already-known private traders
            if db.is_trader_private(address):
                private_count += 1
                continue

            closed   = api.get_all_closed_positions(address, start_ts=start_ts)
            open_pos = api.get_user_positions(address)

            if not closed and not open_pos:
                db.mark_trader_private(address, name)
                logger.info("[PRIVATE] %s — no visible trades, permanently skipping", name)
                private_count += 1
                continue

            if closed:
                db.upsert_trader_history(address, closed)
                total_pos += len(closed)
            fetched += 1

        self._last_history_fetch = now
        logger.info(
            "Trader history updated: %d public traders, %d closed positions, %d private skipped",
            fetched, total_pos, private_count
        )

    # ------------------------------------------------------------------
    # Step 3: Evaluate traders → auto-blacklist
    # ------------------------------------------------------------------

    def _evaluate_traders(self, leaderboard: List[Dict]):
        for user in leaderboard:
            address = user.get("proxyWallet", user.get("address", ""))
            name = user.get("userName", user.get("name", user.get("pseudonym", address[:8])))
            if not address:
                continue
            if db.is_trader_private(address):
                continue
            if db.evaluate_and_blacklist(address, name):
                logger.warning(
                    "[BLACKLIST] %s (%s) blacklisted for %d days due to high loss rate",
                    name, address[:10], config.BLACKLIST_DURATION_DAYS
                )

    # ------------------------------------------------------------------
    # Step 3: Copy new positions
    # ------------------------------------------------------------------

    def _copy_new_positions(self, leaderboard: List[Dict]):
        active_count = db.count_active_trades()
        if active_count >= config.MAX_ACTIVE_TRADES:
            logger.info("Max active trades reached (%d) – skipping copy step", active_count)
            return

        wallet_balance = db.get_wallet_balance()
        trade_size = wallet_balance * config.TRADE_PERCENTAGE

        for user in leaderboard:
            address = user.get("proxyWallet", user.get("address", ""))
            name = user.get("userName", user.get("name", user.get("pseudonym", address[:8])))
            if not address:
                continue

            if db.is_trader_private(address):
                continue

            if db.is_trader_blacklisted(address):
                logger.info("[BLACKLIST] Skipping %s — currently blacklisted", name)
                continue

            positions = api.get_user_positions(address)
            if not positions:
                continue

            for pos in positions:
                if active_count >= config.MAX_ACTIVE_TRADES:
                    break

                condition_id = pos.get("conditionId", pos.get("condition_id", ""))
                token_id     = pos.get("asset", pos.get("tokenId", pos.get("token_id", "")))
                outcome      = pos.get("outcome", "Yes")
                title        = pos.get("title", pos.get("market", {}).get("question", "Unknown market"))
                end_date     = pos.get("endDate", pos.get("end_date", ""))
                current_val  = float(pos.get("currentValue", pos.get("current_value", 0)) or 0)

                # Skip tiny positions
                if current_val < config.MIN_POSITION_VALUE:
                    continue

                # Skip if already copied (any source user)
                if not condition_id or db.trade_exists(condition_id):
                    continue

                # Skip long-term markets
                if not self._is_short_term(end_date, title):
                    continue

                # Get live price before entry price check
                price = api.get_best_price(token_id) if token_id else None
                if price is None or price <= 0:
                    price = float(pos.get("avgPrice", pos.get("avg_price", 0.5)) or 0.5)

                # Skip if price has no meaningful upside or is too unlikely
                if price > config.MAX_ENTRY_PRICE:
                    logger.info("Skipping '%s': price %.2f%% too high (max %.0f%%)",
                                title[:50], price * 100, config.MAX_ENTRY_PRICE * 100)
                    continue
                if price < config.MIN_ENTRY_PRICE:
                    logger.info("Skipping '%s': price %.2f%% too low (min %.0f%%)",
                                title[:50], price * 100, config.MIN_ENTRY_PRICE * 100)
                    continue

                shares = trade_size / price if price > 0 else 0
                market_id = pos.get("marketId", pos.get("market_id", condition_id))

                trade_id = db.add_copied_trade(
                    market_id=market_id,
                    condition_id=condition_id,
                    token_id=token_id,
                    outcome=outcome,
                    market_title=title,
                    source_user=address,
                    source_user_name=name,
                    entry_price=round(price, 4),
                    size_usdc=round(trade_size, 4),
                    shares=round(shares, 4),
                    end_date=str(end_date),
                )
                active_count += 1

                logger.info(
                    "[COPY] Trade #%d | %s | %s | @%.3f | $%.2f USDC | from %s",
                    trade_id, outcome, title[:50], price, trade_size, name
                )

                if config.SIMULATION_MODE:
                    logger.info("  >> SIMULATION: trade recorded, not executed on-chain")

    # ------------------------------------------------------------------
    # Short-term filter
    # ------------------------------------------------------------------

    def _is_short_term(self, end_date: str, title: str = "") -> bool:
        """Return True only if the market ends within MAX_TRADE_END_DAYS days AND hasn't ended yet."""
        if not end_date:
            logger.info("Skipping '%s': no end_date", title[:50])
            return False
        try:
            # endDate may be "2026-03-12" or "2026-03-12T00:00:00Z"
            date_str = str(end_date).strip().split("T")[0]
            # Treat endDate as end-of-day UTC (23:59:59) to be generous
            market_end = datetime.strptime(date_str, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59, tzinfo=timezone.utc
            )
            now = datetime.now(timezone.utc)
            hours_until = (market_end - now).total_seconds() / 3600

            if hours_until < 0:
                logger.info("Skipping '%s': already ended (%s)", title[:50], date_str)
                return False

            max_hours = config.MAX_TRADE_END_DAYS * 24
            if hours_until > max_hours:
                logger.info(
                    "Skipping '%s': ends in %.0fh (max %dh)",
                    title[:50], hours_until, max_hours
                )
                return False

            logger.info("Accepting '%s': ends in %.0fh", title[:50], hours_until)
            return True
        except (ValueError, TypeError) as e:
            logger.warning("Could not parse end_date '%s': %s — skipping", end_date, e)
            return False

    # ------------------------------------------------------------------
    # Step 3: Check if source closed their position
    # ------------------------------------------------------------------

    def _check_position_changes(self, leaderboard: List[Dict]):
        active_trades = db.get_active_trades()
        if not active_trades:
            return

        # Build a map: source_user -> set of condition_ids they currently hold
        user_positions: Dict[str, Set[str]] = {}

        # Collect unique source users from active trades
        source_users = set(t["source_user"] for t in active_trades)

        for address in source_users:
            positions = api.get_user_positions(address)
            user_positions[address] = {
                p.get("conditionId", p.get("condition_id", ""))
                for p in positions
                if p.get("conditionId") or p.get("condition_id")
            }

        # Check each trade
        for trade in active_trades:
            still_open = trade["condition_id"] in user_positions.get(trade["source_user"], set())
            if not still_open:
                # Source user closed their position → close ours too
                current_price = api.get_best_price(trade["token_id"]) if trade["token_id"] else None
                if current_price is None:
                    current_price = trade["current_price"] or trade["entry_price"]

                pnl = (current_price - trade["entry_price"]) * trade["shares"]
                pnl = round(pnl, 4)

                db.close_trade(
                    trade_id=trade["id"],
                    status="position_closed",
                    current_price=current_price,
                    pnl=pnl,
                    notes=f"Source user {trade['source_user_name']} closed their position"
                )
                logger.info(
                    "[CLOSE] Trade #%d | %s | Source closed | PnL: $%.2f",
                    trade["id"], trade["market_title"][:40], pnl
                )

    # ------------------------------------------------------------------
    # Step 4: Refresh prices + unrealized PnL
    # ------------------------------------------------------------------

    def _refresh_active_trades(self):
        for trade in db.get_active_trades():
            if not trade["token_id"]:
                continue
            price = api.get_best_price(trade["token_id"])
            if price is None or price <= 0:
                continue
            pnl = (price - trade["entry_price"]) * trade["shares"]
            db.update_trade_price(trade["id"], round(price, 4), round(pnl, 4))

    # ------------------------------------------------------------------
    # Step 5: Check resolutions
    # ------------------------------------------------------------------

    def _check_resolutions(self):
        for trade in db.get_active_trades():
            market = api.get_market(trade["condition_id"])

            resolution_price = None
            source = None

            if market:
                officially_resolved = market.get("resolved", False) or market.get("closed", False)
                if officially_resolved:
                    rp = float(market.get("resolutionPrice", 0) or 0)
                    # If resolutionPrice missing, try outcomePrices array
                    if rp == 0:
                        outcomes = market.get("outcomes", [])
                        prices   = market.get("outcomePrices", [])
                        for o, p in zip(outcomes, prices):
                            if o.lower() == trade["outcome"].lower():
                                try:
                                    rp = float(p)
                                except (ValueError, TypeError):
                                    pass
                    resolution_price = rp
                    source = "official"

            # Fallback: if CLOB price is at the extreme (≤0.02 or ≥0.98), treat as resolved
            if resolution_price is None and trade["token_id"]:
                live_price = api.get_best_price(trade["token_id"])
                if live_price is not None:
                    if live_price >= 0.98:
                        resolution_price = 1.0
                        source = "price=%.3f" % live_price
                    elif live_price <= 0.02:
                        resolution_price = 0.0
                        source = "price=%.3f" % live_price

            if resolution_price is None:
                continue

            # resolution_price ~1.0 = won, ~0.0 = lost
            if resolution_price >= 0.98:
                final_price = 1.0
                status = "won"
            else:
                final_price = 0.0
                status = "lost"

            pnl = (final_price - trade["entry_price"]) * trade["shares"]
            pnl = round(pnl, 4)

            db.close_trade(
                trade_id=trade["id"],
                status=status,
                current_price=final_price,
                pnl=pnl,
                notes=f"Market resolved: {status}"
            )

            # Update wallet balance
            # Stake is never pre-deducted, so:
            #   Win  → add only the profit (pnl = final - entry * shares, stake stays in wallet)
            #   Loss → deduct the full stake (pnl ≈ -size_usdc, but we use size_usdc directly)
            current_balance = db.get_wallet_balance()
            if status == "won":
                new_balance = current_balance + pnl  # add profit only
            else:
                new_balance = current_balance - trade["size_usdc"]  # deduct stake
            db.update_wallet_balance(new_balance)

            logger.info(
                "[RESOLVED] Trade #%d | %s | Status: %s | PnL: $%.2f | New balance: $%.2f | via %s",
                trade["id"], trade["market_title"][:40], status.upper(), pnl, new_balance, source
            )
