"""Regression: rapid audio chunks must queue, not block the listener.

``process_audio_chunks`` awaited Piper/aplay inline for every Redis
message, so a slow chunk stalled intake and a speaker error was handled
in the listener loop. ``AudioQueueManager`` must accept chunks without
waiting for speech, play them strictly FIFO from one worker, isolate a
failing chunk, bound the queue, and stop cleanly.
"""
import asyncio

import src.audio_output as audio_output
from src.audio_output import AudioQueueManager


async def test_enqueue_does_not_wait_for_speech_and_preserves_order():
    gate = asyncio.Event()
    spoken = []

    async def _speak(chunk):
        if chunk == "first":
            await gate.wait()
        spoken.append(chunk)

    manager = AudioQueueManager(_speak, maxsize=8)
    await manager.start()
    try:
        assert await asyncio.wait_for(manager.enqueue("first"), timeout=1)
        # The worker is blocked speaking "first"; intake must not block.
        assert await asyncio.wait_for(manager.enqueue("second"), timeout=1)
        assert spoken == []
        gate.set()
        await asyncio.wait_for(manager.join(), timeout=2)
    finally:
        await manager.stop()
    assert spoken == ["first", "second"]
    assert manager.spoken_count == 2
    assert manager.error_count == 0


async def test_failing_chunk_does_not_stop_worker():
    spoken = []

    async def _speak(chunk):
        if chunk == "boom":
            raise RuntimeError("piper died")
        spoken.append(chunk)

    manager = AudioQueueManager(_speak, maxsize=8)
    await manager.start()
    try:
        await manager.enqueue("boom")
        await manager.enqueue("after")
        await asyncio.wait_for(manager.join(), timeout=2)
    finally:
        await manager.stop()
    assert spoken == ["after"]
    assert manager.error_count == 1
    assert manager.spoken_count == 1


async def test_full_queue_drops_new_chunk():
    gate = asyncio.Event()

    async def _speak(_chunk):
        await gate.wait()

    manager = AudioQueueManager(_speak, maxsize=1)
    await manager.start()
    try:
        assert await manager.enqueue("playing")
        await asyncio.sleep(0)  # let the worker pick it up
        assert await manager.enqueue("queued")
        assert not await manager.enqueue("dropped")
        assert manager.dropped_count == 1
    finally:
        gate.set()
        await manager.stop()


async def test_stop_rejects_new_chunks_and_ends_worker():
    async def _speak(_chunk):
        pass

    manager = AudioQueueManager(_speak, maxsize=4)
    await manager.start()
    await manager.stop()
    assert not await manager.enqueue("too late")
    assert manager.worker_task is None or manager.worker_task.done()


async def test_process_audio_chunks_speaks_via_queue_in_order(monkeypatch):
    spoken = []

    async def _fake_speak(chunk):
        spoken.append(chunk)

    class _PubSub:
        async def subscribe(self, *_channels):
            pass

        async def unsubscribe(self):
            pass

        async def aclose(self):
            pass

        async def listen(self):
            yield {"type": "subscribe", "data": 1}
            yield {"type": "message", "data": b"chunk one"}
            yield {"type": "message", "data": b"\xff malformed"}
            yield {"type": "message", "data": b"chunk two"}
            await asyncio.sleep(60)

    class _Redis:
        def pubsub(self):
            return _PubSub()

        async def aclose(self):
            pass

    monkeypatch.setattr(audio_output, "_speak_chunk", _fake_speak)
    monkeypatch.setattr(audio_output, "r", _Redis())
    monkeypatch.setattr(audio_output, "PIPER_EXEC", __file__)

    task = asyncio.create_task(audio_output.process_audio_chunks())
    try:
        for _ in range(100):
            if spoken == ["chunk one", "chunk two"]:
                break
            await asyncio.sleep(0.05)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert spoken == ["chunk one", "chunk two"]
