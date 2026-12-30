import sys
import os
import json
import base64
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

def _secrets_match(provided, expected) -> bool:
    """Timing-safe credential match that tolerates non-ASCII text.

    ``secrets.compare_digest`` raises ``TypeError`` when either string
    holds non-ASCII characters, so a login attempt with such a username
    or password (or an admin credential configured with one) raised out
    of the auth check as a 500 instead of a clean 401, and out of the
    WebSocket handshake instead of the 4401 close. Comparing the UTF-8
    encodings keeps the timing-safe equality for any text; non-string
    values never match.
    """
    if not isinstance(provided, str) or not isinstance(expected, str):
        return False
    return secrets.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    )

def get_current_username(credentials: HTTPBasicCredentials = Depends(security)):
    correct_username = _secrets_match(credentials.username, os.getenv("ADMIN_USER", "admin"))
    correct_password = _secrets_match(credentials.password, os.getenv("ADMIN_PASS", "password"))
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username

def _websocket_authorized(websocket: WebSocket) -> bool:
    """True only when the WS handshake carries the dashboard Basic credentials.

    Every HTTP route requires ``get_current_username``, but the
    WebSocket route cannot use that dependency, and it used to accept
    any client: anyone who could reach the hub received the live CRM
    feed (attributes, pitches, lead flags, follow-up notes) with no
    credentials at all. Browsers send the cached Basic credentials
    for the origin on the handshake, and the test client sends its
    configured header, so the authorized dashboard flow is unchanged.
    Malformed headers (bad scheme, bad base64, non-UTF-8, no colon)
    count as unauthorized rather than raising out of the handshake.
    """
    auth = websocket.headers.get("authorization", "")
    if not isinstance(auth, str):
        return False
    scheme, _, encoded = auth.partition(" ")
    if scheme.lower() != "basic" or not encoded.strip():
        return False
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except Exception:
        return False
    username, sep, password = decoded.partition(":")
    if not sep:
        return False
    correct_username = _secrets_match(username, os.getenv("ADMIN_USER", "admin"))
    correct_password = _secrets_match(password, os.getenv("ADMIN_PASS", "password"))
    return bool(correct_username and correct_password)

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

def _framework_selection_mode(value):
    """Simulation framework selection: "auto", an explicit name, or "".

    The dashboard select sends exactly ``auto`` or a framework name, but
    a direct POST can pad or capitalize the sentinel (``" auto "``,
    ``"AUTO"``). Comparing the raw value against ``"auto"`` then treated
    the sentinel as an explicit framework literally named ``auto``: the
    bandit never allocated, and the LLM prompt was told the primary
    framework is ``auto``. Only the stripped, case-insensitive sentinel
    means auto; explicit framework names keep their case.
    """
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    return "auto" if text.lower() == "auto" else text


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


def _validated_feedback_score(value):
    """Feedback score as an int on the 1-5 staff rating scale.

    The dashboard buttons submit only 1 (poor) or 5 (effective), and
    ``/api/analytics/summary`` averages scores ``> 0`` as a 1-5 rating,
    but ``submit_feedback`` stored any posted integer: a direct POST of
    999 (or a negative) skewed that average and the CSV export far off
    the scale the staff believe they are reading. Junk raises
    ValueError, which the handler surfaces as the dashboard error page
    before any row is touched. Bools count as junk, not as 1.
    """
    if isinstance(value, bool) or value is None:
        raise ValueError("feedback_score must be an integer between 1 and 5.")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError("feedback_score must be an integer between 1 and 5.")
        result = int(value)
    elif isinstance(value, str):
        try:
            result = int(value.strip())
        except ValueError:
            raise ValueError("feedback_score must be an integer between 1 and 5.") from None
    else:
        raise ValueError("feedback_score must be an integer between 1 and 5.")
    if not 1 <= result <= 5:
        raise ValueError("feedback_score must be an integer between 1 and 5.")
    return result


def _coerced_tts_latency_ms(value):
    """TTS latency as a non-negative int ms that fits the SQLite column.

    ``POST /api/log_interaction`` stored the posted integer verbatim, so
    a negative latency skewed ``/api/analytics/summary`` below zero and
    an integer past the SQLite INTEGER range raised on commit, turning
    an otherwise valid interaction into a 500 with the row rolled back.
    Mirrors ``src/llm_client._parse_tts_latency_ms`` (negative clamps to
    0, bools/junk count as 0); the upper clamp is the SQLite INTEGER max
    so the bind itself can never overflow.
    """
    if isinstance(value, bool) or value is None:
        return 0
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            result = int(float(value))
        except (TypeError, ValueError, OverflowError):
            return 0
    return min(max(0, result), 9223372036854775807)


