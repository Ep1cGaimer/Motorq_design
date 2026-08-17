"""Tests for ring buffer implementation."""

import time
from datetime import datetime, timedelta, timezone

import pytest

from app.core.ring_buffer import RingBuffer, WindowState, VehicleState


class TestRingBuffer:
    """Tests for RingBuffer."""

    def test_append_single(self):
        """Append a single value."""
        buffer = RingBuffer(capacity=5)
        buffer.append(85.0)

        assert buffer.get_values() == [85.0]
        assert not buffer.is_empty()

    def test_append_multiple(self):
        """Append multiple values."""
        buffer = RingBuffer(capacity=5)
        for i in range(5):
            buffer.append(float(i))

        assert len(buffer.get_values()) == 5

    def test_capacity_limit(self):
        """Buffer should overwrite oldest when full."""
        buffer = RingBuffer(capacity=3)
        buffer.append(1.0)
        buffer.append(2.0)
        buffer.append(3.0)
        buffer.append(4.0)  # Should evict 1.0

        assert buffer.get_values() == [2.0, 3.0, 4.0]

    def test_avg_single(self):
        """Average with single value."""
        buffer = RingBuffer(capacity=5)
        buffer.append(10.0)

        assert buffer.avg() == 10.0

    def test_avg_multiple(self):
        """Average with multiple values."""
        buffer = RingBuffer(capacity=5)
        buffer.append(10.0)
        buffer.append(20.0)
        buffer.append(30.0)

        assert buffer.avg() == 20.0

    def test_avg_empty(self):
        """Average of empty buffer."""
        buffer = RingBuffer(capacity=5)
        assert buffer.avg() is None

    def test_clear(self):
        """Clear buffer."""
        buffer = RingBuffer(capacity=5)
        buffer.append(1.0)
        buffer.append(2.0)
        buffer.clear()

        assert buffer.is_empty()

    def test_get_recent_by_time(self):
        """Get values within time window."""
        buffer = RingBuffer(capacity=10)
        now = datetime.now(timezone.utc)

        buffer.append(1.0, now - timedelta(seconds=10))
        buffer.append(2.0, now - timedelta(seconds=5))
        buffer.append(3.0, now)

        # Get values from last 6 seconds
        recent = buffer.get_recent(6)
        assert 3.0 in recent
        assert 2.0 in recent
        # 1.0 should be excluded

    def test_avg_recent(self):
        """Average of recent values."""
        buffer = RingBuffer(capacity=10)
        now = datetime.now(timezone.utc)

        buffer.append(10.0, now - timedelta(seconds=10))
        buffer.append(20.0, now - timedelta(seconds=5))
        buffer.append(30.0, now)

        # Average of last 6 seconds should be (20 + 30) / 2 = 25
        avg = buffer.avg_recent(6)
        assert avg == 25.0


class TestWindowState:
    """Tests for WindowState."""

    def test_single_window(self):
        """Single window configuration."""
        window_state = WindowState({"30s": 30})
        window_state.update(85.0)

        values = window_state.get("30s")
        assert values is not None
        assert 85.0 in values

    def test_multiple_windows(self):
        """Multiple window configurations."""
        window_state = WindowState({"30s": 30, "5m": 300})
        window_state.update(85.0)

        assert window_state.get("30s") is not None
        assert window_state.get("5m") is not None

    def test_missing_window(self):
        """Get non-existent window."""
        window_state = WindowState({"30s": 30})
        assert window_state.get("nonexistent") is None

    def test_avg_per_window(self):
        """Average per window."""
        window_state = WindowState({"30s": 30})
        window_state.update(10.0)
        window_state.update(20.0)
        window_state.update(30.0)

        avg = window_state.avg("30s")
        assert avg == 20.0


class TestVehicleState:
    """Tests for VehicleState."""

    def test_basic_update(self):
        """Basic state update."""
        state = VehicleState("vehicle-001")
        state.update({"speed": 85.0, "engine_temp": 92.0})

        assert state.get("speed") == 85.0
        assert state.get("engine_temp") == 92.0

    def test_get_state(self):
        """Get full state snapshot."""
        state = VehicleState("vehicle-001")
        state.update({"speed": 85.0})

        snapshot = state.get_state()
        assert snapshot == {"speed": 85.0}

    def test_stale_check(self):
        """Check field staleness."""
        state = VehicleState("vehicle-001", field_ttls={"speed": 60})

        # Initially stale (never received)
        assert state.is_stale("speed")

        # Update and check
        state.update({"speed": 85.0})
        assert not state.is_stale("speed")

    def test_default_ttl(self):
        """Default TTL for unknown fields."""
        state = VehicleState("vehicle-001", field_ttls={"default": 30})

        # Should use default TTL
        state.update({"speed": 85.0})
        assert state.is_stale("speed", ttl=30) is False

    def test_window_buffers(self):
        """Window buffers for specific fields."""
        state = VehicleState(
            "vehicle-001",
            window_config={"speed": {"30s": 30}},
        )

        state.update({"speed": 85.0})
        state.update({"speed": 86.0})

        values = state.get_window("speed", "30s")
        assert values is not None
        assert 85.0 in values
        assert 86.0 in values

    def test_get_last_updates(self):
        """Get timestamps of last updates."""
        state = VehicleState("vehicle-001")
        state.update({"speed": 85.0})

        updates = state.get_last_updates()
        assert "speed" in updates
        assert isinstance(updates["speed"], datetime)