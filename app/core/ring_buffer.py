"""Timestamp-ordered sliding windows and per-vehicle state."""

from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


DEFAULT_WINDOW_NAME = "10s"
DEFAULT_WINDOW_SECONDS = 10


def _as_utc(timestamp: datetime | None) -> datetime:
    """Normalize a timestamp for stable ordering and comparisons."""
    value = timestamp or datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass
class RingBuffer:
    """Keep timestamped numeric values in time order."""

    capacity: int | None
    max_age_seconds: float | None = None
    values: deque[float] = field(default_factory=deque, init=False)
    timestamps: deque[datetime] = field(default_factory=deque, init=False)

    def _discard_before(self, cutoff: float) -> None:
        while self.timestamps and self.timestamps[0].timestamp() < cutoff:
            self.timestamps.popleft()
            self.values.popleft()

    def append(self, value: float, timestamp: datetime | None = None) -> None:
        """Insert a value by timestamp; equal timestamps retain arrival order."""
        ts = _as_utc(timestamp)
        timestamps = list(self.timestamps)
        index = bisect_right(timestamps, ts)
        entries = list(zip(timestamps, self.values))
        entries.insert(index, (ts, value))

        if self.capacity is not None:
            entries = entries[-self.capacity:] if self.capacity > 0 else []

        self.timestamps = deque(item[0] for item in entries)
        self.values = deque(item[1] for item in entries)

        if self.max_age_seconds is not None and self.timestamps:
            latest = self.timestamps[-1].timestamp()
            self._discard_before(latest - self.max_age_seconds)

    def get_values(self) -> list[float]:
        """Return values in timestamp order."""
        return list(self.values)

    def get_recent(self, seconds: float) -> list[float]:
        """Return values from the last ``seconds`` of wall-clock time."""
        cutoff = datetime.now(timezone.utc).timestamp() - seconds
        self._discard_before(cutoff)
        return [
            value
            for timestamp, value in zip(self.timestamps, self.values)
            if timestamp.timestamp() >= cutoff
        ]

    def avg(self) -> float | None:
        """Return the average of all retained values."""
        return sum(self.values) / len(self.values) if self.values else None

    def avg_recent(self, seconds: float) -> float | None:
        """Return the average of recent values."""
        values = self.get_recent(seconds)
        return sum(values) / len(values) if values else None

    def is_empty(self) -> bool:
        return not self.values

    def clear(self) -> None:
        self.values.clear()
        self.timestamps.clear()


class WindowState:
    """Manage multiple named time windows for one field."""

    def __init__(self, windows: dict[str, int] | None = None):
        self._windows: dict[str, RingBuffer] = {}
        self.configure(windows or {})

    def configure(self, windows: dict[str, int]) -> None:
        """Add missing windows without resetting existing history."""
        for name, seconds in windows.items():
            self._windows.setdefault(
                name,
                RingBuffer(capacity=None, max_age_seconds=float(seconds)),
            )

    def update(self, value: float, timestamp: datetime | None = None) -> None:
        for buffer in self._windows.values():
            buffer.append(value, timestamp)

    def get(self, window_name: str) -> list[float] | None:
        buffer = self._windows.get(window_name)
        if buffer is None:
            return None
        if buffer.max_age_seconds is None:
            return buffer.get_values()
        return buffer.get_recent(buffer.max_age_seconds)

    def avg(self, window_name: str) -> float | None:
        buffer = self._windows.get(window_name)
        if buffer is None:
            return None
        if buffer.max_age_seconds is None:
            return buffer.avg()
        return buffer.avg_recent(buffer.max_age_seconds)

    def snapshot(self) -> dict[str, list[float]]:
        return {
            name: self.get(name) or []
            for name in self._windows
        }


class VehicleState:
    """Current vehicle values, freshness metadata, and numeric windows."""

    def __init__(
        self,
        vehicle_id: str,
        field_ttls: dict[str, int] | None = None,
        window_config: dict[str, dict[str, int]] | None = None,
    ):
        self.vehicle_id = vehicle_id
        self._current: dict[str, Any] = {}
        self._last_updates: dict[str, datetime] = {}
        self._windows = {
            field: WindowState(windows)
            for field, windows in (window_config or {}).items()
        }

        ttl_config = dict(field_ttls or {})
        self._default_ttl = ttl_config.pop("default", 60)
        self._field_ttls = ttl_config

    def update(
        self,
        payload: dict[str, Any],
        timestamp: datetime | None = None,
        field_timestamps: dict[str, datetime] | None = None,
    ) -> None:
        """Update windows with every numeric sample and state with newest data."""
        event_timestamp = _as_utc(timestamp)
        for field, value in payload.items():
            field_timestamp = _as_utc(
                (field_timestamps or {}).get(field, event_timestamp),
            )

            if isinstance(value, (int, float)) and not isinstance(value, bool):
                window = self._windows.setdefault(field, WindowState())
                window.configure({
                    DEFAULT_WINDOW_NAME: DEFAULT_WINDOW_SECONDS,
                })
                window.update(value, field_timestamp)

            previous_timestamp = self._last_updates.get(field)
            if previous_timestamp is not None and field_timestamp <= previous_timestamp:
                continue
            self._current[field] = value
            self._last_updates[field] = field_timestamp

    def configure(
        self,
        field_ttls: dict[str, int] | None = None,
        window_config: dict[str, dict[str, int]] | None = None,
    ) -> None:
        """Add TTLs and windows without resetting existing state."""
        if field_ttls:
            configured_ttls = dict(field_ttls)
            self._default_ttl = configured_ttls.pop("default", self._default_ttl)
            self._field_ttls.update(configured_ttls)
        for field, windows in (window_config or {}).items():
            self._windows.setdefault(field, WindowState()).configure(windows)

    def get(self, field: str) -> Any | None:
        return self._current.get(field)

    def is_stale(self, field: str, ttl: int | None = None) -> bool:
        if field not in self._current:
            return True
        freshness_limit = self._field_ttls.get(field, self._default_ttl)
        freshness_limit = ttl if ttl is not None else freshness_limit
        last_update = self._last_updates.get(field)
        return (
            last_update is None
            or (datetime.now(timezone.utc) - last_update).total_seconds() > freshness_limit
        )

    def get_state(self) -> dict[str, Any]:
        return dict(self._current)

    def get_last_updates(self) -> dict[str, datetime]:
        return dict(self._last_updates)

    def get_field_ttls(self) -> dict[str, int]:
        return {"default": self._default_ttl, **self._field_ttls}

    def get_window(self, field: str, window_name: str) -> list[float] | None:
        window = self._windows.get(field)
        return window.get(window_name) if window else None

    def get_windows(
        self,
        fields: list[str] | None = None,
    ) -> dict[str, dict[str, list[float]]]:
        selected = fields if fields is not None else list(self._windows)
        return {
            field: self._windows[field].snapshot()
            for field in selected
            if field in self._windows
        }
