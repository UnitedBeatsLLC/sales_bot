"""Regression: chart data must not break out of the dashboard <script> block.

framework_labels come from stored Interaction.sales_framework values, so a
framework name containing </script> must never reach the page raw. The
template must serialize chart values with Jinja's tojson (which escapes
<, >, &) and hub/main.py must pass raw values, not pre-dumped JSON strings
(tojson on a string would double-encode it and break Chart.js).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "hub" / "templates" / "index.html"
MAIN = ROOT / "hub" / "main.py"

CHART_VARS = [
    "chart_labels",
    "chart_data",
    "framework_labels",
    "framework_totals",
    "framework_leads",
]


def test_chart_vars_use_tojson_not_safe():
    text = TEMPLATE.read_text(encoding="utf-8")
    for var in CHART_VARS:
        assert f"{{{{ {var} | tojson }}}}" in text, var
        assert f"{{{{ {var} | safe }}}}" not in text, var


def test_main_passes_raw_chart_values_not_json_strings():
    text = MAIN.read_text(encoding="utf-8")
    for var in CHART_VARS:
        assert f'"{var}": {var},' in text, var
        assert f'"{var}": json.dumps({var})' not in text, var
