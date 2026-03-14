"""
SQLite database layer.
Tables:
  - wallet          : balance history
  - copied_trades   : every trade the bot copied
  - leaderboard_cache: last known leaderboard snapshot
"""

import sqlite3
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import List, Dict, Optional

import config

logger = logging.getLogger(__name__)


@contextmanager
def get_conn():
    conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Init
# ---------------------------------------------------------------------------

def init_db():
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS wallet (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            balance     REAL    NOT NULL,
            recorded_at TEXT    NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS copied_trades (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id       TEXT    NOT NULL,
            condition_id    TEXT    NOT NULL,
            token_id        TEXT    NOT NULL,
            outcome         TEXT    NOT NULL,   -- 'Yes' or 'No'
            market_title    TEXT    NOT NULL,
            source_user     TEXT    NOT NULL,   -- wallet address we copied from
            source_user_name TEXT,
            entry_price     REAL    NOT NULL,   -- price at time of copy (0-1)
            size_usdc       REAL    NOT NULL,   -- USDC invested
            shares          REAL    NOT NULL,   -- shares = size_usdc / entry_price
            status          TEXT    NOT NULL DEFAULT 'active',
                -- active | won | lost | cancelled | position_closed
            current_price   REAL,
            pnl             REAL    DEFAULT 0,
            created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
            resolved_at     TEXT,
            end_date        TEXT,
            notes           TEXT
        );

        CREATE TABLE IF NOT EXISTS leaderboard_cache (
            address     TEXT PRIMARY KEY,
            name        TEXT,
            profit      REAL,
            volume      REAL,
            rank_pos    INTEGER,
            updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS trader_history (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            address         TEXT NOT NULL,
            condition_id    TEXT NOT NULL,
            title           TEXT,
            outcome         TEXT,
            avg_price       REAL,
            size_usdc       REAL,
            realized_pnl    REAL,
            end_date        TEXT,
            closed_at       INTEGER,
            fetched_at      TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(address, condition_id)
        );

        CREATE TABLE IF NOT EXISTS private_traders (
            address     TEXT PRIMARY KEY,
            name        TEXT,
            detected_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS trader_blacklist (
            address       TEXT PRIMARY KEY,
            name          TEXT,
            loss_rate     REAL,
            total_trades  INTEGER,
            blocked_at    TEXT NOT NULL DEFAULT (datetime('now')),
            blocked_until TEXT NOT NULL,
            reason        TEXT
        );
        """)
    logger.info("Database initialized at %s", config.DB_PATH)


# ---------------------------------------------------------------------------
# Wallet
# ---------------------------------------------------------------------------

def get_wallet_balance() -> float:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT balance FROM wallet ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row:
            return row["balance"]
        # First run: seed with initial balance
        conn.execute(
            "INSERT INTO wallet (balance) VALUES (?)",
            (config.INITIAL_WALLET_BALANCE,)
        )
        return config.INITIAL_WALLET_BALANCE


def update_wallet_balance(new_balance: float):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO wallet (balance) VALUES (?)",
            (new_balance,)
        )


def get_wallet_history(limit: int = 50) -> List[Dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT balance, recorded_at FROM wallet ORDER BY id DESC LIMIT ?",
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Copied Trades
# ---------------------------------------------------------------------------

def trade_exists(condition_id: str) -> bool:
    """Check if we have ever copied this market (any status). Prevents all re-copies."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM copied_trades WHERE condition_id = ?",
            (condition_id,)
        ).fetchone()
        return row is not None


def count_active_trades() -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM copied_trades WHERE status = 'active'"
        ).fetchone()
        return row["cnt"]


def add_copied_trade(
    market_id: str,
    condition_id: str,
    token_id: str,
    outcome: str,
    market_title: str,
    source_user: str,
    source_user_name: str,
    entry_price: float,
    size_usdc: float,
    shares: float,
    end_date: str = None,
) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO copied_trades
               (market_id, condition_id, token_id, outcome, market_title,
                source_user, source_user_name, entry_price, size_usdc, shares,
                current_price, end_date)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (market_id, condition_id, token_id, outcome, market_title,
             source_user, source_user_name, entry_price, size_usdc, shares,
             entry_price, end_date)
        )
        return cur.lastrowid


