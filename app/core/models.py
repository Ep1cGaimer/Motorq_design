"""Core module for state management and processing."""

from app.core.state import VehicleStateManager, get_state_manager
from app.core.processor import QueueProcessor

__all__ = ["VehicleStateManager", "get_state_manager", "QueueProcessor"]