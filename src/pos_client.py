from src.logger import get_logger

logger = get_logger(__name__)
import os
import asyncio
import json
import math
import redis.asyncio as redis

r = redis.Redis(host=os.environ.get("REDIS_HOST", "localhost"), port=6379, db=0)

INVENTORY_FILE = "config/inventory.json"

# Stock assumed for an item whose inventory entry carries no stock
# figure. Deliberately mid-range: the pricing rules below discount
# only above 80 and add a scarcity premium only below 5, so the
# default yields the item's listed price — deterministic, with no
# invented scarcity or invented discounts. (Before Dec 29, 2026 the
# fallback was a random 1–100 per publish, so prices and scarcity
# claims changed every minute with no basis in any stock data.)
DEFAULT_STOCK_LEVEL = 50


def _item_usps(raw):
    """Selling points as a list of strings; a lone string is one point."""
    if isinstance(raw, str):
        return [raw] if raw.strip() else []
    if isinstance(raw, (list, tuple)):
        return [str(u) for u in raw if u is not None and str(u).strip()]
    return []


def _item_price(raw):
    """Price as a finite float, or None when the value cannot be priced.

    A hand-edited inventory can hold ``"nan"``/``"inf"`` (and Python's
    ``json`` accepts bare ``NaN``/``Infinity``), which a bare ``float()``
    passed through: the item was then published in ``live_inventory``
    with a NaN/infinite price instead of being skipped as unusable.
    Mirrors the finite check in ``src/llm_client._safe_float``.
    """
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        result = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _coerce_stock(raw):
    """A stock figure as an int, or None when the value is unusable.

    Bools and non-finite numbers are rejected, mirroring
    ``_item_price``: a hand-edited ``true`` or ``NaN`` in the
    inventory must not become a stock claim.
    """
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError):
        return None


def _stock_level(stock_levels, idx, item=None):
    """Stock for item idx — deterministic, never invented.

    Precedence: an explicit ``stock_levels`` sequence (the caller
    knows the stock), then the item's own ``stock_level``/``stock``
    figure from the inventory file, then ``DEFAULT_STOCK_LEVEL``.
    A missing or unusable value degrades to the next source instead
    of raising: the ``len()``/index sat outside the guard before, so
    a non-sequence ``stock_levels`` (a number, or a dict missing
    ``idx``) raised TypeError/KeyError out of
    ``build_dynamic_inventory`` and stopped dynamic pricing for
    every item, not just the malformed one.
    """
    if stock_levels is not None:
        try:
            if idx < len(stock_levels):
                coerced = _coerce_stock(stock_levels[idx])
                if coerced is not None:
                    return coerced
        except (TypeError, ValueError, OverflowError, KeyError, IndexError):
            pass
    if isinstance(item, dict):
        for key in ("stock_level", "stock"):
            coerced = _coerce_stock(item.get(key))
            if coerced is not None:
                return coerced
    return DEFAULT_STOCK_LEVEL


def build_dynamic_inventory(base_inventory, stock_levels=None):
    """Return a dynamic-pricing copy; never mutates base_inventory USPs.

    Malformed entries degrade instead of raising: a non-dict inventory
    yields an empty inventory, non-dict items and items without a usable
    price are skipped, and a string ``unique_selling_points`` stays one
    point instead of being split into characters. One bad item in a
    hand-edited ``config/inventory.json`` must not stop dynamic pricing
    (and the ``live_inventory`` publish) for every other item.
    """
    if not isinstance(base_inventory, dict):
        return {"store_name": "", "items": []}
    raw_items = base_inventory.get("items", [])
    if not isinstance(raw_items, (list, tuple)):
        raw_items = []
    dynamic_inventory = {
        "store_name": base_inventory.get("store_name", ""),
        "items": [],
    }
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        original_price = _item_price(item.get("price_usd"))
        if original_price is None:
            continue
        stock_level = _stock_level(stock_levels, idx, item)
        usps = _item_usps(item.get("unique_selling_points", []))
        if stock_level > 80:
            dynamic_price = round(original_price * 0.85, 2)
            usps.append("MANAGER'S SPECIAL: 15% OFF today only to clear inventory!")
        elif stock_level < 5:
            dynamic_price = round(original_price * 1.10, 2)
            usps.append(f"EXTREME SCARCITY: Only {stock_level} units left in the state. High demand item.")
        else:
            dynamic_price = original_price
        dynamic_inventory["items"].append({
            "product_name": item.get("product_name") or "Unknown",
            "price_usd": dynamic_price,
            "stock_level": stock_level,
            "unique_selling_points": usps,
        })
    return dynamic_inventory


async def mock_pos_system():
    logger.info("Starting Mock POS Dynamic Pricing System...")

    try:
        while True:
            try:
                # Read base inventory
                with open(INVENTORY_FILE, "r") as f:
                    base_inventory = json.load(f)

                dynamic_inventory = build_dynamic_inventory(base_inventory)

                # Publish to Redis cache
                await r.set("live_inventory", json.dumps(dynamic_inventory))

            except Exception as e:
                logger.info(f"[POS Client] Error updating dynamic pricing: {e}")

            # Update prices every 60 seconds
            await asyncio.sleep(60)
    except asyncio.CancelledError:
        logger.info("[POS Client] Stopped mock pricing system.")
    finally:
        await r.aclose()


if __name__ == "__main__":
    asyncio.run(mock_pos_system())
