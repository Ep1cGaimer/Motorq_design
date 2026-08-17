"""Regression tests for the implementation-audit fixes."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.alerts.models import Alert, AlertConfig, NotificationStatus
from app.alerts.service import AlertService
from app.core.processor import QueueProcessor
from app.core.state import VehicleStateManager
from app.rules.models import Rule, RuleEvaluationResult
from app.telemetry.models import MergedPacket, TelemetryPacket
from app.telemetry.ordering import get_queue, init_queue


def test_invalid_payload_is_rejected():
    with pytest.raises(ValidationError):
        TelemetryPacket(
            vehicle_id="v1",
            timestamp=datetime.now(timezone.utc),
            payload={"speed": float("nan")},
        )

    with pytest.raises(ValidationError):
        TelemetryPacket(
            vehicle_id="v1",
            timestamp=datetime.now(timezone.utc),
            payload={},
        )


def test_restore_alerts_normalizes_sqlite_naive_datetimes():
    service = AlertService(AlertConfig(cooldown_seconds=60))
    naive_cooldown = datetime.now() + timedelta(seconds=30)
    service.restore_alerts([Alert(
        id="restored-alert",
        rule_id="restored-rule",
        vehicle_id="v1",
        triggered_at=datetime.now(),
        cooldown_until=naive_cooldown,
    )])

    restored = service.get_recent_alerts()[0]
    assert restored.cooldown_until is not None
    assert restored.cooldown_until.tzinfo == timezone.utc


@pytest.mark.asyncio
async def test_failed_callback_is_retried_then_dead_lettered():
    init_queue(offset_seconds=0.0, max_size=10)
    attempts = 0

    async def fail(_packet: MergedPacket) -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("callback failure")

    processor = QueueProcessor(on_process=fail, max_retries=2)
    get_queue().add(TelemetryPacket(
        vehicle_id="failure-v",
        timestamp=datetime.now(timezone.utc) - timedelta(seconds=1),
        event_id="failure-e",
        payload={"speed": 1},
    ))

    for _ in range(3):
        await processor._process_ready()

    assert attempts == 3
    assert get_queue().size() == 0
    assert get_queue().dead_letter_count() == 1


@pytest.mark.asyncio
async def test_late_field_does_not_roll_state_back_and_snapshot_works():
    manager = VehicleStateManager()
    newer = datetime.now(timezone.utc)
    older = newer - timedelta(seconds=30)
    await manager.update_state("v1", {"speed": 100}, newer)
    await manager.update_state("v1", {"speed": 20}, older)

    assert manager.get_state("v1") == {"speed": 100}
    snapshot = await manager.snapshot_all()
    assert snapshot["v1"]["current_state"] == {"speed": 100}
    assert "speed" in snapshot["v1"]["last_updates"]


@pytest.mark.asyncio
async def test_alert_quota_and_suppression_are_observable():
    service = AlertService(
        AlertConfig(cooldown_seconds=0, max_per_hour=1)
    )
    rule = Rule(
        id="quota-rule",
        name="Quota rule",
        vehicle_id="v1",
        expression={">": [{"var": "speed"}, 0]},
        required_fields=["speed"],
    )
    result = RuleEvaluationResult(
        rule_id=rule.id,
        vehicle_id=rule.vehicle_id,
        evaluated=True,
        result=True,
        state_snapshot={"speed": 1},
    )

    assert await service.handle_evaluation(rule, result, result.state_snapshot)
    assert await service.handle_evaluation(rule, result, result.state_snapshot) is None
    statuses = [alert.notification_status for alert in service.get_recent_alerts()]
    assert NotificationStatus.SUPPRESSED in statuses