def get_config_path(filename):
    if os.path.exists(f"config/{filename}"):
        return f"config/{filename}"
    elif os.path.exists(f"../config/{filename}"):
        return f"../config/{filename}"
    # Neither location has the file yet (e.g. system_config.json on a
    # fresh checkout). The hub always runs from the project root
    # (scripts/run_hub.sh, tray ServerManager cwd), so a new file must
    # be created under config/ here -- returning the parent path made
    # the first settings save write (or fail) outside the project.
    return f"config/{filename}"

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

def _display_number(value, default=0.0):
    """Display number as a finite float; malformed or non-finite uses default.

    Mirrors the retired ``src/dashboard._dashboard_price`` (archived
    in archive/legacy/, Dec 29, 2026): a hand-edited inventory
    can hold ``nan``/``inf`` (Python's ``json`` accepts bare
    ``NaN``/``Infinity``), which the template rendered verbatim as
    ``$nan``/``nan% OFF``. Bools and junk degrade to the default.
    """
    if isinstance(value, bool) or value is None:
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _display_text(value, default=""):
    """Display text as a string; containers and non-finite numbers use default."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(value) if math.isfinite(value) else default
    return default


def _display_usps(value):
    """Selling points as a list of strings; a lone string is one point.

    The template iterates this field, so a hand-edited string value
    rendered one bullet per character. Mirrors
    ``src/pos_client._item_usps``.
    """
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v is not None and str(v).strip()]
    return []


def _display_text_list(value):
    """Prompt text entries safe for the dashboard template.

    ``read_root`` passed tactics/constraints from the hand-editable
    ``config/prompt_modifiers.json`` straight to the template, so a list
    holding a dict/None/non-finite number rendered as its repr (and the
    delete form then submitted that repr, which never matched the stored
    entry). Mirrors ``src/llm_client._prompt_list``: a lone string is one
    entry, plain numbers keep their text form, and containers, bools,
    None, and non-finite numbers are dropped. The stored config is not
    mutated.
    """
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [
            text
            for entry in value
            if (text := _display_text(entry, "")) and text.strip()
        ]
    return []


def _matches_displayed_entry(stored, submitted):
    """True when a stored entry's displayed text equals the submitted text.

    Delete forms submit the text the dashboard rendered (_display_text_list),
    so a stored number like 42 must match the submitted "42"; entries with
    no display text (containers, bools, non-finite numbers) render no
    delete button and never match.
    """
    text = _display_text(stored, "")
    return bool(text) and text == submitted


def _display_items(items):
    """Inventory items safe for the dashboard template.

    Non-dict entries are dropped, prices are finite floats, and
    selling points are always a list, so malformed config entries
    degrade instead of rendering ``$nan`` or per-character bullets.
    The stored config is not mutated.
    """
    if not isinstance(items, (list, tuple)):
        return []
    display = []
    for item in items:
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        entry["product_name"] = _display_text(item.get("product_name"), "Unknown") or "Unknown"
        entry["price_usd"] = _display_number(item.get("price_usd"), 0.0)
        entry["unique_selling_points"] = _display_usps(item.get("unique_selling_points", []))
        display.append(entry)
    return display


def _display_promotions(promotions):
    """Promotion rules safe for the dashboard template.

    Non-dict entries are dropped and the discount is a finite percent
    in [0, 100], mirroring ``src/llm_client._promo_discount_percent``,
    so the template never renders ``nan% OFF``. Each entry keeps its
    ``_stored_index``: dropping a malformed entry shifts the display
    positions, so the delete form must target the stored position,
    not the display position, or it removes the wrong promotion.
    """
    if not isinstance(promotions, (list, tuple)):
        return []
    display = []
    for stored_index, promo in enumerate(promotions):
        if not isinstance(promo, dict):
            continue
        entry = dict(promo)
        entry["_stored_index"] = stored_index
        entry["rule_name"] = _display_text(promo.get("rule_name"), "")
        entry["discount_percent"] = min(100.0, max(0.0, _display_number(promo.get("discount_percent"), 0.0)))
        entry["trigger_type"] = _display_text(promo.get("trigger_type"), "")
        entry["threshold"] = _display_text(promo.get("threshold"), "")
        entry["description"] = _display_text(promo.get("description"), "")
        display.append(entry)
    return display


def _display_webhook_config(manager=None):
    """Webhook config safe for the dashboard template and JSON responses.

    Dispatch already coerces a hand-edited ``config/webhooks.json`` via
    ``_webhook_enabled``/``_configured_events``/``_configured_url``/
    ``_configured_secret``/``_timeout_seconds``, but ``read_root`` passed
    the raw config to the template, where ``'NEW_INTERACTION' in
    webhook_config.events`` raises when ``events`` is null or a number
    and a string ``"false"`` renders RELAY: ACTIVE while dispatch stays
    off. Returning the coerced values also keeps a non-finite
    ``timeout_seconds`` from breaking JSON rendering of the config
    endpoints. The stored config is not mutated.
    """
    mgr = webhook_manager if manager is None else manager
    raw = mgr.config if isinstance(getattr(mgr, "config", None), dict) else {}
    display = dict(raw)
    display["enabled"] = mgr._webhook_enabled()
    display["url"] = mgr._configured_url()
    secret = mgr._configured_secret()
    display["secret"] = secret if isinstance(secret, str) else ""
    display["events"] = mgr._configured_events()
    display["timeout_seconds"] = mgr._timeout_seconds()
    return display


def _interaction_timestamp_text(value):
    """Interaction timestamp as display text; unusable values render empty.

    ``mark_lead`` and the CSV export already guard a missing timestamp,
    but ``read_root`` passed the raw ORM row to the template, which
    formatted the raw timestamp value unconditionally. A NULL
    timestamp (hand-edited ``sirens.db``, legacy row) or a string the
    SQLite dialect returns unparsed raised out of rendering and took
    the whole dashboard down for one bad row. Datetimes format as
    before; strings pass through stripped; anything else is empty.
    """
    if isinstance(value, datetime.datetime):
        return value.strftime('%Y-%m-%d %H:%M')
    if isinstance(value, str):
        return value.strip()
    return ""


def _interaction_timestamp_iso(value):
    """Interaction timestamp as ISO text for exports; unusable is empty.

    Mirrors ``_interaction_timestamp_text``: ``mark_lead`` and the CSV
    export guarded only a missing timestamp (``if ... else ""``), so a
    string the SQLite dialect returns unparsed (hand-edited or legacy
    ``sirens.db`` row) raised ``AttributeError`` on ``.strftime`` /
    ``.isoformat`` -- in ``mark_lead`` after the lead was already
    committed, and in the export with no guard at all (500). Datetimes
    keep their previous export format; strings pass through stripped.
    """
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()
    return ""


def _display_interactions(interactions):
    """Interactions safe for the dashboard template.

    Mirrors ``_display_items``/``_display_promotions``: the raw ORM rows
    were rendered directly, so a NULL/non-finite ``tts_latency_ms`` or
    ``feedback_score`` (SQLite type affinity can store a REAL in an
    integer column of a hand-edited DB) raised on the ``> 0`` /
    ``== 1`` template checks, and container text rendered as its repr.
    Numbers degrade via ``_display_number``; text via ``_display_text``.
    The stored rows are not mutated.
    """
    if not isinstance(interactions, (list, tuple)):
        # ORM result sequences and other iterables: consume once.
        try:
            interactions = list(interactions)
        except TypeError:
            return []
    display = []
    for row in interactions:
        display.append({
            "id": row.id if isinstance(getattr(row, "id", None), int) and not isinstance(getattr(row, "id", None), bool) else 0,
            "timestamp_text": _interaction_timestamp_text(getattr(row, "timestamp", None)),
            "attributes": _display_text(getattr(row, "attributes", ""), ""),
            "response": _display_text(getattr(row, "response", ""), ""),
            "sales_framework": _display_text(getattr(row, "sales_framework", ""), "Unknown") or "Unknown",
            "tts_latency_ms": _finite_stored_int(getattr(row, "tts_latency_ms", 0)),
            "is_lead": bool(getattr(row, "is_lead", False)) if not isinstance(getattr(row, "is_lead", False), str) else getattr(row, "is_lead").strip().lower() in ("true", "1", "yes", "on"),
            "follow_up_notes": _display_text(getattr(row, "follow_up_notes", ""), ""),
            "feedback_score": _finite_stored_int(getattr(row, "feedback_score", 0)),
        })
    return display


def _camera_index_text(value):
    """Camera index as text, or None when the value is not a usable index.

    ``CAMERA_INDEX`` arrives as an env string or as the raw
    ``config/system_config.json`` value, so a hand-edited config can hold
    JSON ``true``/``false``, a list, or junk text where the dashboard
    badge, the settings number field, and ``/api/status`` expect a
    non-negative integer. Stringifying those raw rendered ``True`` or
    ``[1]`` as the camera. Only an int, an integral float, or integer
    text counts; bools and everything else count as unset.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value) if value >= 0 else None
    if isinstance(value, float):
        return str(int(value)) if math.isfinite(value) and value.is_integer() and value >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = int(text)
        except ValueError:
            try:
                number = float(text)
            except ValueError:
                return None
            return str(int(number)) if math.isfinite(number) and float(number).is_integer() and number >= 0 else None
        return str(number) if number >= 0 else None
    return None


