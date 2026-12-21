from src.logger import get_logger

logger = get_logger(__name__)
import asyncio
import json
import base64
import time
import os
import redis.asyncio as redis

r = redis.Redis(host=os.environ.get("REDIS_HOST", "localhost"), port=6379, db=0)

NODE_ID = os.environ.get("NODE_ID", "kiosk_benchmark")


def benchmark_audio_channels(node_id=None):
    """Channels the benchmark hears: plain and node-suffixed audio chunks.

    ``src/llm_client.py`` publishes plain ``AUDIO_CHUNK_READY`` while the
    stress harness publishes ``AUDIO_CHUNK_READY:<NODE_ID>``; the
    benchmark only subscribed the suffixed shape, so every real pitch
    from the edge orchestrator was missed and the benchmark always
    timed out with no TTFT. Hear both shapes, mirroring
    ``src/audio_output.py``. Publishers are untouched.
    """
    node = NODE_ID if node_id is None else node_id
    return ("AUDIO_CHUNK_READY", f"AUDIO_CHUNK_READY:{node}")


BENCHMARK_AUDIO_CHANNELS = benchmark_audio_channels()


def build_benchmark_payload():
    """Detection packet in the flat vision shape (src/vision.py).

    The benchmark used to nest id/attributes under ``metadata`` (the
    hub/test shape that only src/analytics.py unwraps). The LLM path
    reads flat fields (``_packet_attributes``, ``derive_customer_persona``,
    ``format_multimodal_user_content`` all read top-level ``attributes``/
    ``dwell_time_s``/``frame_data``), so the benchmark's athletic-jacket
    attribute never reached persona/pitch logic and it benchmarked a
    generic pitch instead of the personalized pipeline it claims to
    measure. Mirrors the vision packet exactly; publishers elsewhere
    are untouched.
    """
    mock_img = base64.b64encode(b"mock_image_data_for_benchmark").decode("utf-8")
    return {
        "id": 9999,
        "proximity": "1.0m (close)",
        "distance_m": 1.0,
        "dwell_time_s": 1.8,
        "attributes": ["wearing a blue athletic jacket, holding a coffee cup"],
        "frame_data": mock_img,
    }


async def _release_pubsub(pubsub) -> None:
    """Unsubscribe and close a pub/sub, ignoring release failures.

    ``run_benchmark`` only left its pub/sub to the shared client's
    close in ``main``; that does not return the pub/sub's pooled
    connection (mirrors ``src/llm_client._release_pubsub``, which fixed
    the same leak in the detection listener), so each benchmark run
    (including every ``wait_for`` timeout, which cancels the listen
    loop) leaked one Redis connection. Release must never raise: a
    Redis hiccup while closing must not fail the benchmark, and test
    fakes or older clients without ``aclose`` must still be usable.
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


def _decode_benchmark_chunk(raw):
    """Benchmark chunk as text, or None when it is not valid UTF-8 text."""
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError, TypeError):
        return None


async def run_benchmark():
    logger.info("=========================================")
    logger.info("  PROJECT SIRENS - PIPELINE BENCHMARK")
    logger.info("=========================================")

    pubsub = None
    try:
        pubsub = r.pubsub()
        await pubsub.subscribe(*BENCHMARK_AUDIO_CHANNELS)

        payload = build_benchmark_payload()

        logger.info("-> Emitting CUSTOMER_DETECTED event to Redis...")
        start_time = time.time()

        await r.publish(f"CUSTOMER_DETECTED:{NODE_ID}", json.dumps(payload))

        # Wait for the first chunk to return
        first_chunk_received = False

        async for message in pubsub.listen():
            if message["type"] == "message":
                chunk = _decode_benchmark_chunk(message["data"])
                if chunk is None:
                    logger.info("Benchmark: skipping malformed audio chunk.")
                    continue

                if not first_chunk_received:
                    ttft = (time.time() - start_time) * 1000
                    logger.info(f"-> [METRIC] Time-To-First-Audio-Chunk: {ttft:.2f} ms")
                    first_chunk_received = True

                logger.info(f"   [LLM Output Stream]: {chunk}")

                # If the response finishes naturally (the LLM client completes its stream), we exit.
                # For this simple demo script, we'll wait for a few chunks and then timeout.
                pass
    finally:
        if pubsub is not None:
            await _release_pubsub(pubsub)


async def main():
    logger.info(
        "Note: The 'llm_client' microservice MUST be running for this benchmark to work."
    )
    logger.info("Run in another terminal: python3 -m src.main --mode edge")

    try:
        await asyncio.wait_for(run_benchmark(), timeout=10.0)
    except asyncio.TimeoutError:
        logger.info("Benchmark finished. Stream timeout reached.")
    finally:
        await r.aclose()


if __name__ == "__main__":
    asyncio.run(main())
