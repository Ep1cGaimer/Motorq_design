"""Alert service - handles alert firing, cooldown, and deduplication."""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Awaitable

from app.rules.models import Rule, RuleEvaluationResult

from .models import Alert, AlertEvent, AlertConfig, NotificationStatus

logger = logging.getLogger(__name__)


def _normalize_utc(value: datetime | None) -> datetime | None:
    """Normalize database datetimes for consistent aware-UTC comparisons."""
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class AlertService:
    """
    Service for managing alerts and alert deduplication.

    Handles cooldown logic to prevent alert spam. Fires alerts
    when rules evaluate to True.

    Usage:
        service = AlertService(config=AlertConfig(cooldown_seconds=60))
        service.register_rule(rule)
        # When rule evaluates:
        service.handle_evaluation(rule, result, current_state)
    """

    def __init__(self, config: AlertConfig | None = None):
        """
        Initialize the alert service.

        Args:
            config: Alert configuration
        """
        self._config = config or AlertConfig()
        self._rules: dict[str, Rule] = {}
        self._last_alerts: dict[str, datetime] = {}  # rule_id -> last alert time
        self._alert_callback: Callable[[AlertEvent], Awaitable[None]] | None = None
        self._alerts: list[Alert] = []
        self._lock = asyncio.Lock()

    def register_rule(self, rule: Rule) -> None:
        """Register a rule for alert monitoring."""
        self._rules[rule.id] = rule
        logger.info(f"Registered rule for alerts: {rule.id}")

    def unregister_rule(self, rule_id: str) -> None:
        """Unregister a rule."""
        self._rules.pop(rule_id, None)
        logger.info(f"Unregistered rule from alerts: {rule_id}")

    def set_callback(self, callback: Callable[[AlertEvent], Awaitable[None]]) -> None:
        """Set callback for when alerts fire."""
        self._alert_callback = callback

    def restore_alerts(self, alerts: list[Alert]) -> None:
        """Restore persisted alert history and active cooldown markers."""
        self._alerts = [
            alert.model_copy(update={
                "triggered_at": _normalize_utc(alert.triggered_at),
                "created_at": _normalize_utc(alert.created_at),
                "resolved_at": _normalize_utc(alert.resolved_at),
                "cooldown_until": _normalize_utc(alert.cooldown_until),
            })
            for alert in alerts
        ]
        now = datetime.now(timezone.utc)
        for alert in self._alerts:
            if (
                alert.notification_status != NotificationStatus.SUPPRESSED
                and alert.cooldown_until is not None
                and alert.cooldown_until > now
            ):
                rule = self._rules.get(alert.rule_id)
                cooldown = (
                    self._config.cooldown_seconds
                    if rule is None or rule.cooldown_seconds is None
                    else rule.cooldown_seconds
                )
                self._last_alerts[f"{alert.rule_id}:{alert.vehicle_id}"] = (
                    alert.cooldown_until - timedelta(seconds=cooldown)
                )

    def _should_suppress(
        self,
        rule_id: str,
        vehicle_id: str,
        cooldown_seconds: int | None = None,
    ) -> tuple[bool, str | None]:
        """
        Check if alert should be suppressed due to cooldown.

        Args:
            rule_id: Rule that would fire
            vehicle_id: Vehicle the rule applies to

        Returns:
            (should_suppress, reason)
        """
        key = f"{rule_id}:{vehicle_id}"
        last_alert = self._last_alerts.get(key)

        if last_alert is None or not self._config.enable_deduplication:
            return False, None

        # Check cooldown
        cooldown = (
            self._config.cooldown_seconds
            if cooldown_seconds is None
            else cooldown_seconds
        )
        cooldown_end = last_alert + timedelta(seconds=cooldown)
        if datetime.now(timezone.utc) < cooldown_end:
            return True, f"cooldown_active_until_{cooldown_end.isoformat()}"

        return False, None

    def _alerts_last_hour(self, vehicle_id: str, now: datetime) -> int:
        """Count emitted alerts for a vehicle in the current quota window."""
        hour_ago = now - timedelta(hours=1)
        return sum(
            1
            for alert in self._alerts
            if alert.vehicle_id == vehicle_id
            and alert.triggered_at >= hour_ago
            and getattr(alert, "notification_status", None)
            != NotificationStatus.SUPPRESSED
        )

    async def _record_suppressed(
        self,
        rule: Rule,
        result: RuleEvaluationResult,
        cooldown_until: datetime | None,
        reason: str,
    ) -> None:
        """Keep deduplication decisions observable without firing a callback."""
        suppressed = Alert(
            id=str(uuid.uuid4()),
            rule_id=rule.id,
            vehicle_id=result.vehicle_id,
            triggered_at=result.evaluated_at,
            evaluated_state=result.state_snapshot,
            cooldown_until=cooldown_until,
            notification_status=NotificationStatus.SUPPRESSED,
            message=f"{rule.name} suppressed: {reason}",
        )
        async with self._lock:
            self._alerts.append(suppressed)

    async def handle_evaluation(
        self,
        rule: Rule,
        result: RuleEvaluationResult,
        vehicle_state: dict[str, Any],
    ) -> Alert | None:
        """
        Handle a rule evaluation result.

        If the rule evaluated to True and cooldown has passed, fire an alert.

        Args:
            rule: The rule that was evaluated
            result: Evaluation result
            vehicle_state: Current vehicle state

        Returns:
            Alert if fired, None if suppressed
        """
        if not result.evaluated or not result.result:
            return None  # Rule didn't fire

        now = datetime.now(timezone.utc)

        # Check cooldown and quota under the same lock as the alert ledger so
        # concurrent evaluations cannot both pass the gate.
        cooldown_seconds = (
            self._config.cooldown_seconds
            if rule.cooldown_seconds is None
            else rule.cooldown_seconds
        )
        async with self._lock:
            should_suppress, reason = self._should_suppress(
                rule.id,
                result.vehicle_id,
                cooldown_seconds=cooldown_seconds,
            )
            if should_suppress:
                cooldown_end = self._last_alerts[
                    f"{rule.id}:{result.vehicle_id}"
                ] + timedelta(seconds=cooldown_seconds)
                logger.debug(
                    "Alert suppressed for %s on %s: %s",
                    rule.id,
                    result.vehicle_id,
                    reason,
                )
                suppressed = Alert(
                    id=str(uuid.uuid4()),
                    rule_id=rule.id,
                    vehicle_id=result.vehicle_id,
                    triggered_at=result.evaluated_at,
                    evaluated_state=result.state_snapshot,
                    cooldown_until=cooldown_end,
                    notification_status=NotificationStatus.SUPPRESSED,
                    message=f"{rule.name} suppressed: {reason}",
                )
                self._alerts.append(suppressed)
                return None

            if (
                self._config.max_per_hour > 0
                and self._alerts_last_hour(result.vehicle_id, now)
                >= self._config.max_per_hour
            ):
                logger.debug(
                    "Alert quota reached for %s on %s",
                    rule.id,
                    result.vehicle_id,
                )
                self._alerts.append(Alert(
                    id=str(uuid.uuid4()),
                    rule_id=rule.id,
                    vehicle_id=result.vehicle_id,
                    triggered_at=result.evaluated_at,
                    evaluated_state=result.state_snapshot,
                    notification_status=NotificationStatus.SUPPRESSED,
                    message=f"{rule.name} suppressed: max_per_hour",
                ))
                return None

            cooldown_until = now + timedelta(seconds=cooldown_seconds)
            alert = Alert(
                id=str(uuid.uuid4()),
                rule_id=rule.id,
                vehicle_id=result.vehicle_id,
                triggered_at=result.evaluated_at,
                evaluated_state=result.state_snapshot,
                cooldown_until=cooldown_until,
                notification_status=NotificationStatus.PENDING,
                message=f"{rule.name} triggered for vehicle {result.vehicle_id}",
            )

            key = f"{rule.id}:{result.vehicle_id}"
            self._last_alerts[key] = now
            self._alerts.append(alert)

        logger.info(f"Alert fired: {alert.id} for rule {rule.id} on vehicle {result.vehicle_id}")

        # Fire callback if set
        if self._alert_callback:
            event = AlertEvent(
                alert=alert,
                rule_name=rule.name,
                vehicle_id=result.vehicle_id,
            )
            try:
                await self._alert_callback(event)
                if alert.notification_status == NotificationStatus.PENDING:
                    alert.notification_status = NotificationStatus.SENT
            except Exception:
                alert.notification_status = NotificationStatus.FAILED
                logger.exception("Alert notification failed for %s", alert.id)

        return alert

    def get_recent_alerts(
        self,
        vehicle_id: str | None = None,
        limit: int = 100,
    ) -> list[Alert]:
        """Get recent alerts, optionally filtered by vehicle."""
        if limit <= 0:
            return []
        limit = min(limit, 1000)
        alerts = list(self._alerts)

        if vehicle_id:
            alerts = [a for a in alerts if a.vehicle_id == vehicle_id]

        return alerts[-limit:]

    def get_alerts_since(self, start_index: int) -> list[Alert]:
        """Return ledger entries appended after a caller's checkpoint."""
        return list(self._alerts[start_index:])

    def ledger_size(self) -> int:
        """Return the current ledger length for persistence checkpoints."""
        return len(self._alerts)

    def get_stats(self) -> dict:
        """Get alert statistics."""
        now = datetime.now(timezone.utc)
        hour_ago = now - timedelta(hours=1)

        recent_alerts = [
            a for a in self._alerts
            if a.triggered_at >= hour_ago
            and getattr(a, "notification_status", None)
            != NotificationStatus.SUPPRESSED
        ]
        suppressed_alerts = [
            a for a in self._alerts
            if a.triggered_at >= hour_ago
            and getattr(a, "notification_status", None)
            == NotificationStatus.SUPPRESSED
        ]

        return {
            "total_alerts": len(self._alerts),
            "alerts_last_hour": len(recent_alerts),
            "suppressed_last_hour": len(suppressed_alerts),
            "active_rules": len(self._rules),
        }


# Global service instance
_service: AlertService | None = None


def get_alert_service() -> AlertService:
    """Get the global alert service instance."""
    global _service
    if _service is None:
        _service = AlertService()
    return _service


def init_alert_service(config: AlertConfig | None = None) -> AlertService:
    """Initialize the global alert service."""
    global _service
    _service = AlertService(config)
    return _service
