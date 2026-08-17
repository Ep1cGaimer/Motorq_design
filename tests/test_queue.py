"""Tests for the VehicleQueues (packet ordering and merging)."""

import time
from datetime import datetime, timedelta, timezone

import pytest

from app.telemetry.models import TelemetryPacket
from app.telemetry.ordering import VehicleQueues


@pytest.fixture
def queue():
    """Create a fresh queue with small offset for testing."""
    return VehicleQueues(offset_seconds=2.0, max_size=100)


def make_packet(vehicle_id: str, timestamp: datetime | None = None, payload: dict = None) -> TelemetryPacket:
    """Helper to create a test packet."""
    return TelemetryPacket(
        vehicle_id=vehicle_id,
        timestamp=timestamp or datetime.now(timezone.utc),
        payload=payload or {"speed": 85.0},
    )


def make_packet_seconds_ago(seconds: float) -> TelemetryPacket:
    """Create packet with timestamp N seconds ago."""
    ts = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    return TelemetryPacket(
        vehicle_id="test-vehicle",
        timestamp=ts,
        payload={"speed": 85.0},
    )


class TestVehicleQueuesBasic:
    """Basic tests for VehicleQueues."""

    def test_empty_queue(self, queue):
        """Queue should start empty."""
        assert queue.is_empty()
        assert queue.size() == 0

    def test_add_single_packet(self, queue):
        """Adding one packet increases size."""
        packet = make_packet("vehicle-001")
        result = queue.add(packet)

        assert result is True
        assert queue.size() == 1
        assert not queue.is_empty()

    def test_add_rejects_when_full(self):
        """Queue should reject when max size reached."""
        small_queue = VehicleQueues(offset_seconds=2.0, max_size=2)
        queue_small = VehicleQueues(offset_seconds=2.0, max_size=2)

        # Fill it up
        queue_small.add(make_packet("v1"))
        queue_small.add(make_packet("v2"))

        # Third should fail
        result = queue_small.add(make_packet("v3"))
        assert result is False

    def test_get_next_vehicle_empty(self, queue):
        """get_next_vehicle returns None when empty."""
        assert queue.get_next_vehicle() is None

    def test_get_next_vehicle(self, queue):
        """get_next_vehicle returns first vehicle."""
        queue.add(make_packet("vehicle-001"))
        queue.add(make_packet("vehicle-002"))

        assert queue.get_next_vehicle() == "vehicle-001"


class TestPacketOrdering:
    """Tests for packet ordering by timestamp."""

    def test_heap_orders_by_timestamp(self, queue):
        """Heap should order packets by timestamp (oldest first)."""
        now = datetime.now(timezone.utc)

        # Add in reverse order
        queue.add(make_packet("v1", timestamp=now - timedelta(seconds=10)))  # oldest
        queue.add(make_packet("v2", timestamp=now - timedelta(seconds=5)))
        queue.add(make_packet("v3", timestamp=now))  # newest

        # First vehicle should be v1 (oldest)
        assert queue.get_next_vehicle() == "v1"

    def test_different_vehicles_sorted(self, queue):
        """Different vehicles should be sorted independently."""
        now = datetime.now(timezone.utc)

        queue.add(make_packet("late", timestamp=now))
        queue.add(make_packet("early", timestamp=now - timedelta(seconds=10)))

        # Early should be next
        assert queue.get_next_vehicle() == "early"


class TestPayloadMerging:
    """Tests for in-place payload merging."""

    def test_merges_multiple_packets_same_vehicle(self, queue):
        """Multiple packets for same vehicle should merge."""
        now = datetime.now(timezone.utc)

        # Add multiple packets for same vehicle
        queue.add(make_packet("vehicle-001", timestamp=now, payload={"speed": 85}))
        queue.add(make_packet("vehicle-001", timestamp=now, payload={"odo": 15000}))

        # Size should be 2 (two packets in heap)
        assert queue.size() == 2

        # After offset passes, merged packet should have both fields
        time.sleep(2.1)

        ready = queue.get_ready()
        assert len(ready) == 1
        assert ready[0].vehicle_id == "vehicle-001"
        assert "speed" in ready[0].payload
        assert "odo" in ready[0].payload
        assert ready[0].packet_count == 2
        assert len(ready[0].raw_packets) == 2
        assert {
            raw_packet["source_event_id"]
            for raw_packet in ready[0].raw_packets
        } == set(ready[0].event_ids)

    def test_merge_removes_newer_packets_from_heap(self):
        """Packets selected inside a merge window must not remain queued."""
        offset = 5.0
        queue = VehicleQueues(offset_seconds=offset)
        root_timestamp = datetime.now(timezone.utc) - timedelta(seconds=offset + 0.1)

        queue.add(make_packet(
            "vehicle-001",
            timestamp=root_timestamp,
            payload={"speed": 85},
        ))
        queue.add(make_packet(
            "vehicle-001",
            timestamp=root_timestamp + timedelta(seconds=offset - 1),
            payload={"engine_temp": 92},
        ))

        ready = queue.get_ready()

        assert len(ready) == 1
        assert ready[0].packet_count == 2
        assert queue.size() == 0

    def test_different_vehicles_not_merged(self, queue):
        """Packets for different vehicles should not merge."""
        now = datetime.now(timezone.utc)

        queue.add(make_packet("vehicle-001", timestamp=now, payload={"speed": 85}))
        queue.add(make_packet("vehicle-002", timestamp=now, payload={"temp": 92}))

        # After offset passes
        time.sleep(2.1)

        ready = queue.get_ready()
        assert len(ready) == 2

        speeds = [r for r in ready if "speed" in r.payload]
        temps = [r for r in ready if "temp" in r.payload]
        assert len(speeds) == 1
        assert len(temps) == 1

    def test_late_packet_does_not_overwrite_newer_field(self):
        """Out-of-order delivery must preserve the newest timestamped value."""
        queue = VehicleQueues(offset_seconds=0.1)
        now = datetime.now(timezone.utc)

        queue.add(make_packet("vehicle-001", timestamp=now, payload={"speed": 82}))
        queue.add(make_packet(
            "vehicle-001",
            timestamp=now - timedelta(seconds=1),
            payload={"speed": 78},
        ))

        time.sleep(0.2)
        ready = queue.get_ready()

        assert len(ready) == 1
        assert ready[0].payload["speed"] == 78

        time.sleep(0.2)
        next_ready = queue.get_ready()
        assert len(next_ready) == 1
        assert next_ready[0].payload["speed"] == 82


