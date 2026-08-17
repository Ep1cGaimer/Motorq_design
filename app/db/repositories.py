"""Data access layer for database operations."""

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Alert,
    Rule,
    StateSnapshot,
    TelemetryEvent,
    Vehicle,
)

logger = logging.getLogger(__name__)


class VehicleRepository:
    """Repository for vehicle data access."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(self, vehicle: Vehicle) -> Vehicle:
        """Create a new vehicle."""
        self._session.add(vehicle)
        await self._session.commit()
        await self._session.refresh(vehicle)
        return vehicle

    async def get_by_id(self, vehicle_id: str) -> Vehicle | None:
        """Get vehicle by ID."""
        result = await self._session.execute(
            select(Vehicle).where(Vehicle.id == vehicle_id)
        )
        return result.scalar_one_or_none()

    async def get_active_by_user(self, user_id: str) -> list[Vehicle]:
        """Get all active vehicles for a user."""
        result = await self._session.execute(
            select(Vehicle).where(
                Vehicle.user_id == user_id,
                Vehicle.is_active == True,
            )
        )
        return list(result.scalars().all())


class RuleRepository:
    """Repository for rule data access."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(self, rule: Rule) -> Rule:
        """Create a new rule."""
        self._session.add(rule)
        await self._session.commit()
        await self._session.refresh(rule)
        return rule

    async def get_by_id(self, rule_id: str) -> Rule | None:
        """Get rule by ID."""
        result = await self._session.execute(
            select(Rule).where(Rule.id == rule_id)
        )
        return result.scalar_one_or_none()

    async def get_active_by_vehicle(self, vehicle_id: str) -> list[Rule]:
        """Get all active rules for a vehicle."""
        result = await self._session.execute(
            select(Rule)
            .where(
                Rule.vehicle_id == vehicle_id,
                Rule.is_active == True,
            )
            .order_by(Rule.priority.desc())
        )
        return list(result.scalars().all())

    async def update(self, rule: Rule) -> Rule:
        """Update an existing rule."""
        await self._session.commit()
        await self._session.refresh(rule)
        return rule


class TelemetryRepository:
    """Repository for telemetry event data access."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(self, event: TelemetryEvent) -> TelemetryEvent:
        """Store a telemetry event."""
        self._session.add(event)
        await self._session.commit()
        await self._session.refresh(event)
        return event

    async def get_after_id(
        self,
        vehicle_id: str,
        last_event_id: int,
        limit: int = 1000,
    ) -> list[TelemetryEvent]:
        """Get events after a specific ID for replay."""
        result = await self._session.execute(
            select(TelemetryEvent)
            .where(
                TelemetryEvent.vehicle_id == vehicle_id,
                TelemetryEvent.id > last_event_id,
            )
            .order_by(TelemetryEvent.id)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_count(self, vehicle_id: str | None = None) -> int:
        """Get count of telemetry events."""
        query = select(func.count(TelemetryEvent.id))
        if vehicle_id:
            query = query.where(TelemetryEvent.vehicle_id == vehicle_id)
        result = await self._session.execute(query)
        return result.scalar_one()


class AlertRepository:
    """Repository for alert data access."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(self, alert: Alert) -> Alert:
        """Create a new alert."""
        self._session.add(alert)
        await self._session.commit()
        await self._session.refresh(alert)
        return alert

    async def get_by_id(self, alert_id: str) -> Alert | None:
        """Get alert by ID."""
        result = await self._session.execute(
            select(Alert).where(Alert.id == alert_id)
        )
        return result.scalar_one_or_none()

    async def get_recent(
        self,
        vehicle_id: str | None = None,
        limit: int = 100,
    ) -> list[Alert]:
        """Get recent alerts."""
        query = select(Alert).order_by(Alert.triggered_at.desc()).limit(limit)
        if vehicle_id:
            query = query.where(Alert.vehicle_id == vehicle_id)
        result = await self._session.execute(query)
        return list(result.scalars().all())

    async def update_status(self, alert_id: str, status: str) -> Alert | None:
        """Update alert notification status."""
        alert = await self.get_by_id(alert_id)
        if alert:
            alert.notification_status = status
            await self._session.commit()
            await self._session.refresh(alert)
        return alert


class SnapshotRepository:
    """Repository for state snapshot data access."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(self, snapshot: StateSnapshot) -> StateSnapshot:
        """Create a state snapshot."""
        self._session.add(snapshot)
        await self._session.commit()
        await self._session.refresh(snapshot)
        return snapshot

    async def get_latest(self, vehicle_id: str) -> StateSnapshot | None:
        """Get the latest snapshot for a vehicle."""
        result = await self._session.execute(
            select(StateSnapshot)
            .where(StateSnapshot.vehicle_id == vehicle_id)
            .order_by(StateSnapshot.snapshot_time.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_all_latest(self) -> list[StateSnapshot]:
        """Get latest snapshot for each vehicle."""
        # Use a subquery to get the latest per vehicle
        subquery = (
            select(
                StateSnapshot.vehicle_id,
                func.max(StateSnapshot.snapshot_time).label("max_time"),
            )
            .group_by(StateSnapshot.vehicle_id)
            .subquery()
        )

        result = await self._session.execute(
            select(StateSnapshot)
            .join(
                subquery,
                (StateSnapshot.vehicle_id == subquery.c.vehicle_id)
                & (StateSnapshot.snapshot_time == subquery.c.max_time),
            )
        )
        return list(result.scalars().all())