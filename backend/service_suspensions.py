"""Match verified service interruption windows to scheduled sailings."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Suspension:
    incident: str
    origin: int
    destination: int
    last_allowed: datetime
    end_exclusive: datetime
    known_at: datetime
    source: str

    def covers(self, origin, destination, scheduled, issued_at):
        return (
            (origin, destination) == (self.origin, self.destination)
            and self.known_at <= issued_at
            and self.last_allowed < scheduled < self.end_exclusive
        )


def suspension_for(windows, origin, destination, scheduled, issued_at):
    """Use the most recent known version of each directional interruption."""
    latest = {}
    for window in sorted(windows, key=lambda window: window.known_at, reverse=True):
        if (window.origin, window.destination) != (origin, destination):
            continue
        if window.known_at > issued_at:
            continue
        previous = latest.get(window.incident)
        if previous and window.known_at == previous.known_at and window != previous:
            raise ValueError(f"Conflicting suspension revisions for {window.incident}")
        if previous is None:
            latest[window.incident] = window

    return max(
        (
            window
            for window in latest.values()
            if window.covers(origin, destination, scheduled, issued_at)
        ),
        key=lambda window: window.known_at,
        default=None,
    )
