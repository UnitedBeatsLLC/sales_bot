"""Regression: analytics must hear plain vision detections.

``src/vision.py`` publishes ``CUSTOMER_DETECTED`` with no node suffix,
while the benchmark and hub tests publish ``CUSTOMER_DETECTED:<NODE_ID>``.
Analytics only pattern-subscribed the suffixed shape, so every real
vision detection was silently missed and the funnel stayed empty.
The subscription set must cover both shapes.
"""
import fnmatch

from src.analytics import FUNNEL_CHANNEL_PATTERNS


def _hears(channel):
    return any(fnmatch.fnmatchcase(channel, pattern) for pattern in FUNNEL_CHANNEL_PATTERNS)


def test_plain_vision_detection_is_heard():
    assert _hears("CUSTOMER_DETECTED")


def test_suffixed_detection_is_heard():
    assert _hears("CUSTOMER_DETECTED:kiosk_default")
    assert _hears("CUSTOMER_DETECTED:kiosk_benchmark")


def test_other_funnel_events_are_heard():
    assert _hears("CUSTOMER_REPLY:kiosk_default")
    assert _hears("CUSTOMER_CONVERTED:kiosk_default")
    assert _hears("CUSTOMER_OBJECTION:kiosk_default")


def test_unrelated_channels_are_not_heard():
    assert not _hears("AUDIO_CHUNK_READY")
    assert not _hears("AUDIO_CHUNK_READY:kiosk_default")
    assert not _hears("CUSTOMER_DETECTEDX")
