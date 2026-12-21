from src.logger import get_logger

logger = get_logger(__name__)
import asyncio
from contextlib import closing
import json
import math
import sqlite3
import os
import redis.asyncio as redis
from datetime import datetime

r = redis.Redis(host=os.environ.get("REDIS_HOST", "localhost"), port=6379, db=0)

DB_FILE = "data/analytics.db"

# Vision publishes plain "CUSTOMER_DETECTED" (src/vision.py) while the
# benchmark and hub tests publish "CUSTOMER_DETECTED:<NODE_ID>"; listen
# for both shapes so real detections reach the funnel either way.
FUNNEL_CHANNEL_PATTERNS = (
    "CUSTOMER_DETECTED",
    "CUSTOMER_DETECTED:*",
    "CUSTOMER_REPLY:*",
    "CUSTOMER_CONVERTED:*",
    "CUSTOMER_OBJECTION:*",
)


def _ensure_db_dir():
    parent = os.path.dirname(DB_FILE)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _connect():
    # timeout lets a writer wait for a peer's lock instead of failing
    # immediately with "database is locked" under multi-kiosk load.
    return sqlite3.connect(DB_FILE, timeout=5.0)


def _apply_connection_pragmas(conn):
    # WAL + busy timeout mirror hub/database.py: readers no longer block
    # the single writer and concurrent funnel writers queue briefly
    # instead of raising OperationalError. Applied inside the caller's
    # closing() block so a failing pragma still closes the connection.
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")


def init_db():
    _ensure_db_dir()
    # Close on every path: a failed CREATE/ALTER used to skip conn.close().
    with closing(_connect()) as conn:
        _apply_connection_pragmas(conn)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS funnel (
                session_id INTEGER,
                node_id TEXT,
                timestamp TEXT,
                status TEXT,
                last_message TEXT,
                strategy TEXT,
                PRIMARY KEY (session_id, node_id)
            )
        """)
        # Add strategy and node_id columns if they don't exist (for migration)
        try:
            cursor.execute("ALTER TABLE funnel ADD COLUMN strategy TEXT DEFAULT 'DEFAULT'")
        except sqlite3.OperationalError:
            pass  # Column already exists
        try:
            cursor.execute(
                "ALTER TABLE funnel ADD COLUMN node_id TEXT DEFAULT 'kiosk_default'"
            )
        except sqlite3.OperationalError:
            pass

        conn.commit()


async def _release_pubsub(pubsub) -> None:
    """Unsubscribe and close a pub/sub, ignoring release failures.

    ``process_analytics`` only closed its client on exit; that does
    not return the pub/sub's pooled connection (mirrors
    ``src/llm_client._release_pubsub``, which fixed the same leak in
    the detection listener), so each stopped/restarted funnel loop
    leaked one Redis connection. Release must never raise: a Redis
    hiccup while closing must not fail shutdown, and test fakes or
    older clients without ``aclose`` must still be usable.
    Cancellation is not swallowed (it is not an ``Exception``).
    """
    for method_name in ("unsubscribe", "aclose"):
        method = getattr(pubsub, method_name, None)
        if method is None:
            continue
        try:
            result = method()
            if hasattr(result, "__await__"):
                await result
        except Exception:
            pass


def _parse_event_payload(raw):
    """Decode a Redis payload to a dict, or None when it is not a JSON object."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _channel_name(raw):
    """Channel name as text, or None when it is not valid UTF-8 text.

    Redis clients with ``decode_responses=True`` (and test fakes) deliver
    ``str`` channels and payloads, while the default client delivers
    ``bytes``. Calling ``.decode`` on a ``str`` raised per message, so
    every funnel event was logged as unprocessable and skipped.
    """
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError, TypeError):
        return None


def _coerce_session_id(value):
    """Session id as an int; unusable ids degrade to 0.

    Payload ids arrive as decoded JSON, so a producer can send a numeric
    string, a float, a bool, or a nested object where the funnel expects
    an int. Binding a dict or list into sqlite raised InterfaceError and
    the whole (otherwise valid) funnel event was skipped, and a bool or
    text id silently split one customer across rows. Mirrors the tracker
    id coercion in src/vision.py: bools and junk count as no id.
    """
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else 0
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        try:
            return int(text)
        except ValueError:
            pass
        try:
            number = float(text)
        except ValueError:
            return 0
        return int(number) if number.is_integer() else 0
    return 0


def _detection_session_id(data):
    """Session id from a detection payload: nested metadata wins, else top-level id."""
    metadata = data.get("metadata")
    if isinstance(metadata, dict) and metadata.get("id") is not None:
        return _coerce_session_id(metadata.get("id"))
    return _coerce_session_id(data.get("id", 0))


