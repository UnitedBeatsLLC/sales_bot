"""Regression: a string "false" webhook flag must keep the relay off.

``hub/webhooks.py`` read ``config["enabled"]`` by truthiness, so a
hand-edited ``config/webhooks.json`` holding ``"enabled": "false"``
(or ``"0"``/``"no"``/``"off"``) dispatched CRM events while the operator
believed the relay was disabled. A non-string ``url`` likewise passed
the truthiness gate. The flag now coerces strictly and fails closed,
mirroring the mock-vision coercion in ``hub/main.py``/``src/vision.py``;
only an explicit true value enables dispatch. No network is touched:
the sender is stubbed in every test that reaches it.
"""
import asyncio
import json

from hub.webhooks import WebhookManager


def _manager(tmp_path, config):
    path = tmp_path / "webhooks.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return WebhookManager(config_path=str(path))


def _stub_sender(manager):
    sent = []

    async def fake_send(payload):
        sent.append(payload)
        return True

    manager._send_http_request = fake_send
    return sent


def test_enabled_flag_coercion():
    manager = WebhookManager.__new__(WebhookManager)
    for value, expected in [
        (True, True),
        (False, False),
        ("true", True),
        ("True", True),
        (" yes ", True),
        ("1", True),
        (1, True),
        ("false", False),
        ("False", False),
        ("0", False),
        ("no", False),
        ("off", False),
        ("", False),
        (0, False),
        (None, False),
        (["true"], False),
        ({"enabled": True}, False),
        (float("nan"), False),
    ]:
        manager.config = {"enabled": value}
        assert manager._webhook_enabled() is expected, value


def test_dispatch_stays_off_for_string_false(tmp_path):
    manager = _manager(
        tmp_path,
        {
            "enabled": "false",
            "url": "https://example.invalid/hook",
            "events": ["NEW_INTERACTION"],
        },
    )
    sent = _stub_sender(manager)
    assert asyncio.run(manager.dispatch_event("NEW_INTERACTION", {"id": 1})) is False
    assert sent == []


def test_dispatch_stays_off_for_junk_flag_and_url(tmp_path):
    manager = _manager(
        tmp_path,
        {"enabled": [], "url": "https://example.invalid/hook", "events": ["NEW_INTERACTION"]},
    )
    sent = _stub_sender(manager)
    assert asyncio.run(manager.dispatch_event("NEW_INTERACTION", {"id": 1})) is False
    assert sent == []

    manager.config["enabled"] = True
    manager.config["url"] = 12345
    assert manager._configured_url() == ""
    assert asyncio.run(manager.dispatch_event("NEW_INTERACTION", {"id": 1})) is False
    assert sent == []


def test_dispatch_on_for_explicit_true(tmp_path):
    manager = _manager(
        tmp_path,
        {
            "enabled": "true",
            "url": " https://example.invalid/hook ",
            "events": ["NEW_INTERACTION"],
        },
    )
    sent = _stub_sender(manager)

    async def run_dispatch():
        result = await manager.dispatch_event("NEW_INTERACTION", {"id": 1})
        await asyncio.sleep(0)  # Let the spawned dispatch task run.
        return result

    assert asyncio.run(run_dispatch()) is True
    assert len(sent) == 1
    assert sent[0]["event"] == "NEW_INTERACTION"
    assert manager._configured_url() == "https://example.invalid/hook"
