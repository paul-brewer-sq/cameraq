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


def test_v2_responds_smoothly_to_twilight_and_recovers_after_light(tmp_path):
    path = tmp_path / "scene.jpg"
    control = AdaptiveExposure(30, (0.00011, 694), target=15)

    def meter(level, frames):
        Image.new("RGB", (160, 120), (level,) * 3).save(path)
        rows = [control.observe(path, control.next_exposure or 0.008) for _ in range(frames)]
        assert all(abs(row["adjustment_ev"]) <= 0.100001 for row in rows)
        assert all(row["next_exposure_seconds"] <= 15 for row in rows)
        return rows

    assert meter(82, 15)[-1]["next_exposure_seconds"] == 0.008
    assert meter(40, 15)[-1]["adjustment_ev"] > 0
    assert meter(200, 10)[-1]["adjustment_ev"] < 0
    for level in [42, 96, 52, 90, 60, 75, 45, 30, 20, 12]:
        meter(level, 2)
    assert meter(1, 160)[-1]["target_reached"]
    assert control.next_exposure == 15
    assert meter(240, 4)[-1]["adjustment_ev"] < 0
    assert meter(1, 45)[-1]["target_reached"]


def test_v2_highlight_guard_responds_to_channel_clipping(tmp_path):
    path = tmp_path / "sunset.png"
    scene = Image.new("RGB", (160, 120), (82, 82, 82))
    scene.paste((255, 80, 0), (0, 0, 40, 120))
    scene.save(path)
    control = AdaptiveExposure(45, (0.00011, 694), target=15)
    control.observe(path, 0.008)
    row = control.observe(path, 0.008)
    assert row["highlight_fraction"] == pytest.approx(0.25)
    assert row["controller_state"] == "Protecting highlights"
    assert row["adjustment_ev"] < 0
    with pytest.raises(ValueError):
        AdaptiveExposure(45, (0.001, 1), target=15)
