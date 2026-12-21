"""Regression: promotion delete must target the stored, not displayed, index.

``_display_promotions`` drops non-dict entries from a hand-edited
``config/inventory.json``, so display positions shift relative to the
stored list. The template's delete form used ``loop.index0`` (the
display position) while ``POST /delete_promotion/{promo_index}`` pops
that position from the stored list, so with a malformed entry present
clicking delete on one promotion removed a different one.
"""
import pathlib

from hub.main import _display_promotions

TEMPLATE = (
    pathlib.Path(__file__).resolve().parent.parent
    / "hub" / "templates" / "index.html"
)


def _stored():
    return [
        "junk-entry",
        {"rule_name": "First", "discount_percent": 10},
        42,
        {"rule_name": "Second", "discount_percent": 20},
    ]


def test_display_promotions_keep_stored_index():
    promos = _display_promotions(_stored())
    assert [promo["rule_name"] for promo in promos] == ["First", "Second"]
    assert [promo["_stored_index"] for promo in promos] == [1, 3]


def test_displayed_index_pops_the_clicked_promotion():
    stored = _stored()
    promos = _display_promotions(stored)
    stored.pop(promos[1]["_stored_index"])
    assert [p for p in stored if isinstance(p, dict)] == [
        {"rule_name": "First", "discount_percent": 10}
    ]


def test_template_delete_form_uses_stored_index():
    source = TEMPLATE.read_text(encoding="utf-8")
    assert 'action="/delete_promotion/{{ promo._stored_index }}"' in source
    assert "delete_promotion/{{ loop.index0" not in source
