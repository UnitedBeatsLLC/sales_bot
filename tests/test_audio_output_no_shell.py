"""Regression: spoken text must not go through a shell.

``process_audio_chunks`` built ``echo <shlex-quoted chunk> | piper ...
| aplay`` and ran it with ``create_subprocess_shell``. The chunk is
LLM/customer-influenced text, and ``shlex.quote`` is POSIX-only, so the
quoting does not hold under a non-POSIX shell; ``echo`` also mangles
leading-dash/backslash text. Speech must feed the text to Piper on
stdin and Piper's WAV to aplay on stdin, with argv-only exec calls.
"""
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from src.audio_output import PIPER_EXEC, PIPER_MODEL, _aplay_argv, _piper_argv

SOURCE = Path(__file__).resolve().parents[1] / "src" / "audio_output.py"


def test_no_shell_anywhere_in_audio_output():
    source = SOURCE.read_text(encoding="utf-8")
    assert "create_subprocess_shell" not in source
    assert "shlex" not in source
    assert "create_subprocess_exec" in source


def test_piper_and_aplay_argv_are_exact():
    assert _piper_argv() == [PIPER_EXEC, "--model", PIPER_MODEL, "--output_file", "-"]
    assert _aplay_argv() == ["aplay", "-q"]


def test_speak_chunk_feeds_text_on_stdin_without_shell():
    from src import audio_output

    piper = AsyncMock()
    piper.communicate = AsyncMock(return_value=(b"wav-bytes", b""))
    player = AsyncMock()
    player.communicate = AsyncMock(return_value=(b"", b""))
    procs = [piper, player]
    calls = []

    async def fake_exec(*args, **kwargs):
        calls.append(args)
        return procs.pop(0)

    hostile = "'; rm -rf /; echo $(whoami) -n \\n"
    with patch.object(audio_output.asyncio, "create_subprocess_exec", new=fake_exec):
        asyncio.run(audio_output._speak_chunk(hostile))
    # Text went only to Piper's stdin; aplay received Piper's WAV.
    assert piper.communicate.await_args.kwargs["input"] == hostile.encode("utf-8")
    assert player.communicate.await_args.kwargs["input"] == b"wav-bytes"
    assert calls == [tuple(_piper_argv()), tuple(_aplay_argv())]
