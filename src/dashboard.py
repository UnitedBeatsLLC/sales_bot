import html
from contextlib import closing

from src.logger import get_logger

logger = get_logger(__name__)
import json
import math
import sqlite3
import uvicorn
import os
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from typing import List

app = FastAPI(title="Project Sirens Vendor Dashboard")
DB_FILE = "data/analytics.db"
INVENTORY_FILE = "config/inventory.json"


class InventoryItem(BaseModel):
    product_name: str
    price_usd: float
    unique_selling_points: List[str]


class InventoryUpdate(BaseModel):
    store_name: str
    items: List[InventoryItem]


def _dashboard_price(raw):
    """Item price as a finite float; malformed or non-finite uses 0.0.

    A live POS payload or hand-edited config can hold ``nan``/``inf``
    (Python's ``json`` accepts bare ``NaN``/``Infinity``, and
    ``float("inf")`` succeeds), which the old inline ``float()`` passed
    through so the page rendered ``$nan``/``$inf`` as a price. Mirrors
    the finite check in ``src/pos_client._item_price``; bools and junk
    degrade to 0.0 instead of raising or rendering as $1.00.
    """
    if isinstance(raw, bool) or raw is None:
        return 0.0
    try:
        result = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return result if math.isfinite(result) else 0.0


def _normalize_inventory(payload):
    """Return a renderable inventory dict, or None for a malformed payload.

    A payload is renderable only as a dict whose ``items`` entries are
    dicts; a non-list ``items`` degrades to an empty list.
    """
    if not isinstance(payload, dict):
        return None
    items = payload.get("items", [])
    if not isinstance(items, list):
        items = []
    return {
        "store_name": payload.get("store_name", ""),
        "items": [item for item in items if isinstance(item, dict)],
    }


def _read_static_inventory():
    """Static inventory from INVENTORY_FILE, or an empty inventory.

    A missing or corrupt config file (or a non-object document) must not
    raise out of an API handler; callers render the empty shape instead.
    """
    try:
        with open(INVENTORY_FILE, "r") as f:
            static_inventory = _normalize_inventory(json.load(f))
    except Exception as exc:
        logger.info(
            f"Dashboard: static inventory unavailable ({exc}); using empty inventory."
        )
        return {"store_name": "", "items": []}
    if static_inventory is None:
        logger.info(
            "Dashboard: static inventory had a malformed shape; using empty inventory."
        )
        return {"store_name": "", "items": []}
    return static_inventory


def _fetch_inventory():
    """Inventory for the dashboard: live POS cache, else static config, else empty.

    A Redis outage (or a corrupt cache payload) must not take the page
    down together with the cache; the static config is the fallback.
    """
    try:
        import redis

        client = redis.Redis(
            host=os.environ.get("REDIS_HOST", "localhost"), port=6379, db=0
        )
        live_inventory_bytes = client.get("live_inventory")
        if live_inventory_bytes:
            live_inventory = _normalize_inventory(
                json.loads(live_inventory_bytes.decode("utf-8"))
            )
            if live_inventory is not None:
                return live_inventory, (
                    "<span class='badge live'>Live POS Cache</span>"
                )
            logger.info(
                "Dashboard: live inventory had a malformed shape; using static config."
            )
    except Exception as exc:
        logger.info(
            f"Dashboard: live inventory unavailable ({exc}); using static config."
        )
    return _read_static_inventory(), (
        "<span class='badge static'>Static Config</span>"
    )


