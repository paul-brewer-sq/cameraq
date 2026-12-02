import pytest
from PIL import Image

from cameraq.capture.adaptive_exposure import AdaptiveExposure


def test_adaptive_exposure_meters_seeds_and_adjusts_in_both_directions(tmp_path):
    controller = AdaptiveExposure(8, (0.0001, 10.0))
    path = tmp_path / "scene.jpg"
    image = Image.new("L", (160, 120), 10)
    image.paste(255, (0, 0, 15, 15))
    image.save(path)

    seed = controller.observe(path, 0.050)
    assert seed["luminance"] == pytest.approx(10 / 255, abs=0.005)
    assert seed["requested_exposure_seconds"] == 0
    assert seed["next_exposure_seconds"] == 0.050
    dark = controller.observe(path, 0.050)
    assert dark["adjustment_ev"] == pytest.approx(0.1)

    Image.new("L", (160, 120), 225).save(path)
    bright = controller.observe(path, None)
    assert bright["smoothed_luminance"] < bright["luminance"]
    for _ in range(5):
        bright = controller.observe(path, None)
    assert bright["adjustment_ev"] == pytest.approx(-0.1)


def test_adaptive_exposure_respects_readout_budget_sensor_limit_and_deadband(tmp_path):
    path = tmp_path / "scene.jpg"
    Image.new("L", (160, 120), 82).save(path)
    controller = AdaptiveExposure(5, (0.001, 2.0))
    assert controller.maximum == pytest.approx(1.025)
    assert AdaptiveExposure(40, (0.001, 2.0)).maximum == 2.0
    seed = controller.observe(path, 2.0)
    assert seed["exposure_limit"] == "maximum"
    assert seed["next_exposure_seconds"] == controller.maximum
    assert controller.observe(path, None)["adjustment_ev"] == 0
