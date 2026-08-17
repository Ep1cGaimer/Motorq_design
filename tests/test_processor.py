"""Tests for the queue processor."""

import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.core.processor import QueueProcessor
from app.telemetry.models import MergedPacket, TelemetryPacket
from app.telemetry.ordering import init_queue, get_queue


@pytest.fixture
def reset_queue():
    """Reset the global queue before each test."""
    from app.telemetry import ordering as ordering_module

    ordering_module._queue = None
    init_queue(offset_seconds=0.5, max_size=1000)
    yield
    ordering_module._queue = None


class TestQueueProcessor:
    """Tests for QueueProcessor."""

    @pytest.mark.asyncio
    async def test_process_merged_packet(self, reset_queue):
        """Process a merged packet."""
        processed = []

        async def on_process(packet: MergedPacket):
            processed.append(packet)

        proc = QueueProcessor(on_process=on_process, poll_interval=0.01)

        # Add packet that's ready (offset passed)
        queue = get_queue()
        old_ts = datetime.now(timezone.utc) - timedelta(seconds=2)
        queue.add(TelemetryPacket(
            vehicle_id="vehicle-001",
            timestamp=old_ts,
            payload={"speed": 85.0},
        ))

        # Process once
        count = await proc._process_ready()

        assert count == 1
        assert len(processed) == 1
        assert processed[0].vehicle_id == "vehicle-001"

    @pytest.mark.asyncio
    async def test_process_batch_merged(self, reset_queue):
        """Process multiple merged packets."""
        processed = []

        async def on_process(packet: MergedPacket):
            processed.append(packet)

        proc = QueueProcessor(on_process=on_process, poll_interval=0.01)

        # Add multiple ready packets
        queue = get_queue()
        old_ts = datetime.now(timezone.utc) - timedelta(seconds=2)

        for i in range(10):
            queue.add(TelemetryPacket(
                vehicle_id=f"vehicle-{i}",
                timestamp=old_ts,
                payload={"speed": float(i)},
            ))

        # Process
        count = await proc._process_ready()

        assert count == 10
        assert len(processed) == 10

    @pytest.mark.asyncio
    async def test_drain_empty_queue(self, reset_queue):
        """Drain empty queue."""
        proc = QueueProcessor(poll_interval=0.01)

        count = await proc.drain()

        assert count == 0

    @pytest.mark.asyncio
    async def test_start_stop(self, reset_queue):
        """Start and stop the processor."""
        processed = []

        async def on_process(packet: MergedPacket):
            processed.append(packet)

        proc = QueueProcessor(on_process=on_process, poll_interval=0.01)

        # Add ready packets
        queue = get_queue()
        old_ts = datetime.now(timezone.utc) - timedelta(seconds=2)
        for i in range(5):
            queue.add(TelemetryPacket(
                vehicle_id=f"vehicle-{i}",
                timestamp=old_ts,
                payload={"speed": float(i)},
            ))

        # Start processor
        await proc.start()
        await asyncio.sleep(0.2)  # Let it run

        # Stop processor
        await proc.stop()

        # Should have processed packets
        assert proc.processed_count > 0

    @pytest.mark.asyncio
    async def test_processed_count(self, reset_queue):
        """Track processed count."""
        processed = []

        async def on_process(packet: MergedPacket):
            processed.append(packet)

        proc = QueueProcessor(on_process=on_process, poll_interval=0.01)

        # Add packets
        queue = get_queue()
        old_ts = datetime.now(timezone.utc) - timedelta(seconds=2)
        for i in range(15):
            queue.add(TelemetryPacket(
                vehicle_id=f"vehicle-{i}",
                timestamp=old_ts,
                payload={"speed": float(i)},
            ))

        # Drain
        count = await proc.drain()

        assert proc.processed_count == count
        assert proc.processed_count == 15

    @pytest.mark.asyncio
    async def test_waiting_packets_not_processed(self, reset_queue):
        """Packets that haven't passed offset should not be processed."""
        processed = []

        async def on_process(packet: MergedPacket):
            processed.append(packet)

        proc = QueueProcessor(on_process=on_process, poll_interval=0.01)

        # Add recent packet (offset not passed)
        queue = get_queue()
        queue.add(TelemetryPacket(
            vehicle_id="vehicle-001",
            timestamp=datetime.now(timezone.utc),  # Now - not old enough
            payload={"speed": 85.0},
        ))

        # Process - should be 0
        count = await proc._process_ready()
        assert count == 0

        # Wait for offset
        await asyncio.sleep(0.6)

        # Now should process
        count = await proc._process_ready()
        assert count == 1