class TestOffsetBasedProcessing:
    """Tests for offset-based processing."""

    def test_does_not_pop_before_offset(self):
        """Packets should not be popped before offset passes."""
        queue = VehicleQueues(offset_seconds=5.0)

        # Add packet with recent timestamp
        packet = make_packet_seconds_ago(1)  # 1 second ago
        queue.add(packet)

        # Should NOT be ready yet (offset is 5s)
        ready = queue.get_ready()
        assert len(ready) == 0

        # Packet should still be in queue
        assert queue.size() == 1

    def test_pops_after_offset(self):
        """Packets should be popped after offset passes."""
        queue = VehicleQueues(offset_seconds=1.0)

        # Add packet that is older than offset
        packet = make_packet_seconds_ago(2)  # 2 seconds ago (offset is 1s)
        queue.add(packet)

        # Should be ready
        ready = queue.get_ready()
        assert len(ready) == 1

        # Queue should be empty now
        assert queue.is_empty()

    def test_multiple_vehicles_ready_at_once(self):
        """Multiple vehicles can be ready at the same time."""
        queue = VehicleQueues(offset_seconds=1.0)

        # Add old packets for multiple vehicles
        queue.add(make_packet_seconds_ago(2))  # vehicle-001
        queue.add(TelemetryPacket(vehicle_id="vehicle-002", timestamp=datetime.now(timezone.utc) - timedelta(seconds=2), payload={"temp": 90}))

        ready = queue.get_ready()
        assert len(ready) == 2

    def test_offset_configuration(self):
        """Offset should be configurable."""
        # With 1s offset
        fast_queue = VehicleQueues(offset_seconds=1.0)
        fast_queue.add(make_packet_seconds_ago(1.5))

        time.sleep(0.6)
        ready = fast_queue.get_ready()
        # May or may not be ready depending on timing

        # With 10s offset - same packet should NOT be ready
        slow_queue = VehicleQueues(offset_seconds=10.0)
        slow_queue.add(make_packet_seconds_ago(2))
        ready = slow_queue.get_ready()
        assert len(ready) == 0


class TestGetWaitingVehicles:
    """Tests for get_waiting_vehicles."""

    def test_no_waiting_vehicles(self, queue):
        """Empty queue has no waiting vehicles."""
        assert queue.get_waiting_vehicles() == []

    def test_unique_vehicle_ids(self, queue):
        """Should return unique vehicle IDs."""
        queue.add(make_packet("vehicle-001"))
        queue.add(make_packet("vehicle-001"))
        queue.add(make_packet("vehicle-002"))

        waiting = queue.get_waiting_vehicles()
        assert len(waiting) == 2
        assert "vehicle-001" in waiting
        assert "vehicle-002" in waiting


class TestClear:
    """Tests for clear method."""

    def test_clear_removes_all(self, queue):
        """Clear should remove all packets and states."""
        queue.add(make_packet("v1"))
        queue.add(make_packet("v2"))

        queue.clear()

        assert queue.is_empty()
        assert queue.size() == 0


class TestPerformance:
    """Performance tests."""

    def test_large_queue(self):
        """Should handle large number of packets."""
        queue = VehicleQueues(offset_seconds=0.1, max_size=10000)

        start = time.time()
        for i in range(5000):
            # Different vehicles so they don't merge
            packet = TelemetryPacket(
                vehicle_id=f"vehicle-{i}",
                timestamp=datetime.now(timezone.utc) - timedelta(seconds=10),
                payload={"speed": 85.0},
            )
            queue.add(packet)
        add_time = time.time() - start

        # Adding should be fast
        assert add_time < 2.0

        # Get ready should return all (5000 different vehicles)
        ready = queue.get_ready()
        assert len(ready) == 5000

    def test_merging_performance(self):
        """Merging many packets for same vehicle should be fast."""
        queue = VehicleQueues(offset_seconds=0.1)

        start = time.time()
        for i in range(1000):
            queue.add(TelemetryPacket(
                vehicle_id="vehicle-001",
                timestamp=datetime.now(timezone.utc),
                payload={f"field_{i % 10}": i},
            ))
        add_time = time.time() - start

        # Adding 1000 packets should be fast
        assert add_time < 1.0

        # Verify merging worked
        time.sleep(0.2)
        ready = queue.get_ready()
        assert len(ready) == 1
        assert ready[0].packet_count == 1000
