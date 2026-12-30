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


# ---------------------------------------------------------------------------
# Real speech-to-text (faster-whisper), added Dec 29, 2026.
#
# Before this, the only input path was the debug channel below: no
# microphone was ever opened and no transcription ever ran, despite the
# module's name and logs. The functions here wire the real path:
# microphone capture with energy gating -> faster-whisper transcription
# -> the same CUSTOMER_REPLY contract the debug path publishes.
# Both heavy dependencies (faster-whisper, sounddevice) are imported
# lazily so the core install and the test suite never pay for them;
# install them from requirements-audio.txt on a kiosk.
# ---------------------------------------------------------------------------

_whisper_model = None


def _get_whisper_model():
    """Load (once) and return the faster-whisper model.

    Model name from SIRENS_STT_MODEL (default "tiny": the largest
    model a Pi-class kiosk runs comfortably; "base" is the better
    demo choice where CPU allows). Raises RuntimeError with an
    actionable message when faster-whisper is not installed.
    """
    global _whisper_model
    if _whisper_model is None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "faster-whisper is not installed; install the kiosk "
                "audio extras (requirements-audio.txt) to enable "
                "microphone transcription"
            ) from exc
        model_name = os.environ.get("SIRENS_STT_MODEL", "tiny")
        _whisper_model = WhisperModel(model_name, device="cpu", compute_type="int8")
    return _whisper_model


def transcribe_file(path):
    """Transcribe an audio file to text with faster-whisper."""
    model = _get_whisper_model()
    segments, _info = model.transcribe(str(path), beam_size=1)
    return " ".join(segment.text.strip() for segment in segments).strip()


def transcribe_pcm(samples, sample_rate=16000):
    """Transcribe a float32 mono PCM buffer (numpy array) to text."""
    model = _get_whisper_model()
    segments, _info = model.transcribe(samples, beam_size=1, language="en")
    return " ".join(segment.text.strip() for segment in segments).strip()


async def process_microphone_input(track_id_provider=None):
    """Capture the microphone and publish real transcriptions.

    Energy-gated: audio is accumulated while the level is above
    MIC_RMS_THRESHOLD and transcribed once ~0.8s of quiet follows, so
    each utterance becomes one CUSTOMER_REPLY payload of the same
    shape the debug path publishes ({"id", "text", "node_id"}). The
    track id comes from ``track_id_provider`` when given, else 1 —
    the same default the debug path uses; the vision tracker owns
    real interlocutor ids.

    If sounddevice is unavailable (not a kiosk, extras not
    installed), this logs one line and returns: the orchestrator
    treats it as a finished task and every other service keeps
    running.
    """
    try:
        import sounddevice as sd
        import numpy as np
    except ImportError:
        logger.info(
            "[Audio Input] sounddevice not installed; microphone input "
            "disabled (debug channel still active). Install "
            "requirements-audio.txt on a kiosk to enable it."
        )
        return

    sample_rate = 16000
    block = sample_rate // 2  # 0.5s blocks
    threshold = float(os.environ.get("MIC_RMS_THRESHOLD", "0.02"))
    quiet_blocks_needed = 2

    logger.info(f"Starting microphone STT input on node {NODE_ID}...")
    stream = sd.InputStream(samplerate=sample_rate, channels=1, dtype="float32")
    stream.start()
    buffer = []
    quiet_blocks = 0
    try:
        while True:
            data, _overflowed = await asyncio.to_thread(
                stream.read, block
            )
            chunk = data[:, 0].copy()
            rms = float(np.sqrt(np.mean(chunk**2))) if chunk.size else 0.0
            if rms >= threshold:
                buffer.append(chunk)
                quiet_blocks = 0
            elif buffer:
                quiet_blocks += 1
                buffer.append(chunk)
                if quiet_blocks >= quiet_blocks_needed:
                    samples = np.concatenate(buffer)
                    buffer = []
                    quiet_blocks = 0
                    text = await asyncio.to_thread(transcribe_pcm, samples, sample_rate)
                    if text:
                        track_id = 1
                        if track_id_provider is not None:
                            try:
                                track_id = _voice_track_id(track_id_provider())
                            except Exception:
                                track_id = 1
                        logger.info(
                            f"[Audio Input / STT] Transcribed text for ID {track_id}: '{text}'"
                        )
                        payload = {"id": track_id, "text": text, "node_id": NODE_ID}
                        await r.publish(
                            f"CUSTOMER_REPLY:{NODE_ID}", json.dumps(payload)
                        )
    except asyncio.CancelledError:
        logger.info(f"[Audio Input] Microphone input cancelled for node {NODE_ID}.")
        raise
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass


async def process_audio_input():
    logger.info(f"Starting debug voice input channel on node {NODE_ID}...")

    # Debug/testing path: a producer publishes ready-made utterances to
    # DEBUG_MOCK_VOICE_INPUT and this loop routes them onward as
    # CUSTOMER_REPLY payloads. Real microphone transcription lives in
    # process_microphone_input() above (faster-whisper); this channel
    # stays as the test hook the suite exercises.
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
