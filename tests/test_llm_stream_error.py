"""Regression: a failed pitch must not be returned as pitch text.

``process_vlm_stream`` catches failures from config loading, response
generation, and Redis publishing so one bad detection cannot kill the
caller. The old outer handler returned ``str(exc)``, so an internal
error (for example a Redis publish failure) was handed back as if it
were the sales pitch: the simulation endpoint rendered it, and any
caller chunking the return value would speak it. Failures must degrade
to the same empty result as malformed payloads.
"""
import json

from src.llm_client import process_vlm_stream


async def test_generation_failure_returns_empty_not_error_text(monkeypatch):
    async def _boom(sys_prompt, packet):
        raise RuntimeError("backend exploded with secret detail")

    monkeypatch.setattr("src.llm_client.generate_sales_response", _boom)
    packet = json.dumps({"id": 1, "attributes": ["navy blue windbreaker"]})
    assert await process_vlm_stream(packet, None) == ""


async def test_redis_publish_failure_skips_chunks_not_error_text(monkeypatch):
    # Superseded by the publish-guard fix (tests/test_llm_publish_guard.py):
    # a failed chunk publish is now skipped via _publish_audio_chunk, so
    # the pitch is still returned and no internal error text leaks into
    # it. The original version of this test expected "" back when the
    # bare publish raised into the outer handler.
    class _BadRedis:
        async def publish(self, channel, chunk):
            raise ConnectionError("redis is down at 10.0.0.9")

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        "src.llm_client.get_system_config", lambda: (None, "True")
    )
    packet = json.dumps({"id": 1, "attributes": ["navy blue windbreaker"]})
    result = await process_vlm_stream(packet, _BadRedis())
    assert result != ""
    assert "redis is down" not in result


async def test_config_failure_returns_empty_not_error_text(monkeypatch):
    async def _bad_configs():
        raise OSError("inventory disk unreadable")

    monkeypatch.setattr("src.llm_client.load_configs", _bad_configs)
    packet = json.dumps({"id": 1, "attributes": ["holding coffee"]})
    assert await process_vlm_stream(packet, None) == ""
