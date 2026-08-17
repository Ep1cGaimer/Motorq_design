"""SQLAlchemy database models matching the schema design."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base class for all database models."""

    pass


class User(Base):
    """User model - owner of vehicles and rules."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    notification_config: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class Vehicle(Base):
    """Vehicle model - physical vehicle being tracked."""

    __tablename__ = "vehicles"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_id: Mapped[str] = mapped_column(String(100), nullable=False)  # Hardware ID
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    vehicle_type: Mapped[str] = mapped_column(String(50), nullable=False)  # car, truck, bus
    vehicle_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )
    field_ttls: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_vehicles_user_active", "user_id", "is_active"),
    )


class Rule(Base):
    """Rule model - condition to evaluate against vehicle state."""

    __tablename__ = "rules"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    vehicle_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    expression: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    window_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    required_fields: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    evaluation_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="point"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cooldown_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_rules_vehicle_active_priority", "vehicle_id", "is_active", "priority"),
    )


class Alert(Base):
    """Alert model - notification that was triggered."""

    __tablename__ = "alerts"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    rule_id: Mapped[str] = mapped_column(String(128), nullable=False)
    vehicle_id: Mapped[str] = mapped_column(String(128), nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    evaluated_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notification_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("ix_alerts_rule_vehicle_time", "rule_id", "vehicle_id", triggered_at),
        Index("ix_alerts_cooldown", cooldown_until),
    )


class TelemetryEvent(Base):
    """
    Telemetry event model - stored telemetry data.

    This is designed to be used as a TimescaleDB hypertable for
    time-series optimization, but works as a regular table too.
    """

    __tablename__ = "telemetry_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vehicle_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )  # Vehicle's timestamp (source of truth)
    server_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )  # Ingestion timestamp
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    fields_present: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    source_event_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True
    )
    checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (
        Index("ix_telemetry_vehicle_time", "vehicle_id", event_time),
    )


class StateSnapshot(Base):
    """
    State snapshot model - periodic backup of vehicle state.

    For crash recovery. Also designed for TimescaleDB.
    """

    __tablename__ = "state_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vehicle_id: Mapped[str] = mapped_column(String(128), nullable=False)
    snapshot_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    current_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    window_states: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    last_event_id: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        Index("ix_snapshots_vehicle_time", "vehicle_id", snapshot_time),
    )