def _camera_index():
    """Camera index as text: system_config CAMERA_INDEX, else env, else 0.

    The dashboard header and settings form render ``camera_index`` and
    ``/api/status`` reports it, but ``read_root`` never put it in the
    template context, so the live-mode badge showed ``Cam ()`` and the
    settings field was always blank. An unusable file value falls back
    to the env value (mirroring the null fallback), and an unusable env
    value falls back to ``"0"``.
    """
    camera_index = _camera_index_text(os.getenv("CAMERA_INDEX", "0")) or "0"
    sys_config_path = get_config_path("system_config.json")
    if os.path.exists(sys_config_path):
        try:
            with open(sys_config_path, "r") as f:
                cfg = _ensure_config_dict(json.load(f), {})
            cfg_camera = _camera_index_text(cfg.get("CAMERA_INDEX"))
            if cfg_camera is not None:
                camera_index = cfg_camera
        except Exception:
            pass
    return camera_index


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


def _status_api_key(value, fallback):
    """Status API key as text; a non-string config value keeps the fallback.

    Mirrors ``src/llm_client._config_api_key``: a hand-edited
    ``config/system_config.json`` can hold a number, bool, or object where
    the key is expected. Returning that raw made ``/api/status`` report
    ``has_openai_key`` from the truthiness of junk (``123`` reads as a
    configured key) while the LLM path kept the env fallback. String
    values pass through, including empty (which disables the API path).
    """
    return value if isinstance(value, str) else fallback


