import sys
import os
import json
import datetime
import math

# Ensure project root is in sys.path so we can import src modules globally
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from contextlib import asynccontextmanager
import signal
import io
import csv
from typing import List, Optional
from fastapi import FastAPI, Request, Form, Depends, HTTPException, status, WebSocket, WebSocketDisconnect, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
import secrets
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, Integer, select
from .database import get_db, init_db, Interaction
from .ab_engine import bandit_engine
from .webhooks import webhook_manager


class ConnectionManager:
    """Manages active WebSocket connections for broadcasting real-time dashboard events."""
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception:
                self.disconnect(connection)


ws_manager = ConnectionManager()

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield

app = FastAPI(title="Project Sirens Dashboard", lifespan=lifespan)
security = HTTPBasic()

def get_current_username(credentials: HTTPBasicCredentials = Depends(security)):
    correct_username = secrets.compare_digest(credentials.username, os.getenv("ADMIN_USER", "admin"))
    correct_password = secrets.compare_digest(credentials.password, os.getenv("ADMIN_PASS", "password"))
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username

os.makedirs("hub/templates", exist_ok=True)

templates = Jinja2Templates(directory="hub/templates")

def _bandit_insights_for_framework(framework_stats, fw_target):
    """Build LLM bandit insights from percent-valued framework stats.

    get_framework_performance() returns conversion_rate/ci_lower/ci_upper
    already as percents (0-100); do not rescale them.
    """
    if not isinstance(framework_stats, dict):
        framework_stats = {}
    target_stats = framework_stats.get(fw_target, {}) or {}
    if not isinstance(target_stats, dict):
        target_stats = {}

    def _safe_percent(value):
        # Mirror hub/ab_engine._safe_float: bools, non-finite values, and
        # values too large for float() must degrade to 0.0, not render
        # as nan%/inf% in the confidence interval or raise OverflowError
        # out of simulate_detection and drop all bandit insights.
        if isinstance(value, bool) or value is None:
            return 0.0
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return result if math.isfinite(result) else 0.0

    win_rate = _safe_percent(target_stats.get("conversion_rate", 0.0))
    ci_lower = _safe_percent(target_stats.get("ci_lower", 0.0))
    ci_upper = _safe_percent(target_stats.get("ci_upper", 0.0))
    return {
        "recommended_framework": fw_target,
        "win_rate": win_rate,
        "guidance": f"Bandit optimization active with empirical win rate {win_rate:.1f}%. Prioritize high-conversion value hooks.",
        "confidence_interval": f"[{ci_lower:.1f}% - {ci_upper:.1f}%]"
    }

def _clamp_bandit_param(value, low, high, current):
    """Bandit form/API value clamped to [low, high]; malformed keeps current.

    The config endpoints clamped with ``max(low, min(high, float(v)))``;
    for NaN the inner ``min`` returns the bound, so a submitted ``nan``
    silently became the maximum (e.g. epsilon 1.0). Non-finite, bool, or
    junk values must leave the running value untouched instead.
    """
    if isinstance(value, bool) or value is None:
        return current
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return current
    return max(low, min(high, result)) if math.isfinite(result) else current


def _validated_price(value, label, maximum=None):
    """Form price as a finite, non-negative float; junk raises ValueError.

    FastAPI parses the form strings ``nan``/``inf`` into floats without
    error, and ``json.dump`` then writes bare ``NaN``/``Infinity`` into
    ``config/inventory.json``: strict JSON parsers reject the file, and
    the LLM prompt (which dumps inventory verbatim) renders ``nan%``
    discounts. Readers already degrade non-finite prices to 0, but the
    write itself must not poison the shared config; the caller's error
    page surfaces the rejection and the file stays untouched. Discounts
    are additionally capped at 100%.
    """
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} must be a finite, non-negative number.")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label} must be a finite, non-negative number.") from None
    if not math.isfinite(result) or result < 0 or (maximum is not None and result > maximum):
        raise ValueError(f"{label} must be a finite, non-negative number.")
    return result


def get_config_path(filename):
    if os.path.exists(f"config/{filename}"):
        return f"config/{filename}"
    elif os.path.exists(f"../config/{filename}"):
        return f"../config/{filename}"
    return f"../config/{filename}"

def _ensure_config_dict(data, fallback):
    """Loaded config as a dict; a non-object JSON document degrades to fallback."""
    return data if isinstance(data, dict) else dict(fallback)

