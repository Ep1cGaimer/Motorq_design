"""Database module."""

from app.db.database import (
    init_db,
    close_db,
    get_session,
    get_session_context,
    get_database_url,
    is_db_initialized,
)
from app.db.models import (
    Base,
    User,
    Vehicle,
    Rule,
    Alert,
    TelemetryEvent,
    StateSnapshot,
)
from app.db.repositories import (
    VehicleRepository,
    RuleRepository,
    TelemetryRepository,
    AlertRepository,
    SnapshotRepository,
)

__all__ = [
    "init_db",
    "close_db",
    "get_session",
    "get_session_context",
    "get_database_url",
    "is_db_initialized",
    "Base",
    "User",
    "Vehicle",
    "Rule",
    "Alert",
    "TelemetryEvent",
    "StateSnapshot",
    "VehicleRepository",
    "RuleRepository",
    "TelemetryRepository",
    "AlertRepository",
    "SnapshotRepository",
]
