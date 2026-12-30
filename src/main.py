from src.logger import get_logger

logger = get_logger(__name__)
import os
import asyncio
import sys
from src.vision import start_vision_loop
from src.llm_client import handle_events
from src.audio_output import process_audio_chunks
from src.audio_input import process_audio_input, process_microphone_input
from src.analytics import process_analytics
from src.pos_client import mock_pos_system

import argparse


async def run_services(services):
    """Run node services together without letting one take down the rest.

    A bare ``asyncio.gather`` propagates the first service exception out
    of ``main()``, whose shutdown path then cancels every sibling: a
    dashboard bind failure (port 8000 already held by the hub) killed
    vision, LLM, and audio for the whole node. Gathering with
    ``return_exceptions=True`` keeps the surviving services running,
    logs each failure, and returns only the failures. This is not
    supervision: a failed service stays down until the process restarts,
    it just no longer kills its peers. Cancelling the orchestrator
    itself still propagates.
    """
    results = await asyncio.gather(*services, return_exceptions=True)
    failures = []
    for result in results:
        if isinstance(result, asyncio.CancelledError):
            continue
        if isinstance(result, Exception):
            logger.error(f"Orchestrator: a node service exited with an error: {result}")
            failures.append(result)
    return failures


async def main():
    parser = argparse.ArgumentParser(description="Project Sirens Orchestrator")
    parser.add_argument(
        "--mode",
        type=str,
        default="all",
        choices=["all", "hub", "edge"],
        help="Operating mode of the node",
    )
    parser.add_argument(
        "--video_source", type=str, default="0", help="Video source (index or path)"
    )
    args = parser.parse_args()

    logger.info(f"Starting Project Sirens Orchestrator in {args.mode.upper()} mode...")

    # Kept for CLI compatibility; the vision loop owns its camera binding.
    _ = int(args.video_source) if args.video_source.isdigit() else args.video_source

    redis_url = os.getenv(
        "REDIS_URL", f"redis://{os.getenv('REDIS_HOST', 'localhost')}:6379"
    )

    tasks = []

    if args.mode in ["all", "edge"]:
        tasks.extend(
            [
                start_vision_loop(redis_url),
                handle_events(),
                process_audio_chunks(),
                process_audio_input(),
                process_microphone_input(),
            ]
        )

    if args.mode in ["all", "hub"]:
        # The dashboard is the hub (hub/main.py, its own process). The
        # retired src/dashboard.py duplicate was archived Dec 29, 2026
        # (archive/legacy/) — nothing here binds port 8000 anymore.
        tasks.extend([process_analytics(), mock_pos_system()])

    try:
        await run_services(tasks)
    except asyncio.CancelledError:
        logger.info("Main orchestrator tasks cancelled.")


if __name__ == "__main__":
    import signal

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    main_task = loop.create_task(main())

    # Graceful shutdown handler
    def shutdown_signal():
        logger.info("Received termination signal. Shutting down gracefully...")
        main_task.cancel()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, shutdown_signal)
        except (NotImplementedError, RuntimeError):
            pass  # Windows event loops have no Unix signal handlers.

    try:
        loop.run_until_complete(main_task)
    except asyncio.CancelledError:
        pass
    finally:
        logger.info("Cleaning up running tasks...")
        tasks = [
            t for t in asyncio.all_tasks(loop) if t is not asyncio.current_task(loop)
        ]
        for task in tasks:
            task.cancel()

        loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        loop.close()
        logger.info("Shutdown complete.")
