"""Tests for the state manager."""

import asyncio
from datetime import datetime, timezone

import pytest

from app.core.state import VehicleStateManager


@pytest.fixture
def manager():
    """Create a fresh state manager."""
    return VehicleStateManager()


class TestVehicleStateManager:
    """Tests for VehicleStateManager."""

    def test_register_vehicle(self, manager):
        """Register a new vehicle."""
        state = manager.register_vehicle(
            "vehicle-001",
            field_ttls={"speed": 30},
        )

        assert state is not None
        assert state.vehicle_id == "vehicle-001"

    def test_get_or_create_new(self, manager):
        """Get or create a new vehicle."""
        state = manager.get_or_create_vehicle("vehicle-001")

        assert state is not None
        assert state.vehicle_id == "vehicle-001"

    def test_get_or_create_existing(self, manager):
        """Get or create returns existing."""
        state1 = manager.get_or_create_vehicle("vehicle-001")
        state2 = manager.get_or_create_vehicle("vehicle-001")

        assert state1 is state2  # Same instance

    @pytest.mark.asyncio
    async def test_update_state(self, manager):
        """Update vehicle state."""
        await manager.update_state(
            "vehicle-001",
            {"speed": 85.0, "engine_temp": 92.0},
        )

        state = manager.get_state("vehicle-001")
        assert state == {"speed": 85.0, "engine_temp": 92.0}

    def test_get_state_missing(self, manager):
        """Get state for unknown vehicle."""
        state = manager.get_state("nonexistent")
        assert state is None

    def test_is_field_stale(self, manager):
        """Check if field is stale."""
        # Register vehicle and update
        manager.get_or_create_vehicle("vehicle-001")
        manager._vehicles["vehicle-001"].update({"speed": 85.0})

        assert not manager.is_field_stale("vehicle-001", "speed", ttl=60)

    def test_get_all_vehicle_ids(self, manager):
        """Get all registered vehicle IDs."""
        manager.get_or_create_vehicle("vehicle-001")
        manager.get_or_create_vehicle("vehicle-002")

        ids = manager.get_all_vehicle_ids()
        assert "vehicle-001" in ids
        assert "vehicle-002" in ids

    def test_get_stats(self, manager):
        """Get statistics."""
        manager.get_or_create_vehicle("vehicle-001")
        manager.get_or_create_vehicle("vehicle-002")

        stats = manager.get_stats()
        assert stats["vehicle_count"] == 2
        assert len(stats["vehicle_ids"]) == 2

    def test_clear(self, manager):
        """Clear all vehicle states."""
        manager.get_or_create_vehicle("vehicle-001")
        manager.clear()

        assert len(manager.get_all_vehicle_ids()) == 0


@pytest.mark.asyncio
class TestStateManagerConcurrency:
    """Tests for concurrent access."""

    async def test_concurrent_updates_same_vehicle(self, manager):
        """Concurrent updates to same vehicle."""
        manager.get_or_create_vehicle("vehicle-001")

        async def update_speeds():
            for i in range(10):
                await manager.update_state("vehicle-001", {"speed": float(i)})

        # Run multiple coroutines concurrently
        await asyncio.gather(
            update_speeds(),
            update_speeds(),
            update_speeds(),
        )

        # Should complete without errors
        state = manager.get_state("vehicle-001")
        assert "speed" in state

    async def test_concurrent_updates_different_vehicles(self, manager):
        """Concurrent updates to different vehicles."""
        async def update_vehicle(vid: str):
            for i in range(10):
                await manager.update_state(vid, {"speed": float(i)})

        await asyncio.gather(
            update_vehicle("vehicle-001"),
            update_vehicle("vehicle-002"),
            update_vehicle("vehicle-003"),
        )

        assert len(manager.get_all_vehicle_ids()) == 3