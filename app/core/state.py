"""Vehicle state manager - manages state for all vehicles in memory."""

import asyncio
import logging
import threading
from datetime import datetime, timezone
from typing import Any

from .ring_buffer import VehicleState

logger = logging.getLogger(__name__)


class VehicleStateManager:
    """
    Manages in-memory state for all vehicles.

    Thread-safe, async-compatible. Uses per-vehicle locks to allow
    concurrent updates across different vehicles.

    Usage:
        manager = VehicleStateManager()
        manager.update_state("vehicle-001", {"speed": 85})
        state = manager.get_state("vehicle-001")
    """

    def __init__(self):
        """Initialize the state manager."""
        self._vehicles: dict[str, VehicleState] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._global_lock = threading.RLock()

    def _get_lock(self, vehicle_id: str) -> asyncio.Lock:
        """Get or create a lock for a vehicle."""
        with self._global_lock:
            if vehicle_id not in self._locks:
                self._locks[vehicle_id] = asyncio.Lock()
            return self._locks[vehicle_id]

    async def get_lock(self, vehicle_id: str) -> asyncio.Lock:
        """Async-safe lock acquisition."""
        return self._get_lock(vehicle_id)

    def register_vehicle(
        self,
        vehicle_id: str,
        field_ttls: dict[str, int] | None = None,
        window_config: dict[str, dict[str, int]] | None = None,
    ) -> VehicleState:
        """
        Register a vehicle with custom configuration.

        Args:
            vehicle_id: Unique vehicle identifier
            field_ttls: Per-field TTL config
            window_config: Window sizes per field

        Returns:
            The registered VehicleState
        """
        with self._global_lock:
            if vehicle_id not in self._vehicles:
                self._vehicles[vehicle_id] = VehicleState(
                    vehicle_id=vehicle_id,
                    field_ttls=field_ttls,
                    window_config=window_config,
                )
                logger.info(f"Registered vehicle: {vehicle_id}")
            return self._vehicles[vehicle_id]

    def get_or_create_vehicle(
        self,
        vehicle_id: str,
        field_ttls: dict[str, int] | None = None,
        window_config: dict[str, dict[str, int]] | None = None,
    ) -> VehicleState:
        """
        Get existing vehicle or create new one with defaults.

        Args:
            vehicle_id: Unique vehicle identifier
            field_ttls: Per-field TTL config (only used if creating new)
            window_config: Window sizes per field (only used if creating new)

        Returns:
            VehicleState instance
        """
        with self._global_lock:
            if vehicle_id not in self._vehicles:
                return self.register_vehicle(vehicle_id, field_ttls, window_config)
            return self._vehicles[vehicle_id]

    def configure_vehicle(
        self,
        vehicle_id: str,
        field_ttls: dict[str, int] | None = None,
        window_config: dict[str, dict[str, int]] | None = None,
    ) -> VehicleState:
        """Register a vehicle or add configuration to an existing vehicle."""
        with self._global_lock:
            state = self.get_or_create_vehicle(vehicle_id, field_ttls, window_config)
            state.configure(field_ttls=field_ttls, window_config=window_config)
            return state

    async def update_state(
        self,
        vehicle_id: str,
        payload: dict[str, Any],
        timestamp: datetime | None = None,
        field_timestamps: dict[str, datetime] | None = None,
    ) -> None:
        """
        Update vehicle state with new telemetry.

        Args:
            vehicle_id: Vehicle identifier
            payload: Field values to update
            timestamp: Event timestamp
        """
        async with self._get_lock(vehicle_id):
            state = self.get_or_create_vehicle(vehicle_id)
            state.update(payload, timestamp, field_timestamps=field_timestamps)

    def get_state(self, vehicle_id: str) -> dict[str, Any] | None:
        """
        Get current state snapshot for a vehicle.

        Returns:
            Dict of field -> value, or None if vehicle not found
        """
        state = self._vehicles.get(vehicle_id)
        return state.get_state() if state else None

    def get_snapshot(self, vehicle_id: str) -> dict[str, Any] | None:
        """Return values plus timestamps and freshness for API consumers."""
        state = self._vehicles.get(vehicle_id)
        if state is None:
            return None

        values = state.get_state()
        last_updates = state.get_last_updates()
        return {
            "current_state": values,
            "last_updates": {
                field: timestamp.isoformat()
                for field, timestamp in last_updates.items()
            },
            "field_freshness": {
                field: not state.is_stale(field)
                for field in values
            },
            "field_ttls": state.get_field_ttls(),
        }

    def get_windows(
        self,
        vehicle_id: str,
        fields: list[str] | None = None,
    ) -> dict[str, dict[str, list[float]]]:
        """Return current window values for a vehicle."""
        state = self._vehicles.get(vehicle_id)
        return state.get_windows(fields) if state else {}

    def is_field_stale(self, vehicle_id: str, field: str, ttl: int | None = None) -> bool:
        """Check if a field is stale for a vehicle."""
        state = self._vehicles.get(vehicle_id)
        return state.is_stale(field, ttl) if state else True

    def get_all_vehicle_ids(self) -> list[str]:
        """Get list of all registered vehicle IDs."""
        with self._global_lock:
            return list(self._vehicles.keys())

    def get_stats(self) -> dict[str, Any]:
        """Get statistics about the state manager."""
        with self._global_lock:
            return {
                "vehicle_count": len(self._vehicles),
                "vehicle_ids": list(self._vehicles.keys()),
            }

    async def snapshot_all(self) -> dict[str, dict[str, Any]]:
        """
        Create a snapshot of all vehicle states.

        Returns:
            Dict of vehicle_id -> state snapshot
        """
        result = {}
        with self._global_lock:
            for vehicle_id, state in self._vehicles.items():
                result[vehicle_id] = {
                    "current_state": state.get_state(),
                    "last_updates": {
                        field: timestamp.isoformat()
                        for field, timestamp in state.get_last_updates().items()
                    },
                }
        return result

    def clear(self) -> None:
        """Clear all vehicle states."""
        with self._global_lock:
            self._vehicles.clear()
            self._locks.clear()
            logger.info("Cleared all vehicle states")


# Global singleton instance
_state_manager: VehicleStateManager | None = None


def get_state_manager() -> VehicleStateManager:
    """Get the global state manager instance."""
    global _state_manager
    if _state_manager is None:
        _state_manager = VehicleStateManager()
    return _state_manager


def init_state_manager() -> VehicleStateManager:
    """Initialize the global state manager."""
    global _state_manager
    _state_manager = VehicleStateManager()
    return _state_manager
