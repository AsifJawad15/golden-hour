"""City time and real time, and how to go from one to the other.

The city's clock starts at `starts_at` and runs `seconds_per_minute` real seconds for
each city minute. It is the same arithmetic everywhere, so it lives in one place.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.infrastructure.city.mapping import CITY_TIMEZONE
from app.infrastructure.db.tables import Run


class ClockNotRunning(Exception):
    """The run has no clock yet: not every bank is connected."""


@dataclass(frozen=True, slots=True)
class CityClock:
    """The clock of one run."""

    starts_at: datetime
    ends_at: datetime
    started: datetime  # real time at the moment of starts_at
    seconds_per_minute: float

    @classmethod
    def of(cls, run: Run) -> "CityClock":
        """The clock of a run that has started. Raises ClockNotRunning before that."""
        if not (run.starts_at and run.ends_at and run.clock_started_at and run.seconds_per_minute):
            raise ClockNotRunning(run.city_run_id)
        # The database returns UTC. Bank rules such as "after 22:00" mean the city's own hours.
        return cls(
            run.starts_at.astimezone(CITY_TIMEZONE),
            run.ends_at.astimezone(CITY_TIMEZONE),
            run.clock_started_at,
            run.seconds_per_minute,
        )

    def now(self) -> datetime:
        """City time now. It stands still before the run starts and after it ends."""
        return min(max(self.city_time_at(datetime.now(UTC)), self.starts_at), self.ends_at)

    def city_time_at(self, real: datetime) -> datetime:
        """What the city's clock shows at a real moment."""
        seconds = (real - self.started).total_seconds()
        return self.starts_at + timedelta(minutes=seconds / self.seconds_per_minute)

    def real_time_at(self, city: datetime) -> datetime:
        """The real moment at which the city's clock shows this time."""
        minutes = (city - self.starts_at).total_seconds() / 60
        return self.started + self.real_duration(minutes)

    def real_duration(self, city_minutes: float) -> timedelta:
        """How long that many city minutes really take."""
        return timedelta(seconds=city_minutes * self.seconds_per_minute)


def city_now(run: Run) -> datetime:
    """City time now, with its +06:00 offset."""
    return CityClock.of(run).now()