def _funnel_text(value, default=""):
    """Funnel text as a string; unusable values degrade to default.

    Payload ``text``/``strategy`` arrive as decoded JSON, so a producer
    can send a dict or list where the funnel expects text. Binding those
    into sqlite raised InterfaceError and the whole (otherwise valid)
    funnel event was skipped, mirroring the session-id bug that
    ``_coerce_session_id`` fixed. Plain numbers keep their text form;
    bools, None, non-finite numbers, and containers use the default.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(value) if math.isfinite(value) else default
    return default


def _detection_strategy(data):
    """Strategy from a detection payload; DEFAULT unless metadata is a dict."""
    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        strategy = _funnel_text(metadata.get("strategy", "DEFAULT"), "DEFAULT")
        return strategy if strategy.strip() else "DEFAULT"
    return "DEFAULT"


def update_funnel(session_id, node_id, status, last_message="", strategy=""):
    # Coerce at the sqlite boundary, not only in process_analytics: a
    # direct caller can still pass a container session id (InterfaceError
    # on bind), a container node/status, or an empty node id, mirroring
    # the text coercion below. Valid values pass through unchanged.
    session_id = _coerce_session_id(session_id)
    node_id = _funnel_text(node_id, "kiosk_default") or "kiosk_default"
    status = _funnel_text(status)
    last_message = _funnel_text(last_message)
    strategy = _funnel_text(strategy)
    _ensure_db_dir()
    timestamp = datetime.now().isoformat()
    # Close on every path: a failed INSERT (e.g. funnel table missing)
    # used to skip conn.close() and leak the connection per funnel event.
    with closing(_connect()) as conn:
        _apply_connection_pragmas(conn)
        cursor = conn.cursor()
        if strategy:
            cursor.execute(
                """
                INSERT INTO funnel (session_id, node_id, timestamp, status, last_message, strategy)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, node_id) DO UPDATE SET
                    timestamp=excluded.timestamp,
                    status=excluded.status,
                    last_message=excluded.last_message,
                    strategy=excluded.strategy
            """,
                (session_id, node_id, timestamp, status, last_message, strategy),
            )
        else:
            cursor.execute(
                """
                INSERT INTO funnel (session_id, node_id, timestamp, status, last_message)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id, node_id) DO UPDATE SET
                    timestamp=excluded.timestamp,
                    status=excluded.status,
                    last_message=excluded.last_message
            """,
                (session_id, node_id, timestamp, status, last_message),
            )

        conn.commit()


async def process_analytics():
    r = redis.Redis(host=os.environ.get("REDIS_HOST", "localhost"), port=6379, db=0)
    init_db()
    logger.info(
        "Analytics Microservice listening for funnel events across all nodes..."
    )

    pubsub = None
    try:
        pubsub = r.pubsub()
        # Subscribe to all node events using psubscribe
        await pubsub.psubscribe(*FUNNEL_CHANNEL_PATTERNS)

        async for message in pubsub.listen():
            if message["type"] != "pmessage":
                continue
            try:
                channel = _channel_name(message["channel"])
                if channel is None:
                    logger.info("[Analytics] Skipping malformed funnel channel.")
                    continue
                data = _parse_event_payload(message["data"])
                if data is None:
                    logger.info("[Analytics] Skipping malformed funnel payload.")
                    continue

                # Extract node_id and base channel
                parts = channel.split(":")
                base_channel = parts[0]
                node_id = parts[1] if len(parts) > 1 else "kiosk_default"

                session_id = _coerce_session_id(data.get("id", 0))

                if base_channel == "CUSTOMER_DETECTED":
                    # Detection payloads carry 'id' nested under 'metadata'
                    # (test/hub shape) or at top level (vision packet shape).
                    session_id = _detection_session_id(data)
                    strategy = _detection_strategy(data)
                    await asyncio.to_thread(
                        update_funnel, session_id, node_id, "APPROACHED", "", strategy
                    )
                    logger.info(
                        f"[Analytics] Session {session_id} on {node_id} entered funnel: APPROACHED using {strategy}"
                    )

                elif base_channel == "CUSTOMER_REPLY":
                    text = _funnel_text(data.get("text", ""))
                    await asyncio.to_thread(
                        update_funnel, session_id, node_id, "ENGAGED", text
                    )
                    logger.info(
                        f"[Analytics] Session {session_id} on {node_id} advanced funnel: ENGAGED"
                    )

                elif base_channel == "CUSTOMER_OBJECTION":
                    text = _funnel_text(data.get("text", ""))
                    await asyncio.to_thread(
                        update_funnel, session_id, node_id, "OBJECTION_RAISED", text
                    )
                    logger.info(
                        f"[Analytics] Session {session_id} on {node_id} funnel state: OBJECTION_RAISED"
                    )

                elif base_channel == "CUSTOMER_CONVERTED":
                    await asyncio.to_thread(
                        update_funnel, session_id, node_id, "CONVERTED"
                    )
                    logger.info(
                        f"[Analytics] Session {session_id} on {node_id} advanced funnel: CONVERTED"
                    )
                    await r.incr("metric:total_conversions")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.info(f"[Analytics] Skipping unprocessable funnel event ({exc}).")
    except asyncio.CancelledError:
        logger.info("[Analytics] Cancelled analytics processor.")
    finally:
        if pubsub is not None:
            await _release_pubsub(pubsub)
        await r.aclose()


if __name__ == "__main__":
    asyncio.run(process_analytics())
