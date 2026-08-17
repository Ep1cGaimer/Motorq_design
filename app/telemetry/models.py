"""Pydantic models for telemetry packets."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .validation import compute_event_id, validate_payload, verify_checksum


class TelemetryPacket(BaseModel):
    """Incoming telemetry packet from a vehicle."""

    # Vehicle identifier
    vehicle_id: str = Field(..., description="Unique vehicle identifier (UUID)")

    # Timestamp from the vehicle's clock
    timestamp: datetime = Field(..., description="When the telemetry was recorded")

    event_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Client event ID used to make retries idempotent",
    )

    # The actual telemetry data
    payload: dict[str, Any] = Field(..., description="Telemetry measurements")

    checksum: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-fA-F]{64}$",
        description="Optional SHA-256 checksum of the packet",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "vehicle_id": "550e8400-e29b-41d4-a716-446655440000",
                "timestamp": "2026-08-17T10:30:00Z",
                "event_id": "vehicle-001-000001",
                "payload": {
                    "speed": 85.5,
                    "engine_temp": 92.0,
                    "latitude": 37.7749,
                    "longitude": -122.4194,
                },
            }
        }
    )

    @field_validator("timestamp")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        """Normalize naive source timestamps to UTC and retain aware timestamps."""
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @field_validator("payload")
    @classmethod
    def validate_measurements(cls, value: dict[str, Any]) -> dict[str, Any]:
        valid, reason = validate_payload(value)
        if not valid:
            raise ValueError(reason or "Invalid telemetry payload")
        return value

    @field_validator("checksum")
    @classmethod
    def validate_checksum_format(cls, value: str | None) -> str | None:
        return value.lower() if value else value

    def resolved_event_id(self) -> str:
        """Return the explicit or deterministic legacy event key."""
        return compute_event_id(
            self.payload,
            self.vehicle_id,
            self.timestamp.isoformat(),
            self.event_id,
        )

    def checksum_is_valid(self) -> bool:
        """Validate an optional checksum against canonical packet contents."""
        if self.checksum is None:
            return True
        return verify_checksum(
            self.payload,
            self.vehicle_id,
            self.timestamp.isoformat(),
            self.checksum,
        )


@dataclass
class VehicleMergedState:
    """Merged state for a vehicle - multiple packets combined."""

    payload: dict[str, Any]
    first_timestamp: datetime
    packet_count: int = 0
    field_timestamps: dict[str, datetime] = field(default_factory=dict)


@dataclass
class MergedPacket:
    """A merged packet ready for processing."""

    vehicle_id: str
    timestamp: datetime
    payload: dict[str, Any]
    packet_count: int = 1
    field_timestamps: dict[str, datetime] = field(default_factory=dict)
    event_ids: list[str] = field(default_factory=list)
    batch_id: str = ""
    ingested_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    raw_packets: list[dict[str, Any]] = field(default_factory=list)


class TelemetryResponse(BaseModel):
    """Response after queueing a telemetry packet."""

    status: str = Field(default="queued", description="Current status")
    queue_size: int = Field(..., description="Current number of items in queue")
    received_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Server timestamp when packet was received",
    )
    event_id: str | None = None


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    queue_size: int
    uptime_seconds: float
    processor_running: bool = False
    database_initialized: bool = False
    dead_letter_count: int = 0
    processor_failed_count: int = 0
