"""Regression: legacy dashboard must escape untrusted inventory/strategy data.

Inventory reaches src/dashboard.py from config/inventory.json, the
POST /api/inventory endpoint, and the live POS Redis cache, so raw
interpolation into the HTML page is stored XSS. Strategy names reach
the inline Chart.js script from the analytics DB.
"""
from pathlib import Path

DASHBOARD = Path(__file__).resolve().parents[1] / "src" / "dashboard.py"


def _source():
    return DASHBOARD.read_text(encoding="utf-8")


def test_inventory_fields_are_escaped():
    text = _source()
    assert "html.escape(str(name))" in text
    assert "html.escape(str(stock))" in text
    assert "html.escape(str(usp))" in text
    assert "html.escape(str(inventory_data.get('store_name'" in text


def test_no_raw_inventory_interpolation():
    text = _source()
    assert "<td>{name}</td>" not in text
    assert "<td>{stock}</td>" not in text
    assert "{inventory_data['store_name']}" not in text


def test_strategy_chart_json_cannot_break_out_of_script():
    text = _source()
    assert 'strat_json = json.dumps(strategy_data).replace("</", "<\\\\/")' in text
    assert "const stratData = {strat_json};" in text
    assert "const stratData = {json.dumps(strategy_data)};" not in text
