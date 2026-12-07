from PIL import Image

from client.agent import is_blank_capture, point_from_relative


def test_relative_point_handles_monitors_left_and_above_primary():
    bounds = (-1920, -1080, 3840, 2160)
    assert point_from_relative({"x": 0, "y": 0}, bounds) == (-1920, -1080)
    assert point_from_relative({"x": 0.5, "y": 0.5}, bounds) == (0, 0)
    assert point_from_relative({"x": 1, "y": 1}, bounds) == (1919, 1079)


def test_blank_capture_detection():
    assert is_blank_capture(Image.new("RGB", (100, 100), "black"))
    assert not is_blank_capture(Image.new("RGB", (100, 100), "white"))
