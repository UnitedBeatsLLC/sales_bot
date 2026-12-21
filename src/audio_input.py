from src.logger import get_logger

logger = get_logger(__name__)
import asyncio
import json
import math
import os
import redis.asyncio as redis

r = redis.Redis(host=os.environ.get("REDIS_HOST", "localhost"), port=6379, db=0)

NODE_ID = os.environ.get("NODE_ID", "kiosk_default")


def _parse_voice_payload(raw):
    """Decode a debug voice payload to a dict, or None when it is not a JSON object."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


async def _release_pubsub(pubsub) -> None:
    """Unsubscribe and close a pub/sub, ignoring release failures.

    ``process_audio_input`` only closed the shared client on exit;
    that does not return the pub/sub's pooled connection (mirrors
    ``src/llm_client._release_pubsub``, which fixed the same leak in
    the detection listener), so each stopped/restarted input loop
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


def _voice_track_id(value):
    """Debug voice track id as an int; unusable ids degrade to 1.

    Payload ids arrive as decoded JSON, so a debug producer can send a
    numeric string, a float, a bool, or a nested object where the
    republished ``CUSTOMER_REPLY`` contract expects an int. Republishing
    a container verbatim made the funnel primary key carry a non-scalar
    id. Mirrors the tracker id coercion in ``src/analytics.py``: bools
    and junk count as the default id.
    """
    if isinstance(value, bool) or value is None:
        return 1
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else 1
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 1
        try:
            return int(text)
        except ValueError:
            pass
        try:
            number = float(text)
        except ValueError:
            return 1
        return int(number) if math.isfinite(number) and number.is_integer() else 1
    return 1


def _voice_text(value):
    """Debug voice text as a string; unusable values degrade to "".

    A producer can send a dict or list where ``CUSTOMER_REPLY``
    consumers expect text. Republishing the container verbatim put a
    non-scalar ``text`` into the payload; mirrors the funnel text
    coercion in ``src/analytics.py``. Plain numbers keep their text
    form; bools, None, non-finite numbers, and containers use "".
    """
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(value) if math.isfinite(value) else ""
    return ""


async def process_audio_input():
    logger.info(f"Starting STT Mock Audio Input service on node {NODE_ID}...")

    # In a real environment, this loop would continuously stream from a microphone,
    # run inference on a local STT model like Whisper, and parse voice input.
    # We will mock the trigger using a secondary Redis queue for testing purposes,
    # or loop an input prompt.

    # For now, it will simply listen to a debug testing channel and route it to the LLM
    pubsub = None
    try:
        pubsub = r.pubsub()
        await pubsub.subscribe(f"DEBUG_MOCK_VOICE_INPUT:{NODE_ID}")

        async for message in pubsub.listen():
            if message["type"] != "message":
                continue
            try:
                data = _parse_voice_payload(message["data"])
                if data is None:
                    logger.info("[Audio Input] Skipping malformed voice payload.")
                    continue
                track_id = _voice_track_id(data.get("id", 1))
                text = _voice_text(data.get("text", ""))

                logger.info(
                    f"[Audio Input / STT] Transcribed text for ID {track_id}: '{text}'"
                )

                payload = {"id": track_id, "text": text, "node_id": NODE_ID}

                await r.publish(f"CUSTOMER_REPLY:{NODE_ID}", json.dumps(payload))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.info(f"[Audio Input] Skipping unprocessable voice event ({exc}).")
    except asyncio.CancelledError:
        logger.info(f"[Audio Input] Cancelled for node {NODE_ID}.")
    finally:
        if pubsub is not None:
            await _release_pubsub(pubsub)
        await r.aclose()


if __name__ == "__main__":
    asyncio.run(process_audio_input())
