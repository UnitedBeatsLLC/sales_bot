"""Outbound CRM Webhook Dispatch Engine for Project Sirens.

Dispatches interaction logs and qualified lead events to external CRMs
(HubSpot, Salesforce, Zapier, Webhook Relay) asynchronously with HMAC-SHA256 signature
verification.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional
import urllib.request
import urllib.error

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "config", "webhooks.json")


class WebhookManager:
    """Manages webhook configurations and non-blocking asynchronous dispatching."""

    def __init__(self, config_path: Optional[str] = None):
        self.config_path = config_path or os.path.abspath(DEFAULT_CONFIG_PATH)
        self.config: Dict[str, Any] = self.load_config()

    def load_config(self) -> Dict[str, Any]:
        """Loads webhook configuration from JSON file or initializes defaults."""
        defaults = {
            "enabled": False,
            "url": "",
            "secret": "",
            "events": ["NEW_INTERACTION", "LEAD_QUALIFIED"],
            "timeout_seconds": 5.0,
            "max_retries": 1
        }
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    defaults.update(data)
                else:
                    logger.error(
                        f"Webhook config in {self.config_path} is not an object; using defaults."
                    )
            except Exception as e:
                logger.error(f"Error loading webhook config from {self.config_path}: {e}")
        return defaults

    def _configured_events(self):
        """Subscribed events as a list; a lone string is one event, junk hears none.

        A hand-edited ``config/webhooks.json`` can hold ``null``, a number,
        or a bare string where ``dispatch_event`` expects a list: ``in``
        on ``null``/a number raised out of the caller (turning a saved
        interaction into a 500), and ``in`` on a string did substring
        matching instead of event matching.
        """
        events = self.config.get("events", [])
        if isinstance(events, str):
            return [events] if events.strip() else []
        if isinstance(events, (list, tuple, set)):
            return [str(e) for e in events if e is not None and str(e).strip()]
        return []

    def _webhook_enabled(self) -> bool:
        """Enabled flag as a strict bool; unrecognized shapes stay off.

        A hand-edited ``config/webhooks.json`` can hold the string
        ``"false"`` (or ``"0"``/``"no"``/``"off"``) where dispatch expects
        a bool: plain truthiness then dispatched CRM events while the
        operator believed the relay was disabled. Fail closed, mirroring
        the mock-vision coercion in ``hub/main.py``/``src/vision.py``:
        only an explicit true value enables the relay.
        """
        value = self.config.get("enabled", False)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes", "on")
        if isinstance(value, (int, float)):
            return math.isfinite(value) and value != 0
        return False

    def _configured_url(self) -> str:
        """Webhook URL as text; a non-string value counts as unconfigured."""
        url = self.config.get("url", "")
        return url.strip() if isinstance(url, str) else ""

    def _timeout_seconds(self) -> float:
        """Dispatch timeout as a positive float; malformed values use 5.0."""
        raw = self.config.get("timeout_seconds", 5.0)
        if isinstance(raw, bool):
            return 5.0
        try:
            timeout = float(raw)
        except (TypeError, ValueError, OverflowError):
            return 5.0
        return timeout if math.isfinite(timeout) and timeout > 0 else 5.0

    def save_config(self, new_config: Dict[str, Any]) -> None:
        """Persists updated webhook configuration to disk."""
        self.config.update(new_config)
        # Writers must not poison the shared file: FastAPI/pydantic parse
        # the form/API strings ``nan``/``inf`` into floats without error,
        # and ``json.dump`` would then write bare ``NaN``/``Infinity``
        # into ``config/webhooks.json`` (strict parsers reject it) while
        # a negative timeout would fail every dispatch. Normalize at
        # this single choke point, mirroring the read-side fallback.
        self.config["timeout_seconds"] = self._timeout_seconds()
        config_dir = os.path.dirname(self.config_path)
        if config_dir:
            os.makedirs(config_dir, exist_ok=True)
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save webhook config to {self.config_path}: {e}")

    def sign_payload(self, payload_bytes: bytes, secret: str) -> str:
        """Generates HMAC-SHA256 signature string for outbound payload verification."""
        if isinstance(secret, bytes):
            key = secret
        elif isinstance(secret, str):
            key = secret.encode("utf-8")
        else:
            return ""
        if not key:
            return ""
        return hmac.new(key, payload_bytes, hashlib.sha256).hexdigest()

    async def dispatch_event(self, event_type: str, data: Dict[str, Any]) -> bool:
        """Schedules asynchronous dispatch of an event payload if webhooks are enabled."""
        if not self._webhook_enabled() or not self._configured_url():
            return False

        if event_type not in self._configured_events():
            return False

        payload = {
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data
        }

        # Spawn non-blocking background dispatch task to prevent blocking the event loop
        asyncio.create_task(self._send_http_request(payload))
        return True

    async def _send_http_request(self, payload: Dict[str, Any]) -> bool:
        """Executes HTTP POST request in an executor thread with timeout and HMAC signature."""
        url = self._configured_url()
        secret = self.config.get("secret", "")
        timeout = self._timeout_seconds()

        if not url:
            return False

        raw_payload = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "ProjectSirens-Webhook/1.5.0"
        }
        if secret:
            headers["X-Sirens-Signature"] = self.sign_payload(raw_payload, secret)

        def _blocking_post() -> bool:
            try:
                req = urllib.request.Request(url, data=raw_payload, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return 200 <= resp.status < 300
            except urllib.error.HTTPError as he:
                logger.warning(f"Webhook HTTP error {he.code} when dispatching to {url}: {he.reason}")
                return False
            except Exception as ex:
                logger.warning(f"Webhook connection failure dispatching to {url}: {ex}")
                return False

        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(None, _blocking_post)
        except Exception as e:
            logger.error(f"Failed to execute webhook dispatch executor: {e}")
            return False


webhook_manager = WebhookManager()
