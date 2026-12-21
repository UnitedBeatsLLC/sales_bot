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


class AudioQueueManager:
    """Single-worker FIFO queue between Redis intake and the speaker.

    The listener used to await Piper/aplay inline, so one slow chunk
    stalled intake of the next ``AUDIO_CHUNK_READY`` messages. Intake
    now only enqueues: chunks are spoken strictly in publish order by
    one worker (no overlapping speech), a failing chunk is counted and
    skipped instead of killing playback, and a bounded queue drops new
    chunks (counted) rather than growing memory on a stuck speaker.
    The speaker itself stays the no-shell Piper -> aplay path in
    ``_speak_chunk``; swapping that device layer for PyAudio needs
    on-hardware validation and is not claimed here.
    """

    def __init__(self, speak=None, maxsize: int = 32):
        self._speak = speak
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=max(1, int(maxsize)))
        self.worker_task: asyncio.Task | None = None
        self._accepting = False
        self.spoken_count = 0
        self.error_count = 0
        self.dropped_count = 0

    async def start(self) -> None:
        if self.worker_task is not None and not self.worker_task.done():
            return
        self._accepting = True
        self.worker_task = asyncio.create_task(self._run())

    async def enqueue(self, chunk) -> bool:
        """Queue one chunk without waiting for speech; False if dropped."""
        if not self._accepting:
            self.dropped_count += 1
            return False
        try:
            self._queue.put_nowait(chunk)
        except asyncio.QueueFull:
            self.dropped_count += 1
            logger.info("[Audio Output] Queue full; dropping audio chunk.")
            return False
        return True

    async def join(self) -> None:
        await self._queue.join()

    async def stop(self) -> None:
        self._accepting = False
        if self.worker_task is not None:
            self.worker_task.cancel()
            await asyncio.gather(self.worker_task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            chunk = await self._queue.get()
            try:
                speak = self._speak if self._speak is not None else _speak_chunk
                await speak(chunk)
                self.spoken_count += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.error_count += 1
                logger.info(f"[Audio Output] Error running piper: {exc}")
            finally:
                self._queue.task_done()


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
    queue_manager = AudioQueueManager()
    try:
        pubsub = r.pubsub()
        await pubsub.subscribe(*AUDIO_CHANNELS)
        logger.info(f"Listening for audio chunks on node {NODE_ID}...")

        # Simple check if binary exists
        piper_available = os.path.isfile(PIPER_EXEC)
        if piper_available:
            await queue_manager.start()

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
                    # Intake never waits for speech; the queue worker
                    # plays chunks FIFO and isolates speaker failures.
                    await queue_manager.enqueue(chunk)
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
        await queue_manager.stop()
        if pubsub is not None:
            await _release_pubsub(pubsub)
        await r.aclose()


if __name__ == "__main__":
    asyncio.run(process_audio_chunks())