def _read_existing_system_config(path):
    """Existing system config as a dict; missing/corrupt/non-object is {}."""
    try:
        with open(path, "r") as f:
            data = json.load(f)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _system_config_update_payload(existing, openai_api_key, use_mock_vision, effective_camera_index):
    """System-config payload that preserves keys this form does not own.

    Every other hub writer loads the existing config dict and overwrites
    only its own keys (see ``update_settings``/``add_item``), but this
    save built a fresh three-key dict, so any other key an owner had
    placed in ``config/system_config.json`` was silently deleted on
    every settings save. The existing dict is not mutated.
    """
    payload = dict(existing) if isinstance(existing, dict) else {}
    payload.update({
        "OPENAI_API_KEY": openai_api_key,
        "USE_MOCK_VISION": use_mock_vision,
        "CAMERA_INDEX": effective_camera_index,
    })
    return payload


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
            tts_latency_ms=_coerced_tts_latency_ms(interaction.tts_latency_ms)
        )
        db.add(db_interaction)
        await db.commit()
        await db.refresh(db_interaction)

        # Broadcast event to connected WebSocket dashboards
        event_data = {
            "id": db_interaction.id,
            "timestamp": _interaction_timestamp_text(db_interaction.timestamp),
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
                store_name = _display_text(inv.get("store_name", ""), "")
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
                sales_framework = _display_text(pm.get("sales_framework", ""), "")
                tactics_enforced = _display_text_list(pm.get("tactics_enforced", []))
                constraints = _display_text_list(pm.get("constraints", []))
    except Exception as e:
        print(f"Error loading config: {e}")
        error_message = f"Failed to load configurations: {e}"

    openai_api_key = os.getenv("OPENAI_API_KEY", "")
    use_mock_vision = _use_mock_vision()

    # Interaction history, charts, and bandit stats all read the hub
    # database. The config sections above already degrade to an error
    # banner instead of failing the page, and the retired dashboard
    # (src/dashboard.py, archived in archive/legacy/) guarded its
    # funnel queries the same way; these
    # queries did not, so one database hiccup (locked/corrupt sirens.db,
    # missing table on a fresh checkout) returned 500 for the whole
    # dashboard, settings and promotions included. Degrade to empty
    # history and surface the failure in the banner instead.
    interactions = []
    framework_labels = []
    framework_totals = []
    framework_leads = []
    bandit_stats = {}

    # Generate Chart Data
    import datetime
    today = datetime.datetime.now(datetime.UTC).date()
    dates = [(today - datetime.timedelta(days=i)) for i in range(7)]
    dates.reverse() # past to present

    chart_labels = [d.strftime("%Y-%m-%d") for d in dates]
    chart_data = [0 for _ in dates]

    try:
        query = select(Interaction).order_by(Interaction.timestamp.desc()).limit(10)
        result = await db.execute(query)
        interactions = result.scalars().all()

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
    except Exception as e:
        print(f"Error loading interaction history: {e}")
        try:
            await db.rollback()
        except Exception:
            pass
        interactions = []
        chart_data = [0 for _ in dates]
        framework_labels = []
        framework_totals = []
        framework_leads = []
        bandit_stats = {}
        history_error = f"Failed to load interaction history: {e}"
        error_message = f"{error_message} {history_error}".strip() if error_message else history_error

    return templates.TemplateResponse(request=request, name="index.html", context={
        "chart_labels": chart_labels,
        "chart_data": chart_data,
        "framework_labels": framework_labels,
        "framework_totals": framework_totals,
        "framework_leads": framework_leads,
        "store_name": store_name,
        "items": _display_items(items),
        "promotions": _display_promotions(promotions),
        "sales_framework": sales_framework,
        "tactics_enforced": tactics_enforced,
        "constraints": constraints,
        "openai_api_key": openai_api_key,
        "use_mock_vision": use_mock_vision,
        "camera_index": _camera_index(),
        "simulated_response": simulated_response,
        "interactions": _display_interactions(interactions),
        "bandit_stats": bandit_stats,
        "bandit_config": {
            "epsilon": bandit_engine.epsilon,
            "decay_rate": bandit_engine.decay_rate,
            "min_epsilon": bandit_engine.min_epsilon,
            "default_method": bandit_engine.default_method,
            "contextual_weighting": bandit_engine.contextual_weighting
        },
        "webhook_config": _display_webhook_config(),
        "error_message": error_message
    })

from fastapi.responses import RedirectResponse

@app.post("/update_system_config")
async def update_system_config(request: Request, openai_api_key: str = Form(""), use_mock_vision: str = Form("True"), camera_index: Optional[str] = Form(None), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    # The form's camera field was ignored and the save below rewrote
    # system_config.json with only two keys, so a configured
    # CAMERA_INDEX was silently dropped on every settings save.
    # Normalize through the read-side validator: a blank, junk, or
    # negative form value must not poison the env/file (read-back would
    # then silently show 0); an unusable value preserves the current one.
    effective_camera_index = _camera_index_text(camera_index) or _camera_index()

    # Save system configs to a shared file so the Kiosk container can read them.
    # Serialize before opening the file and apply the env only after a
    # successful write, so a failed save leaves both the file and the
    # running process on the previous config instead of claiming the
    # old values while dispatching on the new ones.
    try:
        sys_config_path = get_config_path("system_config.json")
        sys_config = _system_config_update_payload(
            _read_existing_system_config(sys_config_path),
            openai_api_key,
            use_mock_vision,
            effective_camera_index,
        )
        payload = json.dumps(sys_config, indent=2)
        with open(sys_config_path, "w") as f:
            f.write(payload)
    except Exception as e:
        print(f"Error saving system config: {e}")
        return await read_root(request, error_message=f"Error saving system config: {e}", db=db)

    os.environ["OPENAI_API_KEY"] = openai_api_key
    os.environ["USE_MOCK_VISION"] = use_mock_vision
    os.environ["CAMERA_INDEX"] = effective_camera_index

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/update_settings")
async def update_settings(request: Request, store_name: str = Form(...), sales_framework: str = Form(...), db: AsyncSession = Depends(get_db), username: str = Depends(get_current_username)):
    try:
        # Load and serialize both configs before opening either file:
        # the old order wrote inventory first, so a corrupt
        # prompt_modifiers.json (or a failed second write) left the
        # store name saved while the error page implied nothing was.
        inv_path = get_config_path("inventory.json")
        inv = {"store_name": store_name, "items": []}
        if os.path.exists(inv_path):
            with open(inv_path, "r") as f:
                inv = _ensure_config_dict(json.load(f), inv)
        inv["store_name"] = store_name

        pm_path = get_config_path("prompt_modifiers.json")
        pm = {"sales_framework": sales_framework, "tactics_enforced": [], "constraints": []}
        if os.path.exists(pm_path):
            with open(pm_path, "r") as f:
                pm = _ensure_config_dict(json.load(f), pm)
        pm["sales_framework"] = sales_framework

        inv_payload = json.dumps(inv, indent=2)
        pm_payload = json.dumps(pm, indent=2)
        with open(inv_path, "w") as f:
            f.write(inv_payload)
        with open(pm_path, "w") as f:
            f.write(pm_payload)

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
                if not (
                    isinstance(item, dict)
                    and (_display_text(item.get("product_name"), "Unknown") or "Unknown")
                    == product_name
                )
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
                pm["tactics_enforced"] = [
                    t for t in tactics if not _matches_displayed_entry(t, tactic)
                ]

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
        new_tactic = tactic.strip()
        if new_tactic and not any(
            _matches_displayed_entry(t, new_tactic) for t in tactics
        ):
            tactics.append(new_tactic)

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
                pm["constraints"] = [
                    c for c in constraints if not _matches_displayed_entry(c, constraint)
                ]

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
        new_constraint = constraint.strip()
        if new_constraint and not any(
            _matches_displayed_entry(c, new_constraint) for c in constraints
        ):
            constraints.append(new_constraint)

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
                    "timestamp": _interaction_timestamp_text(interaction.timestamp),
                    "attributes": interaction.attributes,
                    "response": interaction.response,
                    "sales_framework": interaction.sales_framework,
                    "follow_up_notes": interaction.follow_up_notes,
                    "feedback_score": _finite_stored_int(interaction.feedback_score)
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
        score = _validated_feedback_score(feedback_score)
        result = await db.execute(select(Interaction).filter(Interaction.id == interaction_id))
        interaction = result.scalars().first()
        if interaction:
            interaction.feedback_score = score
            await db.commit()
    except Exception as e:
        print(f"Error updating feedback score: {e}")
        return await read_root(request, error_message=f"Error updating feedback score: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@app.websocket("/ws/events")
async def websocket_events_endpoint(websocket: WebSocket):
    """Real-time event stream for connected dashboard sessions."""
    if not _websocket_authorized(websocket):
        await websocket.close(code=4401)
        return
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
    selection_mode = _framework_selection_mode(framework_selection)
    effective_framework = None
    bandit_insights = None
    try:
        framework_stats = await bandit_engine.get_framework_performance(db)
        if selection_mode == "auto":
            from src.llm_client import derive_customer_persona
            sim_persona = derive_customer_persona({"attributes": [a.strip() for a in attributes.split(",")], "dwell_time_s": dwell_time_s})
            chosen_fw, _ = await bandit_engine.allocate_next_framework(
                db,
                dwell_time=dwell_time_s,
                distance_m=distance_m,
                persona=sim_persona.get("persona")
            )
            effective_framework = chosen_fw
        elif selection_mode:
            effective_framework = selection_mode

        fw_target = effective_framework or "Pattern Interrupt Cold-Open"
        bandit_insights = _bandit_insights_for_framework(framework_stats, fw_target)
    except Exception as e:
        print(f"Error extracting bandit performance metrics: {e}")
        if selection_mode and selection_mode != "auto":
            effective_framework = selection_mode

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
                openai_key = _status_api_key(cfg.get("OPENAI_API_KEY", openai_key), openai_key)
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
        "has_openai_key": bool(openai_key.strip()) if isinstance(openai_key, str) else False,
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


def _finite_stored_int(value):
    """Stored numeric cell as a finite int; malformed values count as 0.

    SQLite type affinity can store a REAL (including NaN/Infinity from a
    hand-edited ``sirens.db``) in the integer ``tts_latency_ms`` /
    ``feedback_score`` columns. The dashboard already degrades those via
    ``_display_number``, but the CSV export wrote ``value or 0`` verbatim,
    so staff sums over the export hit ``nan``/``inf`` cells, and the lead
    webhook payload carried the same non-finite value into strict JSON
    serialization, which then failed closed and dropped the dispatch.
    """
    # Keep ints exact: routing a large int through float (via
    # _display_number) rounds it, e.g. the SQLite max came back as
    # max+1 in the CSV export. Only non-int values go through float.
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value
    return int(_display_number(value, 0.0))


def _csv_safe_cell(value):
    """Text cell safe to open in a spreadsheet; formula triggers are quoted.

    Interaction text is visitor/LLM-controlled, and ``csv.writer`` only
    quotes delimiters: a cell starting with ``=``, ``+``, ``-``, ``@``,
    ``|`` or ``%`` (after leading whitespace, which spreadsheets trim)
    is evaluated as a formula/DDE command when staff open the export.
    Prefixing such a cell with a single quote keeps it literal text.
    Non-text values (ids, numbers, bools) pass through unchanged.
    """
    if not isinstance(value, str):
        return value
    stripped = value.lstrip(" \t\r\n")
    if stripped[:1] in ("=", "+", "-", "@", "|", "%"):
        return "'" + value
    return value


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
            _csv_safe_cell(_interaction_timestamp_iso(item.timestamp)),
            _csv_safe_cell(item.attributes or ""),
            _csv_safe_cell(item.response or ""),
            _csv_safe_cell(item.sales_framework or ""),
            item.is_lead,
            _csv_safe_cell(item.follow_up_notes or ""),
            _finite_stored_int(item.tts_latency_ms),
            _finite_stored_int(item.feedback_score)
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
        # SQLite type affinity can store a non-finite REAL in an integer
        # column of a hand-edited sirens.db, so AVG can return inf/nan;
        # float() passed that through and JSON rendered bare Infinity/NaN.
        "avg_tts_latency_ms": round(max(0.0, _display_number(avg_latency, 0.0)), 1),
        "avg_feedback_score": round(_display_number(avg_feedback, 0.0), 2)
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
    return {"status": "success", "config": _display_webhook_config()}


@app.post("/api/webhooks/config")
async def update_webhook_config(config_in: WebhookConfigUpdate, username: str = Depends(get_current_username)):
    """Updates outbound webhook settings and persists them to config/webhooks.json."""
    saved = webhook_manager.save_config({
        "enabled": config_in.enabled,
        "url": config_in.url,
        "secret": config_in.secret or "",
        "events": config_in.events or ["NEW_INTERACTION", "LEAD_QUALIFIED"],
        # Not ``or 5.0``: nan is truthy and would slip through. The
        # manager normalizes non-finite/negative timeouts to 5.0 on save.
        "timeout_seconds": config_in.timeout_seconds if config_in.timeout_seconds is not None else 5.0
    })
    if not saved:
        raise HTTPException(status_code=500, detail="Failed to save webhook configuration.")
    return {"status": "success", "config": _display_webhook_config()}


@app.post("/api/webhooks/test")
async def test_webhook_dispatch(username: str = Depends(get_current_username)):
    """Dispatches a test mock payload to the configured webhook endpoint."""
    if not webhook_manager._configured_url():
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

        saved = webhook_manager.save_config({
            "enabled": enabled is not None,
            "url": url.strip(),
            "secret": secret.strip(),
            "events": events,
            "timeout_seconds": float(timeout_seconds)
        })
        if not saved:
            return await read_root(
                request,
                error_message="Error updating webhooks: failed to save webhook configuration.",
                db=db,
            )
    except Exception as e:
        print(f"Error updating webhook configuration: {e}")
        return await read_root(request, error_message=f"Error updating webhooks: {e}", db=db)

    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/api/server/shutdown")
async def shutdown_server(username: str = Depends(get_current_username)):
    """Gracefully terminates the Hub server process."""
    # Capture os.kill/os.getpid now, while the caller (and tests patching
    # os.kill) is still in scope: resolving them inside the delayed thread
    # would escape any patch and SIGTERM the host/test process for real.
    _kill, _pid, _sig = os.kill, os.getpid(), signal.SIGTERM

    def _delayed_exit():
        import time
        time.sleep(0.5)
        _kill(_pid, _sig)

    import threading
    threading.Thread(target=_delayed_exit, daemon=True).start()
    return JSONResponse(status_code=200, content={"status": "shutting_down", "message": "Hub server is shutting down gracefully."})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
