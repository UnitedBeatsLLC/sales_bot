"""Regression: one failing node service must not tear down siblings.

``src/main.py`` ran all services with plain ``asyncio.gather``, so the
first service to raise exited ``main`` and the shutdown path cancelled
every sibling on the node. ``run_services`` must wait for all services,
report only the failure, and let the rest run to completion. Valid
services and cancellation behaviour are unchanged.

``src/main.py`` imports the vision pipeline (YOLO loads at import), so
the helper is loaded here by extracting its AST node, as in the vision
regression tests.
"""
import ast
import asyncio
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN_SOURCE = (ROOT / "src" / "main.py").read_text(encoding="utf-8")


class _Logger:
    def __init__(self):
        self.errors = []

    def error(self, message):
        self.errors.append(message)

    def info(self, message):
        pass


def _load_run_services():
    tree = ast.parse(MAIN_SOURCE)
    node = next(
        item for item in tree.body
        if isinstance(item, ast.AsyncFunctionDef) and item.name == "run_services"
    )
    logger = _Logger()
    namespace = {"asyncio": asyncio, "logger": logger}
    exec(ast.get_source_segment(MAIN_SOURCE, node), namespace)
    return namespace["run_services"], logger


run_services, _logger = _load_run_services()


def test_one_failure_does_not_stop_sibling():
    done = []

    async def failing():
        raise RuntimeError("boom")

    async def sibling():
        await asyncio.sleep(0.05)
        done.append("sibling finished")

    failures = asyncio.run(run_services([failing(), sibling()]))
    assert done == ["sibling finished"]
    assert len(failures) == 1
    assert isinstance(failures[0], RuntimeError)


def test_all_successful_services_return_no_failures():
    async def ok():
        return "fine"

    assert asyncio.run(run_services([ok(), ok()])) == []


def test_no_services_is_a_noop():
    assert asyncio.run(run_services([])) == []


def test_main_routes_services_through_isolation():
    assert "await run_services(tasks)" in MAIN_SOURCE
    assert "return_exceptions=True" in MAIN_SOURCE