def _mutable_config_list(config, key):
    """List stored under key, replaced with [] in place when it is not a list.

    A hand-edited config can hold a string or dict where the writers expect
    a list: appending then crashes, and filtering a string silently splits
    it into characters. Degrading to an empty list lets the write proceed
    and repairs the shape on save. Corrupt (unparseable) JSON is untouched:
    it still raises in the caller and surfaces as an error page.
    """
    value = config.get(key)
    if not isinstance(value, list):
        value = []
        config[key] = value
    return value

def _camera_index():
    """Camera index as text: system_config CAMERA_INDEX, else env, else 0.

    The dashboard header and settings form render ``camera_index`` and
    ``/api/status`` reports it, but ``read_root`` never put it in the
    template context, so the live-mode badge showed ``Cam ()`` and the
    settings field was always blank.
    """
    camera_index = os.getenv("CAMERA_INDEX", "0")
    sys_config_path = get_config_path("system_config.json")
    if os.path.exists(sys_config_path):
        try:
            with open(sys_config_path, "r") as f:
                cfg = _ensure_config_dict(json.load(f), {})
            cfg_camera = cfg.get("CAMERA_INDEX")
            if cfg_camera is not None:
                camera_index = cfg_camera
        except Exception:
            pass
    return str(camera_index)


