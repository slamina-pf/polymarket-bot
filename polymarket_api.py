"""
Polymarket API wrapper.
Endpoints used:
  - data-api.polymarket.com  → leaderboard, positions, events
  - gamma-api.polymarket.com → market details / resolution
  - clob.polymarket.com      → live mid prices
"""

import requests
import logging
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)

DATA_API   = "https://data-api.polymarket.com"
GAMMA_API  = "https://gamma-api.polymarket.com"
CLOB_API   = "https://clob.polymarket.com"

HEADERS = {"User-Agent": "polymarket-copybot/1.0"}
TIMEOUT = 15  # seconds


def _get(url: str, params: dict = None) -> any:
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        logger.error("API error [%s]: %s", url, e)
        return None


# ---------------------------------------------------------------------------
# Leaderboard
# ---------------------------------------------------------------------------

def get_leaderboard(limit: int = 10) -> List[Dict]:
    """
    Returns top traders sorted by all-time profit.
    Each entry: { address, name, profit, volume, rank }
    """
    data = _get(
        f"{DATA_API}/v1/leaderboard",
        params={"category": "OVERALL", "timePeriod": "ALL", "orderBy": "PNL", "limit": limit}
    )
    if data is None:
        return []
    # API may return list directly or wrapped in a key
    if isinstance(data, list):
        return data
    return data.get("data", data.get("leaderboard", []))


# ---------------------------------------------------------------------------
# Positions
# ---------------------------------------------------------------------------

def get_user_positions(address: str) -> List[Dict]:
    """
    Returns open positions for a wallet address.
    Each entry: {
        conditionId, asset (tokenId), size, avgPrice,
        currentValue, outcome, title, endDate, ...
    }
    """
    data = _get(f"{DATA_API}/positions", params={"user": address, "sizeThreshold": 0.1})
    if data is None:
        return []
    if isinstance(data, list):
        return data
    return data.get("data", [])


# ---------------------------------------------------------------------------
# Market info
# ---------------------------------------------------------------------------

def get_market(condition_id: str) -> Optional[Dict]:
    """
    Returns market details including resolution status.
    """
    data = _get(f"{GAMMA_API}/markets", params={"condition_ids": condition_id})
    if data and isinstance(data, list) and len(data) > 0:
        return data[0]
    return None


def get_market_by_token(token_id: str) -> Optional[Dict]:
    """Returns market info by YES/NO token id."""
    data = _get(f"{GAMMA_API}/markets", params={"clob_token_ids": token_id})
    if data and isinstance(data, list):
        return data[0]
    return None


# ---------------------------------------------------------------------------
# Live price
# ---------------------------------------------------------------------------

def get_token_price(token_id: str) -> Optional[float]:
    """
    Returns the current mid price (0-1) for a given CLOB token.
    """
    data = _get(f"{CLOB_API}/midpoint", params={"token_id": token_id})
    if data:
        try:
            return float(data.get("mid", 0))
        except (ValueError, TypeError):
            pass
    return None


def get_last_trade_price(token_id: str) -> Optional[float]:
    """Fallback price using last trade endpoint."""
    data = _get(f"{CLOB_API}/last-trade-price", params={"token_id": token_id})
    if data:
        try:
            return float(data.get("price", 0))
        except (ValueError, TypeError):
            pass
    return None


def get_best_price(token_id: str) -> Optional[float]:
    """Try midpoint first, then last trade price."""
    price = get_token_price(token_id)
    if price is not None and price > 0:
        return price
    return get_last_trade_price(token_id)


# ---------------------------------------------------------------------------
# Closed positions (trade history)
# ---------------------------------------------------------------------------

def get_closed_positions(address: str, start_ts: int = None, limit: int = 50, offset: int = 0) -> List[Dict]:
    """
    Returns closed/resolved positions for a wallet with realized PnL.
    start_ts: unix timestamp — only return positions closed after this time.
    """
    params = {
        "user": address,
        "limit": limit,
        "offset": offset,
        "sortBy": "TIMESTAMP",
        "sortDirection": "DESC",
    }
    data = _get(f"{DATA_API}/closed-positions", params=params)
    if data is None:
        return []
    positions = data if isinstance(data, list) else data.get("data", [])

    if start_ts:
        positions = [p for p in positions if int(p.get("timestamp", 0) or 0) >= start_ts]

    return positions


def get_all_closed_positions(address: str, start_ts: int = None, max_positions: int = 200) -> List[Dict]:
    """
    Paginate through closed positions since start_ts, capped at max_positions.
    Sorted DESC by timestamp so we stop early once we pass the start date.
    """
    all_positions = []
    offset = 0
    limit = 50
    while len(all_positions) < max_positions:
        batch = get_closed_positions(address, start_ts=None, limit=limit, offset=offset)
        if not batch:
            break
        if start_ts:
            filtered = [p for p in batch if int(p.get("timestamp", 0) or 0) >= start_ts]
            all_positions.extend(filtered)
            if len(filtered) < len(batch):
                break  # hit positions older than start_ts, stop paginating
        else:
            all_positions.extend(batch)
        if len(batch) < limit:
            break
        offset += limit
    return all_positions[:max_positions]