def get_active_trades() -> List[Dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM copied_trades WHERE status = 'active' ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_all_trades(limit: int = 200) -> List[Dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM copied_trades ORDER BY created_at DESC LIMIT ?",
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def update_trade_price(trade_id: int, current_price: float, pnl: float):
    with get_conn() as conn:
        conn.execute(
            "UPDATE copied_trades SET current_price=?, pnl=? WHERE id=?",
            (current_price, pnl, trade_id)
        )


def close_trade(trade_id: int, status: str, current_price: float, pnl: float, notes: str = ""):
    """status: won | lost | cancelled | position_closed"""
    with get_conn() as conn:
        conn.execute(
            """UPDATE copied_trades
               SET status=?, current_price=?, pnl=?, resolved_at=datetime('now'), notes=?
               WHERE id=?""",
            (status, current_price, pnl, notes, trade_id)
        )


def get_active_trades_for_user(source_user: str) -> List[Dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM copied_trades WHERE source_user=? AND status='active'",
            (source_user,)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Leaderboard cache
# ---------------------------------------------------------------------------

def update_leaderboard_cache(users: List[Dict]):
    with get_conn() as conn:
        conn.execute("DELETE FROM leaderboard_cache")
        for u in users:
            conn.execute(
                """INSERT OR REPLACE INTO leaderboard_cache
                   (address, name, profit, volume, rank_pos, updated_at)
                   VALUES (?,?,?,?,?,datetime('now'))""",
                (
                    u.get("proxyWallet", u.get("address", "")),
                    u.get("userName", u.get("name", u.get("pseudonym", "Unknown"))),
                    u.get("pnl", u.get("profit", u.get("profitLoss", 0))),
                    u.get("vol", u.get("volume", 0)),
                    int(u.get("rank", u.get("rank_pos", 0))),
                )
            )


def get_leaderboard_cache() -> List[Dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM leaderboard_cache ORDER BY rank_pos ASC"
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Trader History (from Polymarket closed-positions API)
# ---------------------------------------------------------------------------

def upsert_trader_history(address: str, positions: list):
    """Insert or ignore closed positions for a trader."""
    with get_conn() as conn:
        for p in positions:
            conn.execute(
                """INSERT OR IGNORE INTO trader_history
                   (address, condition_id, title, outcome, avg_price, size_usdc, realized_pnl, end_date, closed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    address,
                    p.get("conditionId", ""),
                    p.get("title", ""),
                    p.get("outcome", ""),
                    float(p.get("avgPrice", 0) or 0),
                    float(p.get("totalBought", 0) or 0),
                    float(p.get("realizedPnl", 0) or 0),
                    p.get("endDate", ""),
                    int(p.get("timestamp", 0) or 0),
                )
            )


def get_all_trader_stats() -> List[Dict]:
    """
    Return aggregated 30-day stats per trader from trader_history,
    joined with leaderboard_cache and blacklist status.
    """
    cutoff = int((datetime.utcnow() - timedelta(days=90)).timestamp())
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                lc.address,
                lc.name,
                lc.rank_pos,
                lc.profit          AS alltime_profit,
                COUNT(th.id)       AS total_trades,
                SUM(CASE WHEN th.realized_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN th.realized_pnl < 0 THEN 1 ELSE 0 END) AS losses,
                ROUND(100.0 * SUM(CASE WHEN th.realized_pnl > 0 THEN 1 ELSE 0 END)
                    / NULLIF(COUNT(th.id), 0), 1)                      AS win_rate,
                ROUND(SUM(th.realized_pnl), 2)                         AS realized_pnl,
                ROUND(AVG(th.avg_price), 3)                            AS avg_entry,
                (bl.address IS NOT NULL AND bl.blocked_until > datetime('now')) AS is_blacklisted,
                bl.blocked_until,
                bl.loss_rate       AS bl_loss_rate,
                bl.reason          AS bl_reason,
                (pt.address IS NOT NULL)                               AS is_private
            FROM leaderboard_cache lc
            LEFT JOIN trader_history th
                ON th.address = lc.address AND th.closed_at >= ?
            LEFT JOIN trader_blacklist bl
                ON bl.address = lc.address
            LEFT JOIN private_traders pt
                ON pt.address = lc.address
            GROUP BY lc.address
            ORDER BY
                pt.address IS NOT NULL ASC,       -- private last
                COUNT(th.id) = 0 ASC,             -- no-data last
                ROUND(100.0 * SUM(CASE WHEN th.realized_pnl > 0 THEN 1 ELSE 0 END)
                    / NULLIF(COUNT(th.id), 0), 1) DESC NULLS LAST,
                ROUND(SUM(th.realized_pnl), 2) DESC NULLS LAST
            """,
            (cutoff,)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Private Traders
# ---------------------------------------------------------------------------

def mark_trader_private(address: str, name: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO private_traders (address, name) VALUES (?, ?)",
            (address, name)
        )


def is_trader_private(address: str) -> bool:
    with get_conn() as conn:
        return conn.execute(
            "SELECT 1 FROM private_traders WHERE address = ?", (address,)
        ).fetchone() is not None


def get_private_traders() -> List[Dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM private_traders ORDER BY detected_at DESC"
        ).fetchall()]


# ---------------------------------------------------------------------------
# Trader Blacklist
# ---------------------------------------------------------------------------

def is_trader_blacklisted(address: str) -> bool:
    """Return True if the trader is currently blacklisted (blocked_until is in the future)."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT blocked_until FROM trader_blacklist WHERE address = ?",
            (address,)
        ).fetchone()
        if not row:
            return False
        return datetime.utcnow() < datetime.fromisoformat(row["blocked_until"])


def blacklist_trader(address: str, name: str, loss_rate: float, total_trades: int, reason: str):
    """Add or update a trader in the blacklist for BLACKLIST_DURATION_DAYS."""
    blocked_until = (datetime.utcnow() + timedelta(days=config.BLACKLIST_DURATION_DAYS)).isoformat()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO trader_blacklist (address, name, loss_rate, total_trades, blocked_at, blocked_until, reason)
               VALUES (?, ?, ?, ?, datetime('now'), ?, ?)
               ON CONFLICT(address) DO UPDATE SET
                   name=excluded.name,
                   loss_rate=excluded.loss_rate,
                   total_trades=excluded.total_trades,
                   blocked_at=datetime('now'),
                   blocked_until=excluded.blocked_until,
                   reason=excluded.reason""",
            (address, name, round(loss_rate, 4), total_trades, blocked_until, reason)
        )


def get_blacklisted_traders() -> List[Dict]:
    """Return all blacklisted traders (including expired ones for history)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT *, (blocked_until > datetime('now')) as is_active FROM trader_blacklist ORDER BY blocked_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def evaluate_and_blacklist(address: str, name: str) -> bool:
    """
    Check a trader's win/loss record using trader_history (30-day Polymarket data) as
    primary source, falling back to copied_trades if no history is available.
    Blacklists for BLACKLIST_DURATION_DAYS if loss rate >= BLACKLIST_LOSS_THRESHOLD.
    Returns True if they were (re)blacklisted.
    """
    cutoff = int((datetime.utcnow() - timedelta(days=90)).timestamp())

    with get_conn() as conn:
        # Primary: use real Polymarket history
        hist = conn.execute(
            """SELECT COUNT(*) as total,
                      SUM(CASE WHEN realized_pnl < 0 THEN 1 ELSE 0 END) as losses
               FROM trader_history
               WHERE address = ? AND closed_at >= ?""",
            (address, cutoff)
        ).fetchone()

        total  = hist["total"] or 0
        losses = hist["losses"] or 0
        source = "polymarket_history"

        # Fallback: use bot's own copied_trades
        if total < config.BLACKLIST_MIN_TRADES:
            bot = conn.execute(
                """SELECT COUNT(*) as total,
                          SUM(CASE WHEN status='lost' THEN 1 ELSE 0 END) as losses
                   FROM copied_trades
                   WHERE source_user = ? AND status IN ('won', 'lost')""",
                (address,)
            ).fetchone()
            total  = bot["total"] or 0
            losses = bot["losses"] or 0
            source = "copied_trades"

    if total < config.BLACKLIST_MIN_TRADES:
        return False

    loss_rate = losses / total
    if loss_rate < config.BLACKLIST_LOSS_THRESHOLD:
        return False

    reason = f"Loss rate {loss_rate:.0%} over {total} trades [{source}] (threshold: {config.BLACKLIST_LOSS_THRESHOLD:.0%})"
    blacklist_trader(address, name, loss_rate, total, reason)
    return True


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

def get_stats() -> Dict:
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) as cnt FROM copied_trades").fetchone()["cnt"]
        active = conn.execute(
            "SELECT COUNT(*) as cnt FROM copied_trades WHERE status='active'"
        ).fetchone()["cnt"]
        won = conn.execute(
            "SELECT COUNT(*) as cnt, COALESCE(SUM(pnl),0) as total_pnl "
            "FROM copied_trades WHERE status='won'"
        ).fetchone()
        lost = conn.execute(
            "SELECT COUNT(*) as cnt, COALESCE(SUM(pnl),0) as total_pnl "
            "FROM copied_trades WHERE status='lost'"
        ).fetchone()
        cancelled = conn.execute(
            "SELECT COUNT(*) as cnt FROM copied_trades WHERE status IN ('cancelled','position_closed')"
        ).fetchone()["cnt"]
        unrealized = conn.execute(
            "SELECT COALESCE(SUM(pnl),0) as total FROM copied_trades WHERE status='active'"
        ).fetchone()["total"]

        return {
            "total_trades": total,
            "active_trades": active,
            "won_trades": won["cnt"],
            "lost_trades": lost["cnt"],
            "cancelled_trades": cancelled,
            "realized_pnl": round((won["total_pnl"] or 0) + (lost["total_pnl"] or 0), 4),
            "unrealized_pnl": round(unrealized or 0, 4),
            "won_pnl": round(won["total_pnl"] or 0, 4),
            "lost_pnl": round(lost["total_pnl"] or 0, 4),
        }
