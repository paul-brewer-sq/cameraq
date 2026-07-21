from __future__ import annotations

from subprocess import CompletedProcess

from cameraq.system.service import SystemService


def test_power_status_interprets_current_and_historical_flags(monkeypatch) -> None:
    monkeypatch.setattr(
        "cameraq.system.service.subprocess.run",
        lambda *args, **kwargs: CompletedProcess(args[0], 0, "throttled=0xe0004\n", ""),
    )

    status = SystemService._power_status()

    assert status["supported"] is True
    assert status["throttled_now"] is True
    assert status["frequency_capped_occurred"] is True
    assert status["throttled_occurred"] is True
    assert status["soft_temperature_limit_occurred"] is True
    assert status["undervoltage_occurred"] is False


def test_power_warning_is_logged_only_when_condition_changes(recording_logger) -> None:
    service = SystemService(None, lambda: "idle", recording_logger)
    power = {"supported": True, "raw": "0x8"}
    power.update({name: False for name in (
        "undervoltage_now",
        "frequency_capped_now",
        "throttled_now",
        "soft_temperature_limit_now",
        "undervoltage_occurred",
        "frequency_capped_occurred",
        "throttled_occurred",
        "soft_temperature_limit_occurred",
    )})
    power["soft_temperature_limit_now"] = True

    service._log_power_transition(power)
    service._log_power_transition(power)

    warnings = [message for level, message in recording_logger.messages if level == "warning"]
    assert len(warnings) == 1
