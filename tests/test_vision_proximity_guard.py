"""Regression: calculate_proximity must degrade, not raise, on malformed boxes.

A tracker box with missing, non-numeric, or string coordinates (or a bad
frame height) used to raise TypeError/ValueError out of
calculate_proximity. The guarded shape returns the existing far fallback
(2.5, "far"), the same result a too-short box already produced.
"""

from src.vision import calculate_proximity


def test_valid_close_box_still_measures_close():
    dist, desc = calculate_proximity([100, 50, 250, 400], frame_height=480)
    assert dist <= 1.2
    assert "close" in desc


def test_none_box_degrades_to_far():
    assert calculate_proximity(None, frame_height=480) == (2.5, "far")


def test_short_box_degrades_to_far():
    assert calculate_proximity([10, 20], frame_height=480) == (2.5, "far")


def test_non_numeric_coords_degrade_to_far():
    assert calculate_proximity([0, "top", 10, "bottom"], frame_height=480) == (2.5, "far")


def test_bad_frame_height_degrades_to_far():
    assert calculate_proximity([100, 50, 250, 400], frame_height=None) == (2.5, "far")
    assert calculate_proximity([100, 50, 250, 400], frame_height="tall") == (2.5, "far")
