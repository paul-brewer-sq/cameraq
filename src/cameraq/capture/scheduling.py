"""Resolve one-shot start choices against the appliance's system timezone."""
from datetime import datetime, time, timedelta, timezone

from cameraq.config import TimelapseConfig
from cameraq.errors import CameraQError


def _next_occurrence(clock: str, now: datetime) -> datetime:
    # A local wall minute can have zero, one or two real instants. Round-trip
    # both folds through the OS timezone rules, never today's fixed UTC offset.
    for day in (now.date(), now.date() + timedelta(days=1)):
        wall = datetime.combine(day, time.fromisoformat(clock))
        instants = {wall.replace(fold=fold).timestamp() for fold in (0, 1)}
        valid = [ts for ts in sorted(instants) if datetime.fromtimestamp(ts) == wall]
        for ts in valid:
            if ts > now.timestamp():
                return datetime.fromtimestamp(ts, timezone.utc).astimezone()
        if not valid and wall > now.replace(tzinfo=None):
            raise CameraQError(
                "nonexistent_local_time",
                f"{clock} does not exist on {day} at the Raspberry Pi clock change. Choose another time.",
            )
    raise CameraQError("invalid_scheduled_start", "Choose another local start time.")


def capture_window(plan: TimelapseConfig, now: datetime) -> tuple[datetime, datetime]:
    """Use elapsed seconds across clock changes. Never call this on restoration."""
    now = now.astimezone()
    try:
        start = now
        if plan.start_mode == "delay":
            delay = timedelta(hours=plan.delay_hours, minutes=plan.delay_minutes)
            start = (now.astimezone(timezone.utc) + delay).astimezone()
        elif plan.start_mode == "time_of_day":
            start = _next_occurrence(plan.time_of_day, now)
        elif plan.start_mode == "absolute":
            # Compatibility for old saved configurations and direct API clients.
            start = datetime.fromisoformat(plan.scheduled_start_at.strip()).astimezone()
            if start <= now:
                raise CameraQError(
                    "scheduled_start_not_future",
                    "Scheduled start must be in the future according to the Raspberry Pi local clock.",
                )
        finish = start.astimezone(timezone.utc) + timedelta(seconds=plan.duration_seconds)
        return start, finish.astimezone()
    except (ValueError, OverflowError, OSError) as exc:
        raise CameraQError("invalid_scheduled_start", "Choose a valid start and duration.") from exc


def local_label(instant: datetime, now: datetime) -> str:
    local = instant.astimezone()
    days = (local.date() - now.astimezone().date()).days
    day = {0: "Today", 1: "Tomorrow"}.get(days, local.strftime("%b %d, %Y"))
    return f"{day} · {local:%H:%M:%S %Z}"
