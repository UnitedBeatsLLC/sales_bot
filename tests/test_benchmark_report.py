"""Regression: the load benchmark must survive a one-success run.

``scripts/benchmark.py`` built its report with
``statistics.quantiles(latencies_ms, n=100)``, which raises
``StatisticsError`` below two data points, and wrote it with a bare
``open("metrics/perf_v0.1.0.txt", "w")``, which raises when the
``metrics/`` directory does not exist yet. Either failure discarded
the results of a completed 1000-request run.
"""
import importlib.util
import pathlib
import statistics

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_benchmark():
    spec = importlib.util.spec_from_file_location(
        "scripts_benchmark", ROOT / "scripts" / "benchmark.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_single_success_is_its_own_percentile():
    benchmark = _load_benchmark()
    assert benchmark._percentile_ms([42.0], 50) == 42.0
    assert benchmark._percentile_ms([42.0], 95) == 42.0
    assert benchmark._percentile_ms([42.0], 99) == 42.0


def test_percentiles_match_statistics_quantiles():
    benchmark = _load_benchmark()
    samples = [float(v) for v in range(1, 201)]
    expected = statistics.quantiles(samples, n=100)
    assert benchmark._percentile_ms(samples, 50) == expected[49]
    assert benchmark._percentile_ms(samples, 95) == expected[94]


def test_empty_latencies_raise_value_error():
    benchmark = _load_benchmark()
    try:
        benchmark._percentile_ms([], 50)
    except ValueError:
        pass
    else:
        raise AssertionError("empty latencies must raise ValueError")


def test_write_report_creates_metrics_dir(tmp_path, monkeypatch):
    benchmark = _load_benchmark()
    monkeypatch.chdir(tmp_path)
    benchmark._write_report("report-body")
    written = tmp_path / "metrics" / "perf_v0.1.0.txt"
    assert written.read_text(encoding="utf-8") == "report-body"