@app.get("/", response_class=HTMLResponse)
async def read_dashboard():
    # Fetch Analytics. Close on every path: a missing funnel table (fresh
    # checkout, analytics not yet started) used to raise before conn.close()
    # and leak the connection on every dashboard request.
    try:
        with closing(sqlite3.connect(DB_FILE)) as conn:
            cursor = conn.cursor()

            # Overall funnel stats
            cursor.execute("SELECT status, COUNT(*) FROM funnel GROUP BY status")
            funnel_data = dict(cursor.fetchall())

            # Strategy A/B testing stats
            cursor.execute(
                "SELECT strategy, COUNT(*) FROM funnel WHERE status='CONVERTED' GROUP BY strategy"
            )
            strategy_data = dict(cursor.fetchall())

            # Node performance stats
            cursor.execute(
                "SELECT node_id, COUNT(*) FROM funnel WHERE status='CONVERTED' GROUP BY node_id"
            )
            node_data = dict(cursor.fetchall())
    except Exception as e:
        funnel_data = {"Error": 1}
        strategy_data = {"Error": 1}
        node_data = {"Error": 1}

    # Ensure keys exist for the funnel
    f_approached = funnel_data.get("APPROACHED", 0)
    f_engaged = funnel_data.get("ENGAGED", 0)
    f_objection = funnel_data.get("OBJECTION_RAISED", 0)
    f_converted = funnel_data.get("CONVERTED", 0)

    # Fetch Inventory (live POS cache with static-config fallback)
    inventory_data, source_label = _fetch_inventory()

    # Build Inventory HTML Table
    inv_rows = ""
    for item in inventory_data.get("items", []):
        stock = item.get("stock_level", "N/A")
        price = _dashboard_price(item.get("price_usd", 0.0))
        name = item.get("product_name", "Unknown")
        usp_list = item.get("unique_selling_points", [])
        if isinstance(usp_list, str):
            usp_list = [usp_list]
        elif not isinstance(usp_list, (list, tuple)):
            usp_list = []
        usps = "<br>".join(html.escape(str(usp)) for usp in usp_list)
        inv_rows += f"<tr><td>{html.escape(str(name))}</td><td>${price:.2f}</td><td>{html.escape(str(stock))}</td><td>{usps}</td></tr>"

    strat_json = json.dumps(strategy_data).replace("</", "<\\/")
    html_content = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Sirens Dashboard</title>
        <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
        <style>
            :root {{
                --bg-color: #f4f7f6;
                --card-bg: #ffffff;
                --text-main: #333;
                --accent: #4a90e2;
            }}
            body {{
                font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                background-color: var(--bg-color);
                color: var(--text-main);
                margin: 0;
                padding: 20px 40px;
            }}
            h1 {{ text-align: center; color: var(--accent); margin-bottom: 40px; }}
            .grid {{
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: 20px;
                margin-bottom: 20px;
            }}
            .card {{
                background: var(--card-bg);
                padding: 25px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.05);
            }}
            .card h2 {{ margin-top: 0; font-size: 1.2rem; border-bottom: 2px solid #eee; padding-bottom: 10px; }}
            .chart-container {{ position: relative; height: 300px; width: 100%; }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 15px; }}
            th, td {{ padding: 12px 15px; text-align: left; border-bottom: 1px solid #ddd; }}
            th {{ background-color: #f8f9fa; font-weight: 600; }}
            .badge {{ padding: 5px 10px; border-radius: 12px; font-size: 0.8rem; font-weight: bold; color: white; }}
            .badge.live {{ background-color: #2ecc71; }}
            .badge.static {{ background-color: #e74c3c; }}
        </style>
    </head>
    <body>
        <h1>Project Sirens Central Hub</h1>

        <div class="grid">
            <div class="card">
                <h2>Conversion Funnel Metrics</h2>
                <div class="chart-container">
                    <canvas id="funnelChart"></canvas>
                </div>
            </div>

            <div class="card">
                <h2>A/B Strategy Win-Rates (Conversions)</h2>
                <div class="chart-container">
                    <canvas id="strategyChart"></canvas>
                </div>
            </div>
        </div>

        <div class="card">
            <h2>Current Inventory (Store: {html.escape(str(inventory_data.get('store_name', '')))}) - {source_label}</h2>
            <table>
                <thead>
                    <tr>
                        <th>Product</th>
                        <th>Price</th>
                        <th>Stock Level</th>
                        <th>Selling Points</th>
                    </tr>
                </thead>
                <tbody>
                    {inv_rows}
                </tbody>
            </table>
        </div>

        <script>
            // Funnel Chart
            const ctxFunnel = document.getElementById('funnelChart').getContext('2d');
            new Chart(ctxFunnel, {{
                type: 'bar',
                data: {{
                    labels: ['Approached', 'Engaged', 'Objection', 'Converted'],
                    datasets: [{{
                        label: 'Customers',
                        data: [{f_approached}, {f_engaged}, {f_objection}, {f_converted}],
                        backgroundColor: [
                            'rgba(54, 162, 235, 0.6)',
                            'rgba(255, 206, 86, 0.6)',
                            'rgba(255, 99, 132, 0.6)',
                            'rgba(46, 204, 113, 0.6)'
                        ],
                        borderWidth: 1
                    }}]
                }},
                options: {{
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {{ y: {{ beginAtZero: true }} }}
                }}
            }});

            // Strategy Chart
            const ctxStrategy = document.getElementById('strategyChart').getContext('2d');
            const stratData = {strat_json};
            new Chart(ctxStrategy, {{
                type: 'doughnut',
                data: {{
                    labels: Object.keys(stratData),
                    datasets: [{{
                        data: Object.values(stratData),
                        backgroundColor: ['#9b59b6', '#34495e', '#e67e22', '#1abc9c']
                    }}]
                }},
                options: {{ responsive: true, maintainAspectRatio: false }}
            }});
        </script>
    </body>
    </html>
    """
    return html_content


@app.get("/api/inventory")
async def get_inventory():
    return _read_static_inventory()


def _inventory_update_payload(inventory, existing):
    """Update payload that preserves unrelated keys from the existing file.

    The hub and LLM read ``promotions`` (and any other owner keys) from
    the same ``config/inventory.json``. Writing only the model's
    ``store_name``/``items`` silently deleted those keys on every legacy
    dashboard save, disabling promotional matching until they were
    re-entered in the hub. Mirrors the hub writers, which load the
    existing dict and overwrite only the keys they own.
    """
    payload = dict(existing) if isinstance(existing, dict) else {}
    items = []
    for item in inventory.items:
        dump = item.model_dump() if hasattr(item, "model_dump") else item.dict()
        items.append(dump)
    payload["store_name"] = inventory.store_name
    payload["items"] = items
    return payload


def _read_existing_inventory_config():
    """Existing inventory file as a dict; missing/corrupt/non-object is {}."""
    try:
        with open(INVENTORY_FILE, "r") as f:
            data = json.load(f)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


@app.post("/api/inventory")
async def update_inventory(inventory: InventoryUpdate):
    # Reject non-finite/negative prices before writing: json.dump would
    # otherwise store bare NaN/Infinity in the shared inventory config,
    # which strict parsers reject and the LLM prompt renders verbatim.
    for item in inventory.items:
        price = item.price_usd
        if isinstance(price, bool) or not math.isfinite(price) or price < 0:
            raise HTTPException(
                status_code=422,
                detail=f"price_usd for {item.product_name!r} must be a finite, non-negative number.",
            )
    try:
        payload = _inventory_update_payload(
            inventory, _read_existing_inventory_config()
        )
        with open(INVENTORY_FILE, "w") as f:
            json.dump(payload, f, indent=2)
        return {"status": "success", "message": "Inventory updated successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def serve_dashboard():
    config = uvicorn.Config(app, host="0.0.0.0", port=8000, log_level="info")
    server = uvicorn.Server(config)
    logger.info("Starting Vendor Dashboard on port 8000...")
    await server.serve()


if __name__ == "__main__":
    import asyncio

    asyncio.run(serve_dashboard())
