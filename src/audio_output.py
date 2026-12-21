from src.logger import get_logger

logger = get_logger(__name__)
import asyncio
import redis.asyncio as redis
import subprocess
import os

r = redis.Redis(host=os.environ.get("REDIS_HOST", "localhost"), port=6379, db=0)

NODE_ID = os.environ.get("NODE_ID", "kiosk_default")

PIPER_EXEC = "vendor/piper/piper"
PIPER_MODEL = "en_US-lessac-medium.onnx"


def audio_channels(node_id=None):
    """Channels the speaker hears: plain and node-suffixed audio chunks.

    ``src/llm_client.py`` publishes plain ``AUDIO_CHUNK_READY`` while the
    benchmark and stress harness publish ``AUDIO_CHUNK_READY:<NODE_ID>``;
    hear both shapes so a generated pitch reaches the speakers either
    way. Publishers are untouched; the plain shape carries no node id,
    so canonical per-node routing remains a separate decision.
    """
    node = NODE_ID if node_id is None else node_id
    return ("AUDIO_CHUNK_READY", f"AUDIO_CHUNK_READY:{node}")


AUDIO_CHANNELS = audio_channels()


def _decode_audio_chunk(raw):
    """Decode an audio chunk to text, or None when it is not valid UTF-8 text."""
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError, TypeError):
        return None


async def _release_pubsub(pubsub) -> None:
    """Unsubscribe and close a pub/sub, ignoring release failures.

    ``process_audio_chunks`` only closed the shared client on exit;
    that does not return the pub/sub's pooled connection (mirrors
    ``src/llm_client._release_pubsub``, which fixed the same leak in
    the detection listener), so each stopped/restarted speaker loop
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


def _piper_argv():
    """Piper argv; the spoken text is fed on stdin, never via a shell."""
    return [PIPER_EXEC, "--model", PIPER_MODEL, "--output_file", "-"]


def _aplay_argv():
    """aplay argv; Piper's WAV output is fed on stdin, never via a shell."""
    return ["aplay", "-q"]


async def _speak_chunk(chunk):
    """Speak one chunk by piping Piper into aplay without a shell.

    The chunk is LLM/customer-influenced text. The old path interpolated
    it into a shell pipeline string with POSIX-only quoting, so on a
    non-POSIX shell the quoting does not hold, and the echo stage also
    mangles leading-dash and backslash text. Feeding the text on
    Piper's stdin and Piper's WAV on aplay's stdin removes the shell.
    """
    piper = await asyncio.create_subprocess_exec(
        *_piper_argv(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    wav_data, _ = await piper.communicate(input=chunk.encode("utf-8"))
    player = await asyncio.create_subprocess_exec(
        *_aplay_argv(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await player.communicate(input=wav_data)


async def process_audio_chunks():
    pubsub = None
    try:
        pubsub = r.pubsub()
        await pubsub.subscribe(*AUDIO_CHANNELS)
        logger.info(f"Listening for audio chunks on node {NODE_ID}...")

        # Simple check if binary exists
        piper_available = os.path.isfile(PIPER_EXEC)

        async for message in pubsub.listen():
            if message["type"] != "message":
                continue
            try:
                chunk = _decode_audio_chunk(message["data"])
                if chunk is None:
                    logger.info("[Audio Output] Skipping malformed audio chunk.")
                    continue
                logger.info(f"[Audio Output] Speaking: {chunk}")

                if piper_available:
                    try:
                        await _speak_chunk(chunk)
                    except Exception as e:
                        logger.info(f"[Audio Output] Error running piper: {e}")
                else:
                    # Fallback to simple print if piper is not built yet
                    pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.info(f"[Audio Output] Skipping unprocessable audio chunk ({exc}).")
    except asyncio.CancelledError:
        logger.info(f"[Audio Output] Cancelled for node {NODE_ID}.")
    finally:
        if pubsub is not None:
            await _release_pubsub(pubsub)
        await r.aclose()


if __name__ == "__main__":
    asyncio.run(process_audio_chunks())
