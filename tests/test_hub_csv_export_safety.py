"""Regression: CSV leads export must not emit spreadsheet formulas.

Interaction text (attributes, pitch response, follow-up notes) is
visitor/LLM/staff-controlled and lands verbatim in the CRM export.
``csv.writer`` only quotes delimiters, so a cell starting with ``=``,
``+``, ``-``, ``@``, ``|`` or ``%`` (optionally after whitespace, which
spreadsheets trim) is evaluated as a formula/DDE command when staff
open the file in Excel/Sheets. Such cells must be prefixed with a
single quote so they stay literal text; ordinary text and numeric
cells must pass through unchanged.
"""
import base64
import csv
import io
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../")))

from hub.main import _csv_safe_cell, app


@pytest.fixture(scope="module")
def client():
    auth = base64.b64encode(b"admin:password").decode()
    with TestClient(app, headers={"Authorization": f"Basic {auth}"}) as c:
        yield c


@pytest.mark.parametrize("payload", [
    "=2+5+cmd|' /C calc'!A0",
    "+2+2",
    "-2+2",
    "@SUM(1+1)",
    "|calc",
    "%calc",
    "  =cmd",
    "\t@SUM(A1:A9)",
    "\r\n=cmd",
])
def test_formula_cells_are_quoted(payload):
    assert _csv_safe_cell(payload) == "'" + payload


@pytest.mark.parametrize("value", [
    "navy windbreaker, baseball cap",
    "Hello = world",
    "Price is -5 today, act now",
    "",
    "Pattern Interrupt Cold-Open",
])
def test_ordinary_text_passes_through(value):
    assert _csv_safe_cell(value) == value


@pytest.mark.parametrize("value", [0, 42, True, False, None, 3.5])
def test_non_text_values_pass_through(value):
    assert _csv_safe_cell(value) == value


def test_export_quotes_formula_cells_end_to_end(client):
    marker = "csvformula"
    response = client.post(
        "/api/log_interaction",
        json={
            "attributes": f"=cmd_{marker}",
            "response": f"@SUM(1+1)_{marker}",
            "sales_framework": f"+evil_{marker}",
            "tts_latency_ms": 10,
        },
    )
    assert response.status_code == 200

    exported = client.get("/api/leads/export?all=true")
    assert exported.status_code == 200
    rows = list(csv.reader(io.StringIO(exported.text)))
    assert rows[0][:3] == ["id", "timestamp", "attributes"]

    matching = [r for r in rows[1:] if any(marker in cell for cell in r)]
    assert matching, "exported CSV should contain the logged interaction"
    row = matching[0]
    # columns: id, timestamp, attributes, response, sales_framework, ...
    assert row[2] == "'=cmd_" + marker
    assert row[3] == "'@SUM(1+1)_" + marker
    assert row[4] == "'+evil_" + marker
    for cell in row[2:5]:
        assert not cell.lstrip(" \t\r\n").startswith(("=", "+", "-", "@", "|", "%"))
