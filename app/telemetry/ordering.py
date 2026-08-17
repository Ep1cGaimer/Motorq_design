"""Packet ordering and merging - per-vehicle queues with heap-based ordering."""

import heapq
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .models import MergedPacket, TelemetryPacket, VehicleMergedState


@dataclass(order=True)
class _QueuedPacket:
    """Internal heap item for packet ordering."""

    timestamp: float = field(compare=True)  # Unix timestamp for sorting
    enqueue_time: int = field(compare=True)  # Tiebreaker for same timestamp
    vehicle_id: str = field(compare=False)
    payload: dict[str, Any] = field(compare=False)
    event_id: str = field(compare=False)
    ingested_at: float = field(compare=False)


@dataclass(frozen=True)
class DeadLetter:
    """A merged batch that exceeded the processor retry budget."""

    batch_id: str
    vehicle_id: str
    event_ids: tuple[str, ...]
    error: str
    failed_at: float


def _packet_to_heap_item(packet: TelemetryPacket) -> _QueuedPacket:
    """Convert TelemetryPacket to heap item."""
    return _QueuedPacket(
        timestamp=packet.timestamp.timestamp(),
        enqueue_time=time.time_ns(),
        vehicle_id=packet.vehicle_id,
        payload=packet.payload,
        event_id=packet.resolved_event_id(),
        ingested_at=time.time(),
    )


