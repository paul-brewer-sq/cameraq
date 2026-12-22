import time
from datetime import datetime

import pytest

from cameraq.capture.scheduling import capture_window
from cameraq.config import TimelapseConfig
from cameraq.errors import CameraQError


@pytest.fixture(autouse=True)
def eastern_pi(monkeypatch):
    try:
        with monkeypatch.context() as env:
            env.setenv("TZ", "America/New_York")
            time.tzset()
            yield
    finally:
        time.tzset()


@pytest.mark.parametrize("now,clock,expected", [
    ("2026-12-22T12:30:00+00:00", "08:00", "2026-12-22T08:00:00-05:00"),
    ("2026-12-22T08:00:00-05:00", "08:00", "2026-12-23T08:00:00-05:00"),
    ("2026-12-31T23:59:55-05:00", "00:00", "2027-01-01T00:00:00-05:00"),
    ("2026-11-01T01:10:00-04:00", "01:30", "2026-11-01T01:30:00-04:00"),
    ("2026-11-01T01:40:00-04:00", "01:30", "2026-11-01T01:30:00-05:00"),
    ("2026-11-01T01:40:00-05:00", "01:30", "2026-11-02T01:30:00-05:00"),
    ("2026-03-08T03:05:00-04:00", "02:30", "2026-03-09T02:30:00-04:00"),
])
def test_next_pi_minute(now, clock, expected):
    plan = TimelapseConfig(start_mode="time_of_day", time_of_day=clock)
    start, finish = capture_window(plan, datetime.fromisoformat(now))
    assert start.isoformat() == expected
    assert finish.timestamp() - start.timestamp() == plan.duration_seconds


def test_spring_gap_requires_another_time():
    plan = TimelapseConfig(start_mode="time_of_day", time_of_day="02:30")
    with pytest.raises(CameraQError, match="does not exist"):
        capture_window(plan, datetime.fromisoformat("2026-03-07T19:00:00-05:00"))


def test_delay_and_duration_are_elapsed_time():
    now = datetime.fromisoformat("2026-03-08T01:15:00-05:00")
    plan = TimelapseConfig(start_mode="delay", delay_minutes=30)
    start, finish = capture_window(plan, now)
    assert start.isoformat() == "2026-03-08T01:45:00-05:00"
    assert finish.isoformat() == "2026-03-08T03:45:00-04:00"
    plan = TimelapseConfig(start_mode="delay", delay_hours=1)
    assert capture_window(plan, now)[0].isoformat() == "2026-03-08T03:15:00-04:00"
