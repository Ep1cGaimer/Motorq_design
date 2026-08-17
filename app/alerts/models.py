"""Alert models."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NotificationStatus(str, Enum):
    """Status of alert notification."""

    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    SUPPRESSED = "suppressed"  # Deduplicated via cooldown


class Alert(BaseModel):
    """
    An alert that was triggered by a rule evaluation.
    """

    id: str
    rule_id: str
    vehicle_id: str
    triggered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    evaluated_state: dict[str, Any] = Field(default_factory=dict)
    resolved_at: datetime | None = None
    cooldown_until: datetime | None = None
    notification_status: NotificationStatus = Field(
        default=NotificationStatus.PENDING
    )
    message: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "alert-001",
                "rule_id": "rule-001",
                "vehicle_id": "vehicle-001",
                "triggered_at": "2026-08-17T10:30:00Z",
                "evaluated_state": {"speed": 85},
                "notification_status": "pending",
            }
        }
    )


class AlertConfig(BaseModel):
    """Configuration for alert behavior."""

    cooldown_seconds: int = Field(default=300, ge=0, description="Seconds between alerts")
    max_per_hour: int = Field(default=10, ge=0, description="Max alerts per vehicle per hour")
    enable_deduplication: bool = Field(default=True)


class AlertEvent(BaseModel):
    """Event emitted when an alert fires."""

    alert: Alert
    rule_name: str
    vehicle_id: str
    triggered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