class VehicleQueues:
    """
    Per-vehicle packet queue with heap-based ordering and in-place merging.

    Two data structures working together:
    1. HEAP - Orders packets by timestamp for processing order
    2. MAP - Per-vehicle merged state (updated in-place, no pop needed)

    Flow:
    - Packet arrives → insert into heap (ordering) + merge into map (state)
    - Processor checks heap front
    - If oldest < (now - offset) → ready to process
    - Map already has merged state → return MergedPacket, clear from map

    Usage:
        queues = VehicleQueues(offset_seconds=5)
        queues.add(packet)
        ready = queues.get_ready()  # Returns list of MergedPacket
    """

    def __init__(self, offset_seconds: float = 5.0, max_size: int = 100_000):
        """
        Initialize the vehicle queues.

        Args:
            offset_seconds: Time to wait before processing (allows late arrivals)
            max_size: Maximum packets to hold in queue (backpressure)
        """
        self._offset_seconds = offset_seconds
        self._max_size = max_size

        # Heap for ordering (sorted by timestamp)
        self._heap: list[_QueuedPacket] = []
        self._heap_lock = threading.Lock()

        # Map for in-place merging (vehicle_id → merged state)
        self._vehicle_states: dict[str, VehicleMergedState] = {}
        # Keep packet membership so a vehicle can have multiple merge windows
        # in flight.  The state map is a fast merged view; this list is used
        # when an older window is emitted and newer packets must remain queued.
        self._vehicle_packets: dict[str, list[_QueuedPacket]] = {}
        self._in_flight: dict[str, list[_QueuedPacket]] = {}
        self._accepted_event_ids: set[str] = set()
        self._dead_letters: list[DeadLetter] = []

        # Counter for tiebreaker (same timestamp)
        self._enqueue_counter = 0

    def add(self, packet: TelemetryPacket) -> bool:
        """
        Add a packet to the queue.

        Does two things:
        1. Merge payload into vehicle's merged state (map)
        2. Insert into heap for ordering (heap)

        Args:
            packet: TelemetryPacket to add

        Returns:
            True if added, False if queue is full (backpressure)
        """
        with self._heap_lock:
            # Check backpressure
            if len(self._heap) >= self._max_size:
                return False

            event_id = packet.resolved_event_id()
            if event_id in self._accepted_event_ids:
                return False

            self._enqueue_counter += 1

            # === MAP: Merge into vehicle state ===
            if packet.vehicle_id not in self._vehicle_states:
                self._vehicle_states[packet.vehicle_id] = VehicleMergedState(
                    payload={},
                    first_timestamp=packet.timestamp,
                    packet_count=0,
                )

            state = self._vehicle_states[packet.vehicle_id]
            for field_name, value in packet.payload.items():
                previous_timestamp = state.field_timestamps.get(field_name)
                if (
                    previous_timestamp is None
                    or packet.timestamp >= previous_timestamp
                ):
                    state.payload[field_name] = value
                    state.field_timestamps[field_name] = packet.timestamp
            state.first_timestamp = min(state.first_timestamp, packet.timestamp)
            state.packet_count += 1

            # === HEAP: Insert for ordering ===
            item = _QueuedPacket(
                timestamp=packet.timestamp.timestamp(),
                enqueue_time=self._enqueue_counter,
                vehicle_id=packet.vehicle_id,
                payload=packet.payload,
                event_id=event_id,
                ingested_at=time.time(),
            )
            heapq.heappush(self._heap, item)
            self._vehicle_packets.setdefault(packet.vehicle_id, []).append(item)
            self._accepted_event_ids.add(event_id)

            return True

    def get_ready(self) -> list[MergedPacket]:
        
        """
        Get all packets that are ready to process.

        A packet is ready when its timestamp is older than (now - offset).
        The vehicle's state is already merged via the map.

        Returns:
            List of MergedPacket ready for processing
        """
        ready = []
        now = time.time()
        cutoff = now - self._offset_seconds

        with self._heap_lock:
            # The heap contains one entry per packet, while the map contains
            # one merged state per vehicle.  Collect ready vehicle roots first
            # so each vehicle emits once per merge window.
            ready_roots: dict[str, float] = {}
            popped_items: list[_QueuedPacket] = []

            while self._heap and self._heap[0].timestamp < cutoff:
                item = heapq.heappop(self._heap)
                popped_items.append(item)
                ready_roots.setdefault(item.vehicle_id, item.timestamp)

            if ready_roots:
                selected_items: list[_QueuedPacket] = []
                selected_keys: set[int] = set()

                for vehicle_id, root_timestamp in ready_roots.items():
                    # Packets within the configured offset of the oldest
                    # packet are merged.  Later packets remain queued for a
                    # subsequent processing window.
                    merge_until = root_timestamp + self._offset_seconds
                    pending = self._vehicle_packets.get(vehicle_id, [])
                    selected = [
                        item for item in pending
                        if item.timestamp <= merge_until
                    ]
                    selected.sort(key=lambda item: (item.timestamp, item.enqueue_time))
                    selected_items.extend(selected)
                    selected_keys.update(item.enqueue_time for item in selected)

                    remaining = [
                        item for item in pending
                        if item.enqueue_time not in selected_keys
                    ]
                    if remaining:
                        self._vehicle_packets[vehicle_id] = remaining
                        self._vehicle_states[vehicle_id] = self._merge_items(
                            vehicle_id,
                            remaining,
                        )
                    else:
                        self._vehicle_packets.pop(vehicle_id, None)
                        self._vehicle_states.pop(vehicle_id, None)

                # A merge window may include packets that were newer than the
                # readiness cutoff.  Those packets are selected from
                # ``_vehicle_packets`` even though they were still in the
                # heap, so remove selected items from both collections.  If
                # they remain in the heap, the next poll re-pops entries that
                # no longer have pending vehicle state and the queue stalls.
                self._heap = [
                    item
                    for item in self._heap
                    if item.enqueue_time not in selected_keys
                ]
                self._heap.extend(
                    item
                    for item in popped_items
                    if item.enqueue_time not in selected_keys
                )
                heapq.heapify(self._heap)

                by_vehicle: dict[str, list[_QueuedPacket]] = {}
                for item in selected_items:
                    by_vehicle.setdefault(item.vehicle_id, []).append(item)

                for vehicle_id, items in by_vehicle.items():
                    state = self._merge_items(vehicle_id, items)
                    if state:
                        ready.append(MergedPacket(
                            vehicle_id=vehicle_id,
                            timestamp=state.first_timestamp,
                            payload=dict(state.payload),
                            packet_count=state.packet_count,
                            field_timestamps=dict(state.field_timestamps),
                            event_ids=[item.event_id for item in items],
                            batch_id=f"{vehicle_id}:{uuid.uuid4().hex}",
                            ingested_at=datetime.fromtimestamp(
                                max(item.ingested_at for item in items),
                                tz=timezone.utc,
                            ),
                            raw_packets=[
                                {
                                    "vehicle_id": item.vehicle_id,
                                    "timestamp": datetime.fromtimestamp(
                                        item.timestamp,
                                        tz=timezone.utc,
                                    ),
                                    "server_time": datetime.fromtimestamp(
                                        item.ingested_at,
                                        tz=timezone.utc,
                                    ),
                                    "payload": dict(item.payload),
                                    "source_event_id": item.event_id,
                                }
                                for item in items
                            ],
                        ))

                        self._in_flight[ready[-1].batch_id] = list(items)

        return ready

    @staticmethod
    def _merge_items(
        vehicle_id: str,
        items: list[_QueuedPacket],
    ) -> VehicleMergedState:
        """Merge a timestamp-ordered packet collection for one vehicle."""
        ordered = sorted(items, key=lambda item: (item.timestamp, item.enqueue_time))
        first_timestamp = datetime.fromtimestamp(
            ordered[0].timestamp,
            tz=timezone.utc,
        )
        state = VehicleMergedState(
            payload={},
            first_timestamp=first_timestamp,
            packet_count=len(ordered),
        )
        for item in ordered:
            timestamp = datetime.fromtimestamp(item.timestamp, tz=timezone.utc)
            for field_name, value in item.payload.items():
                previous_timestamp = state.field_timestamps.get(field_name)
                if previous_timestamp is None or timestamp >= previous_timestamp:
                    state.payload[field_name] = value
                    state.field_timestamps[field_name] = timestamp
        return state

    def ack(self, packet: MergedPacket) -> bool:
        """Acknowledge a successfully processed merged batch."""
        with self._heap_lock:
            return self._in_flight.pop(packet.batch_id, None) is not None

    def requeue(self, packet: MergedPacket) -> bool:
        """Return a failed batch to the heap without changing its event IDs."""
        with self._heap_lock:
            items = self._in_flight.pop(packet.batch_id, None)
            if not items:
                return False

            for item in items:
                heapq.heappush(self._heap, item)
                self._vehicle_packets.setdefault(item.vehicle_id, []).append(item)

            for vehicle_id, pending in self._vehicle_packets.items():
                self._vehicle_states[vehicle_id] = self._merge_items(vehicle_id, pending)
            return True

    def dead_letter(self, packet: MergedPacket, error: str) -> bool:
        """Remove a permanently failed batch and retain an operator-visible record."""
        with self._heap_lock:
            items = self._in_flight.pop(packet.batch_id, None)
            if not items:
                return False
            self._dead_letters.append(DeadLetter(
                batch_id=packet.batch_id,
                vehicle_id=packet.vehicle_id,
                event_ids=tuple(packet.event_ids),
                error=error,
                failed_at=time.time(),
            ))
            return True

    def has_event_id(self, event_id: str) -> bool:
        """Return whether an event has already been accepted by this process."""
        with self._heap_lock:
            return event_id in self._accepted_event_ids

    def dead_letter_count(self) -> int:
        """Return the number of batches retained in the dead-letter store."""
        with self._heap_lock:
            return len(self._dead_letters)

    def get_metrics(self) -> dict[str, int]:
        """Return queue, in-flight, and failure metrics for health endpoints."""
        with self._heap_lock:
            return {
                "queued": len(self._heap),
                "in_flight": len(self._in_flight),
                "dead_letters": len(self._dead_letters),
            }

    def size(self) -> int:
        """Return number of packets in queue."""
        with self._heap_lock:
            return len(self._heap)

    def is_empty(self) -> bool:
        """Return True if queue is empty."""
        with self._heap_lock:
            return len(self._heap) == 0

    def get_waiting_vehicles(self) -> list[str]:
        """Get list of vehicle IDs with packets waiting."""
        with self._heap_lock:
            # Get unique vehicle IDs from heap
            return list(set(item.vehicle_id for item in self._heap))

    def get_next_vehicle(self) -> str | None:
        """Get the vehicle ID of the next packet to be processed."""
        with self._heap_lock:
            if self._heap:
                return self._heap[0].vehicle_id
            return None

    def clear(self) -> None:
        """Clear all queued packets and vehicle states."""
        with self._heap_lock:
            self._heap.clear()
            self._vehicle_states.clear()
            self._vehicle_packets.clear()
            self._in_flight.clear()
            self._accepted_event_ids.clear()
            self._dead_letters.clear()


# Global instance
_queue: VehicleQueues | None = None


def get_queue() -> VehicleQueues:
    """Get the global VehicleQueues instance."""
    global _queue
    if _queue is None:
        from app.config import get_settings
        settings = get_settings()
        _queue = VehicleQueues(
            offset_seconds=settings.packet_offset_seconds,
            max_size=settings.max_queue_size,
        )
    return _queue


def init_queue(offset_seconds: float = 5.0, max_size: int = 100_000) -> VehicleQueues:
    """Initialize the global VehicleQueues instance."""
    global _queue
    _queue = VehicleQueues(offset_seconds=offset_seconds, max_size=max_size)
    return _queue