def _mock_vision_enabled(value):
    """Mock-vision flag as a bool, mirroring src/vision.py.

    ``USE_MOCK_VISION`` arrives as an env string or as the raw
    ``config/system_config.json`` value, so a hand-edited config can
    hold JSON ``true``/``false`` or ``1``/``0`` where the dashboard
    expected only ``"True"``/``"False"``. Comparing the raw value
    against ``"True"`` then reported Live mode while the vision loop
    (which coerces the same shapes) was actually running mock mode.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    if isinstance(value, (int, float)):
        return value != 0
    return False


def _use_mock_vision():
    """Canonical "True"/"False" mock-vision flag for the dashboard.

    Resolution matches the vision loop (src/llm_client.py
    get_system_config): the env value is the default and a saved
    ``config/system_config.json`` value wins when present. read_root
    used to read only the env, so after a restart the dashboard
    badge and settings select disagreed with both /api/status and
    the mode vision was actually running.
    """
    value = os.getenv("USE_MOCK_VISION", "True")
    sys_config_path = get_config_path("system_config.json")
    if os.path.exists(sys_config_path):
        try:
            with open(sys_config_path, "r") as f:
                cfg = _ensure_config_dict(json.load(f), {})
            cfg_value = cfg.get("USE_MOCK_VISION")
            if cfg_value is not None:
                value = cfg_value
        except Exception:
            pass
    return "True" if _mock_vision_enabled(value) else "False"


class InteractionCreate(BaseModel):
    attributes: str
    response: str
    sales_framework: str = "Unknown"
    tts_latency_ms: int = 0

@app.post("/api/log_interaction")
async def log_interaction(interaction: InteractionCreate, db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        db_interaction = Interaction(
            attributes=interaction.attributes,
            response=interaction.response,
            sales_framework=interaction.sales_framework,
            tts_latency_ms=interaction.tts_latency_ms
        )
        db.add(db_interaction)
        await db.commit()
        await db.refresh(db_interaction)

        # Broadcast event to connected WebSocket dashboards
        event_data = {
            "id": db_interaction.id,
            "timestamp": db_interaction.timestamp.strftime('%Y-%m-%d %H:%M'),
            "attributes": db_interaction.attributes,
            "response": db_interaction.response,
            "sales_framework": db_interaction.sales_framework,
            "tts_latency_ms": db_interaction.tts_latency_ms,
            "is_lead": db_interaction.is_lead,
            "follow_up_notes": db_interaction.follow_up_notes,
            "feedback_score": db_interaction.feedback_score
        }
        await ws_manager.broadcast({
            "event": "NEW_INTERACTION",
            "data": event_data
        })

        # Asynchronously dispatch outbound webhook
        await webhook_manager.dispatch_event("NEW_INTERACTION", event_data)

        return {"status": "success", "id": db_interaction.id}
    except Exception as e:
        await db.rollback()
        print(f"Database error during log_interaction: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to log interaction.")

@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request, simulated_response: str = "", error_message: str = "", db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    store_name = ""
    items = []
    promotions = []
    sales_framework = ""
    tactics_enforced = []
    constraints = []

    try:
        inv_path = get_config_path("inventory.json")
        if inv_path:
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), {})
                store_name = inv.get("store_name", "")
                items = _mutable_config_list(inv, "items")
                promotions = _mutable_config_list(inv, "promotions")
    except Exception as e:
        print(f"Error loading config: {e}")
        error_message = f"Failed to load configurations: {e}"

    try:
        pm_path = get_config_path("prompt_modifiers.json")
        if pm_path:
            with open(pm_path, "r") as f:
                pm = _ensure_config_dict(json.load(f), {})
                sales_framework = pm.get("sales_framework", "")
                tactics_enforced = _mutable_config_list(pm, "tactics_enforced")
                constraints = _mutable_config_list(pm, "constraints")
    except Exception as e:
        print(f"Error loading config: {e}")
        error_message = f"Failed to load configurations: {e}"

    openai_api_key = os.getenv("OPENAI_API_KEY", "")
    use_mock_vision = _use_mock_vision()

    query = select(Interaction).order_by(Interaction.timestamp.desc()).limit(10)
    result = await db.execute(query)
    interactions = result.scalars().all()

    # Generate Chart Data
    import datetime
    today = datetime.datetime.now(datetime.UTC).date()
    dates = [(today - datetime.timedelta(days=i)) for i in range(7)]
    dates.reverse() # past to present

    chart_labels = [d.strftime("%Y-%m-%d") for d in dates]
    chart_data = []

    for d in dates:
        count_query = select(func.count()).select_from(Interaction).where(func.date(Interaction.timestamp) == str(d))
        count_result = await db.execute(count_query)
        count = count_result.scalar()
        chart_data.append(count)

    # Generate Framework Effectiveness Data
    framework_query = select(
        Interaction.sales_framework,
        func.count(Interaction.id).label("total"),
        func.sum(func.cast(Interaction.is_lead, Integer)).label("leads")
    ).group_by(Interaction.sales_framework)

    framework_result = await db.execute(framework_query)
    framework_metrics = framework_result.all()

    framework_labels = [row.sales_framework for row in framework_metrics]
    framework_totals = [row.total for row in framework_metrics]
    framework_leads = [row.leads or 0 for row in framework_metrics] # sum returns None if empty

    # Fetch real-time A/B Bandit statistics
    bandit_stats = await bandit_engine.get_framework_performance(db)

    return templates.TemplateResponse(request=request, name="index.html", context={
        "chart_labels": chart_labels,
        "chart_data": chart_data,
        "framework_labels": framework_labels,
        "framework_totals": framework_totals,
        "framework_leads": framework_leads,
        "store_name": store_name,
        "items": items,
        "promotions": promotions,
        "sales_framework": sales_framework,
        "tactics_enforced": tactics_enforced,
        "constraints": constraints,
        "openai_api_key": openai_api_key,
        "use_mock_vision": use_mock_vision,
        "camera_index": _camera_index(),
        "simulated_response": simulated_response,
        "interactions": interactions,
        "bandit_stats": bandit_stats,
        "bandit_config": {
            "epsilon": bandit_engine.epsilon,
            "decay_rate": bandit_engine.decay_rate,
            "min_epsilon": bandit_engine.min_epsilon,
            "default_method": bandit_engine.default_method,
            "contextual_weighting": bandit_engine.contextual_weighting
        },
        "webhook_config": webhook_manager.config,
        "error_message": error_message
    })

from fastapi.responses import RedirectResponse

@app.post("/update_system_config")
async def update_system_config(request: Request, openai_api_key: str = Form(""), use_mock_vision: str = Form("True"), camera_index: Optional[str] = Form(None), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    os.environ["OPENAI_API_KEY"] = openai_api_key
    os.environ["USE_MOCK_VISION"] = use_mock_vision
    # The form's camera field was ignored and the save below rewrote
    # system_config.json with only two keys, so a configured
    # CAMERA_INDEX was silently dropped on every settings save.
    effective_camera_index = _camera_index() if camera_index is None else str(camera_index)
    os.environ["CAMERA_INDEX"] = effective_camera_index

    # Save system configs to a shared file so the Kiosk container can read them
    try:
        sys_config_path = get_config_path("system_config.json")
        sys_config = {
            "OPENAI_API_KEY": openai_api_key,
            "USE_MOCK_VISION": use_mock_vision,
            "CAMERA_INDEX": effective_camera_index
        }
        with open(sys_config_path, "w") as f:
            json.dump(sys_config, f, indent=2)
    except Exception as e:
        print(f"Error saving system config: {e}")
        return await read_root(request, error_message=f"Error saving system config: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/update_settings")
async def update_settings(request: Request, store_name: str = Form(...), sales_framework: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        inv_path = get_config_path("inventory.json")
        inv = {"store_name": store_name, "items": []}
        if os.path.exists(inv_path):
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), inv)
        inv["store_name"] = store_name
        with open(inv_path, "w") as f:
            json.dump(inv, f, indent=2)

        pm_path = get_config_path("prompt_modifiers.json")
        pm = {"sales_framework": sales_framework, "tactics_enforced": [], "constraints": []}
        if os.path.exists(pm_path):
            with open(pm_path, "r") as f:
                pm = _ensure_config_dict(json.load(f), pm)
        pm["sales_framework"] = sales_framework
        with open(pm_path, "w") as f:
            json.dump(pm, f, indent=2)

    except Exception as e:
        print(f"Error saving settings: {e}")
        return await read_root(request, error_message=f"Error saving settings: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/delete_item")
async def delete_item(request: Request, product_name: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        inv_path = get_config_path("inventory.json")
        if os.path.exists(inv_path):
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), {"store_name": "", "items": []})

            items = _mutable_config_list(inv, "items")
            inv["items"] = [
                item for item in items
                if not (isinstance(item, dict) and item.get("product_name") == product_name)
            ]

            with open(inv_path, "w") as f:
                json.dump(inv, f, indent=2)
    except Exception as e:
        print(f"Error deleting item: {e}")
        return await read_root(request, error_message=f"Error deleting item: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/add_item")
async def add_item(request: Request, product_name: str = Form(...), price_usd: float = Form(...), usps: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        inv_path = get_config_path("inventory.json")
        inv = {"store_name": "", "items": []}
        if os.path.exists(inv_path):
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), inv)

        new_item = {
            "product_name": product_name,
            "price_usd": _validated_price(price_usd, "price_usd"),
            "unique_selling_points": [usp.strip() for usp in usps.split(",") if usp.strip()]
        }
        _mutable_config_list(inv, "items").append(new_item)

        with open(inv_path, "w") as f:
            json.dump(inv, f, indent=2)
    except Exception as e:
        print(f"Error adding item: {e}")
        return await read_root(request, error_message=f"Error adding item: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/add_promotion")
async def add_promotion(
    request: Request,
    rule_name: str = Form(...),
    discount_percent: float = Form(...),
    trigger_type: str = Form(...),
    threshold: str = Form(""),
    description: str = Form(""),
    db: AsyncSession = Depends(get_db),
    username: str = Depends(get_current_username)
):
    """Adds a dynamic promotional discount rule to inventory configuration."""
    try:
        inv_path = get_config_path("inventory.json")
        inv = {"store_name": "", "items": [], "promotions": []}
        if os.path.exists(inv_path):
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), inv)

        promotions = _mutable_config_list(inv, "promotions")

        new_promo = {
            "rule_name": rule_name.strip(),
            "discount_percent": _validated_price(discount_percent, "discount_percent", maximum=100.0),
            "trigger_type": trigger_type.strip(),
            "threshold": threshold.strip(),
            "description": description.strip()
        }
        promotions.append(new_promo)

        with open(inv_path, "w") as f:
            json.dump(inv, f, indent=2)
    except Exception as e:
        print(f"Error adding promotion: {e}")
        return await read_root(request, error_message=f"Error adding promotion: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/delete_promotion/{promo_index}")
async def delete_promotion(
    request: Request,
    promo_index: int,
    db: AsyncSession = Depends(get_db),
    username: str = Depends(get_current_username)
):
    """Deletes an active promotional rule by its index."""
    try:
        inv_path = get_config_path("inventory.json")
        if os.path.exists(inv_path):
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), {"store_name": "", "items": []})

            promotions = inv.get("promotions")
            if isinstance(promotions, list) and 0 <= promo_index < len(promotions):
                promotions.pop(promo_index)

            with open(inv_path, "w") as f:
                json.dump(inv, f, indent=2)
    except Exception as e:
        print(f"Error deleting promotion: {e}")
        return await read_root(request, error_message=f"Error deleting promotion: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/delete_tactic")
async def delete_tactic(request: Request, tactic: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        pm_path = get_config_path("prompt_modifiers.json")
        if os.path.exists(pm_path):
            with open(pm_path, "r") as f:
                pm = _ensure_config_dict(json.load(f), {"sales_framework": "", "tactics_enforced": [], "constraints": []})

            if "tactics_enforced" in pm:
                tactics = _mutable_config_list(pm, "tactics_enforced")
                pm["tactics_enforced"] = [t for t in tactics if t != tactic]

            with open(pm_path, "w") as f:
                json.dump(pm, f, indent=2)
    except Exception as e:
        print(f"Error deleting tactic: {e}")
        return await read_root(request, error_message=f"Error deleting tactic: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/add_tactic")
async def add_tactic(request: Request, tactic: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        pm_path = get_config_path("prompt_modifiers.json")
        pm = {"sales_framework": "", "tactics_enforced": [], "constraints": []}
        if os.path.exists(pm_path):
            with open(pm_path, "r") as f:
                pm = _ensure_config_dict(json.load(f), pm)

        tactics = _mutable_config_list(pm, "tactics_enforced")
        if tactic.strip() not in tactics:
            tactics.append(tactic.strip())

        with open(pm_path, "w") as f:
            json.dump(pm, f, indent=2)
    except Exception as e:
        print(f"Error adding tactic: {e}")
        return await read_root(request, error_message=f"Error adding tactic: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/delete_constraint")
async def delete_constraint(request: Request, constraint: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        pm_path = get_config_path("prompt_modifiers.json")
        if os.path.exists(pm_path):
            with open(pm_path, "r") as f:
                pm = _ensure_config_dict(json.load(f), {"sales_framework": "", "tactics_enforced": [], "constraints": []})

            if "constraints" in pm:
                constraints = _mutable_config_list(pm, "constraints")
                pm["constraints"] = [c for c in constraints if c != constraint]

            with open(pm_path, "w") as f:
                json.dump(pm, f, indent=2)
    except Exception as e:
        print(f"Error deleting constraint: {e}")
        return await read_root(request, error_message=f"Error deleting constraint: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/add_constraint")
async def add_constraint(request: Request, constraint: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        pm_path = get_config_path("prompt_modifiers.json")
        pm = {"sales_framework": "", "tactics_enforced": [], "constraints": []}
        if os.path.exists(pm_path):
            with open(pm_path, "r") as f:
                pm = _ensure_config_dict(json.load(f), pm)

        constraints = _mutable_config_list(pm, "constraints")
        if constraint.strip() not in constraints:
            constraints.append(constraint.strip())

        with open(pm_path, "w") as f:
            json.dump(pm, f, indent=2)
    except Exception as e:
        print(f"Error adding constraint: {e}")
        return await read_root(request, error_message=f"Error adding constraint: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/mark_lead/{interaction_id}")
async def mark_lead(request: Request, interaction_id: int, is_lead: bool = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        result = await db.execute(select(Interaction).filter(Interaction.id == interaction_id))
        interaction = result.scalars().first()
        if interaction:
            interaction.is_lead = is_lead
            await db.commit()
            if is_lead:
                await webhook_manager.dispatch_event("LEAD_QUALIFIED", {
                    "id": interaction.id,
                    "timestamp": interaction.timestamp.strftime('%Y-%m-%d %H:%M') if interaction.timestamp else "",
                    "attributes": interaction.attributes,
                    "response": interaction.response,
                    "sales_framework": interaction.sales_framework,
                    "follow_up_notes": interaction.follow_up_notes,
                    "feedback_score": interaction.feedback_score
                })
    except Exception as e:
        print(f"Error marking lead: {e}")
        return await read_root(request, error_message=f"Error marking lead: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/update_follow_up/{interaction_id}")
async def update_follow_up(request: Request, interaction_id: int, follow_up_notes: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        result = await db.execute(select(Interaction).filter(Interaction.id == interaction_id))
        interaction = result.scalars().first()
        if interaction:
            interaction.follow_up_notes = follow_up_notes
            await db.commit()
    except Exception as e:
        print(f"Error updating follow up notes: {e}")
        return await read_root(request, error_message=f"Error updating follow up notes: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/submit_feedback/{interaction_id}")
async def submit_feedback(request: Request, interaction_id: int, feedback_score: int = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        result = await db.execute(select(Interaction).filter(Interaction.id == interaction_id))
        interaction = result.scalars().first()
        if interaction:
            interaction.feedback_score = feedback_score
            await db.commit()
    except Exception as e:
        print(f"Error updating feedback score: {e}")
        return await read_root(request, error_message=f"Error updating feedback score: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@app.websocket("/ws/events")
async def websocket_events_endpoint(websocket: WebSocket):
    """Real-time event stream for connected dashboard sessions."""
    await ws_manager.connect(websocket)
    try:
        while True:
            # Keep connection alive; accept client pings/messages
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)


@app.post("/simulate_detection")
async def simulate_detection(
    request: Request,
    attributes: str = Form(...),
    system_prompt_override: str = Form(""),
    temperature: float = Form(0.8),
    proximity: str = Form("1.0m (close)"),
    distance_m: float = Form(1.0),
    dwell_time_s: float = Form(1.8),
    framework_selection: str = Form("auto"),
    db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)
):
    from src.llm_client import process_vlm_stream

    # Dynamically resolve framework and bandit performance metrics for simulation prompt synthesis
    effective_framework = None
    bandit_insights = None
    try:
        framework_stats = await bandit_engine.get_framework_performance(db)
        if framework_selection == "auto":
            from src.llm_client import derive_customer_persona
            sim_persona = derive_customer_persona({"attributes": [a.strip() for a in attributes.split(",")], "dwell_time_s": dwell_time_s})
            chosen_fw, _ = await bandit_engine.allocate_next_framework(
                db,
                dwell_time=dwell_time_s,
                distance_m=distance_m,
                persona=sim_persona.get("persona")
            )
            effective_framework = chosen_fw
        elif framework_selection.strip():
            effective_framework = framework_selection.strip()

        fw_target = effective_framework or "Pattern Interrupt Cold-Open"
        bandit_insights = _bandit_insights_for_framework(framework_stats, fw_target)
    except Exception as e:
        print(f"Error extracting bandit performance metrics: {e}")
        if framework_selection.strip() and framework_selection != "auto":
            effective_framework = framework_selection.strip()

    attrs_list = [attr.strip() for attr in attributes.split(",")]
    mock_packet = {
        "id": 999,
        "proximity": proximity.strip(),
        "distance_m": distance_m,
        "dwell_time_s": dwell_time_s,
        "attributes": attrs_list,
        "sales_framework": effective_framework,
        "bandit_insights": bandit_insights,
        "frame_data": "",
        "system_prompt_override": system_prompt_override.strip(),
        "temperature": temperature
    }

    try:
        # We call it without redis for the simulation endpoint
        response = await process_vlm_stream(json.dumps(mock_packet), None)
        return await read_root(request, simulated_response=response, db=db)
    except Exception as e:
        print(f"Error during simulation: {e}")
        return await read_root(request, error_message=f"Error during simulation: {e}", db=db)


@app.get("/api/status")
async def get_server_status(username: str = Depends(get_current_username)):
    """Returns the operational status of the Hub, database, and system configs."""
    use_mock_vision = _use_mock_vision()
    openai_key = os.getenv("OPENAI_API_KEY", "")
    camera_index = _camera_index()

    sys_config_path = get_config_path("system_config.json")
    if os.path.exists(sys_config_path):
        try:
            with open(sys_config_path, "r") as f:
                cfg = _ensure_config_dict(json.load(f), {})
                openai_key = cfg.get("OPENAI_API_KEY", openai_key)
        except Exception:
            pass

    inv_path = get_config_path("inventory.json")
    item_count = 0
    promotions_count = 0
    if os.path.exists(inv_path):
        try:
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), {})
                item_count = len(_mutable_config_list(inv, "items"))
                promotions_count = len(_mutable_config_list(inv, "promotions"))
        except Exception:
            pass

    version = "0.8.0"
    for v_path in ["VERSION.md", "../VERSION.md"]:
        if os.path.exists(v_path):
            try:
                with open(v_path, "r") as vf:
                    version = vf.read().strip()
                break
            except Exception:
                pass

    return {
        "status": "healthy",
        "service": "Project Sirens Hub",
        "version": version,
        "mock_vision": _mock_vision_enabled(use_mock_vision),
        "camera_index": str(camera_index),
        "has_openai_key": bool(openai_key),
        "inventory_item_count": item_count,
        "active_promotions_count": promotions_count
    }


@app.get("/api/ab/allocations")
async def get_ab_allocations(db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    """Returns the multi-armed bandit framework performance, empirical win rates, confidence intervals, and Bayesian priors."""
    stats = await bandit_engine.get_framework_performance(db)
    return {
        "status": "success",
        "allocations": stats,
        "config": {
            "epsilon": bandit_engine.epsilon,
            "decay_rate": bandit_engine.decay_rate,
            "min_epsilon": bandit_engine.min_epsilon,
            "default_method": bandit_engine.default_method,
            "contextual_weighting": bandit_engine.contextual_weighting
        }
    }


@app.post("/api/ab/select_framework")
async def select_ab_framework(
    method: Optional[str] = None,
    dwell_time_s: Optional[float] = None,
    distance_m: Optional[float] = None,
    persona: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    username: str = Depends(get_current_username)
):
    """Dynamically samples the optimal sales framework for an incoming customer interaction, supporting vision context and persona."""
    chosen_framework, stats = await bandit_engine.allocate_next_framework(
        db,
        method=method,
        dwell_time=dwell_time_s,
        distance_m=distance_m,
        persona=persona
    )
    chosen_stats = stats.get(chosen_framework, {})
    return {
        "status": "success",
        "selected_framework": chosen_framework,
        "method": method or bandit_engine.default_method,
        "conversion_rate": chosen_stats.get("conversion_rate", 0.0),
        "context_affinity": chosen_stats.get("context_affinity", 1.0)
    }


class BanditConfigPayload(BaseModel):
    epsilon: Optional[float] = None
    decay_rate: Optional[float] = None
    min_epsilon: Optional[float] = None
    default_method: Optional[str] = None
    contextual_weighting: Optional[bool] = None


@app.post("/api/ab/config")
async def configure_ab_bandit(
    payload: BanditConfigPayload,
    username: str = Depends(get_current_username)
):
    """Dynamically reconfigures multi-armed bandit algorithmic parameters."""
    if payload.epsilon is not None:
        bandit_engine.epsilon = _clamp_bandit_param(payload.epsilon, 0.0, 1.0, bandit_engine.epsilon)
    if payload.decay_rate is not None:
        bandit_engine.decay_rate = _clamp_bandit_param(payload.decay_rate, 0.5, 1.0, bandit_engine.decay_rate)
    if payload.min_epsilon is not None:
        bandit_engine.min_epsilon = _clamp_bandit_param(payload.min_epsilon, 0.0, 1.0, bandit_engine.min_epsilon)
    if payload.default_method is not None:
        if payload.default_method in ["thompson", "epsilon_greedy", "ucb1"]:
            bandit_engine.default_method = payload.default_method
    if payload.contextual_weighting is not None:
        bandit_engine.contextual_weighting = bool(payload.contextual_weighting)

    return {
        "status": "success",
        "config": {
            "epsilon": bandit_engine.epsilon,
            "decay_rate": bandit_engine.decay_rate,
            "min_epsilon": bandit_engine.min_epsilon,
            "default_method": bandit_engine.default_method,
            "contextual_weighting": bandit_engine.contextual_weighting
        }
    }


@app.post("/api/ab/reset")
async def reset_ab_bandit(
    epsilon: Optional[float] = None,
    username: str = Depends(get_current_username)
):
    """Resets the bandit exploration state and parameters to initial defaults."""
    bandit_engine.reset_parameters(epsilon=epsilon)
    return {
        "status": "success",
        "message": "Multi-Armed Bandit parameters and prior overrides reset successfully",
        "config": {
            "epsilon": bandit_engine.epsilon,
            "decay_rate": bandit_engine.decay_rate,
            "min_epsilon": bandit_engine.min_epsilon,
            "default_method": bandit_engine.default_method
        }
    }


@app.post("/update_ab_config")
async def update_ab_config_form(
    request: Request,
    epsilon: float = Form(0.20),
    decay_rate: float = Form(0.99),
    min_epsilon: float = Form(0.05),
    default_method: str = Form("thompson"),
    contextual_weighting: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
    username: str = Depends(get_current_username)
):
    """UI form endpoint to update bandit algorithm hyperparameters."""
    bandit_engine.epsilon = _clamp_bandit_param(epsilon, 0.0, 1.0, bandit_engine.epsilon)
    bandit_engine.decay_rate = _clamp_bandit_param(decay_rate, 0.5, 1.0, bandit_engine.decay_rate)
    bandit_engine.min_epsilon = _clamp_bandit_param(min_epsilon, 0.0, 1.0, bandit_engine.min_epsilon)
    bandit_engine.contextual_weighting = (contextual_weighting == "on" or contextual_weighting == "true")
    if default_method in ["thompson", "epsilon_greedy", "ucb1"]:
        bandit_engine.default_method = default_method
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/reset_ab_bandit")
async def reset_ab_bandit_form(
    request: Request,
    db: AsyncSession = Depends(get_db),
    username: str = Depends(get_current_username)
):
    """UI form endpoint to reset bandit parameters."""
    bandit_engine.reset_parameters()
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/api/leads/export")
async def export_leads_csv(all: bool = False, db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    """Exports CRM interactions as a downloadable CSV. Defaults to qualified leads only."""
    query = select(Interaction)
    if not all:
        query = query.filter(Interaction.is_lead == True)
    query = query.order_by(Interaction.id.desc())

    result = await db.execute(query)
    interactions = result.scalars().all()

    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)
    writer.writerow([
        "id",
        "timestamp",
        "attributes",
        "response",
        "sales_framework",
        "is_lead",
        "follow_up_notes",
        "tts_latency_ms",
        "feedback_score"
    ])

    for item in interactions:
        writer.writerow([
            item.id,
            item.timestamp.isoformat() if item.timestamp else "",
            item.attributes or "",
            item.response or "",
            item.sales_framework or "",
            item.is_lead,
            item.follow_up_notes or "",
            item.tts_latency_ms or 0,
            item.feedback_score or 0
        ])

    csv_data = output.getvalue()
    filename = "crm_all_interactions.csv" if all else "crm_leads.csv"
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@app.get("/api/analytics/summary")
async def get_analytics_summary(db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    """Aggregates CRM conversion metrics, lead velocity, and average latency stats."""
    total_result = await db.execute(select(func.count(Interaction.id)))
    total_interactions = total_result.scalar() or 0

    lead_result = await db.execute(select(func.count(Interaction.id)).filter(Interaction.is_lead == True))
    total_leads = lead_result.scalar() or 0

    latency_result = await db.execute(select(func.avg(Interaction.tts_latency_ms)))
    avg_latency = latency_result.scalar() or 0.0

    feedback_result = await db.execute(select(func.avg(Interaction.feedback_score)).filter(Interaction.feedback_score > 0))
    avg_feedback = feedback_result.scalar() or 0.0

    conversion_rate = round((total_leads / total_interactions * 100), 2) if total_interactions > 0 else 0.0

    return {
        "status": "success",
        "total_interactions": total_interactions,
        "total_leads": total_leads,
        "conversion_rate_percent": conversion_rate,
        "avg_tts_latency_ms": round(float(avg_latency), 1),
        "avg_feedback_score": round(float(avg_feedback), 2)
    }


class WebhookConfigUpdate(BaseModel):
    enabled: bool
    url: str
    secret: Optional[str] = ""
    events: Optional[List[str]] = ["NEW_INTERACTION", "LEAD_QUALIFIED"]
    timeout_seconds: Optional[float] = 5.0


@app.get("/api/webhooks/config")
async def get_webhook_config(username: str = Depends(get_current_username)):
    """Returns the current outbound webhook configuration."""
    return {"status": "success", "config": webhook_manager.config}


@app.post("/api/webhooks/config")
async def update_webhook_config(config_in: WebhookConfigUpdate, username: str = Depends(get_current_username)):
    """Updates outbound webhook settings and persists them to config/webhooks.json."""
    webhook_manager.save_config({
        "enabled": config_in.enabled,
        "url": config_in.url,
        "secret": config_in.secret or "",
        "events": config_in.events or ["NEW_INTERACTION", "LEAD_QUALIFIED"],
        # Not ``or 5.0``: nan is truthy and would slip through. The
        # manager normalizes non-finite/negative timeouts to 5.0 on save.
        "timeout_seconds": config_in.timeout_seconds if config_in.timeout_seconds is not None else 5.0
    })
    return {"status": "success", "config": webhook_manager.config}


@app.post("/api/webhooks/test")
async def test_webhook_dispatch(username: str = Depends(get_current_username)):
    """Dispatches a test mock payload to the configured webhook endpoint."""
    if not webhook_manager.config.get("url"):
        raise HTTPException(status_code=400, detail="Webhook URL is not configured.")

    test_payload = {
        "event": "TEST_PING",
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
        "data": {
            "message": "Project Sirens test webhook dispatch",
            "version": "1.5.0",
            "hub_status": "operational"
        }
    }
    success = await webhook_manager._send_http_request(test_payload)
    if not success:
        raise HTTPException(status_code=502, detail="Webhook test delivery failed or timed out.")
    return {"status": "success", "message": "Test webhook payload delivered successfully."}


@app.post("/update_webhooks")
async def update_webhooks_form(
    request: Request,
    enabled: Optional[str] = Form(None),
    url: str = Form(""),
    secret: str = Form(""),
    event_new_interaction: Optional[str] = Form(None),
    event_lead_qualified: Optional[str] = Form(None),
    timeout_seconds: float = Form(5.0),
    db: AsyncSession = Depends(get_db),
    username: str = Depends(get_current_username)
):
    """Handles HTML form submission for updating webhook integration settings."""
    try:
        events = []
        if event_new_interaction:
            events.append("NEW_INTERACTION")
        if event_lead_qualified:
            events.append("LEAD_QUALIFIED")

        webhook_manager.save_config({
            "enabled": enabled is not None,
            "url": url.strip(),
            "secret": secret.strip(),
            "events": events,
            "timeout_seconds": float(timeout_seconds)
        })
    except Exception as e:
        print(f"Error updating webhook configuration: {e}")
        return await read_root(request, error_message=f"Error updating webhooks: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/api/server/shutdown")
async def shutdown_server(username: str = Depends(get_current_username)):
    """Gracefully terminates the Hub server process."""
    def _delayed_exit():
        import time
        time.sleep(0.5)
        os.kill(os.getpid(), signal.SIGTERM)

    import threading
    threading.Thread(target=_delayed_exit, daemon=True).start()
    return JSONResponse(status_code=200, content={"status": "shutting_down", "message": "Hub server is shutting down gracefully."})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
