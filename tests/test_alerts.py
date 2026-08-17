"""Tests for the alert service."""

import asyncio
from datetime import datetime, timezone

import pytest

from app.alerts.models import AlertConfig
from app.alerts.service import AlertService
from app.rules.models import Rule, RuleEvaluationResult


@pytest.fixture
def service():
    """Create a fresh alert service."""
    return AlertService(config=AlertConfig(cooldown_seconds=60))


class TestAlertService:
    """Tests for AlertService."""

    def test_register_rule(self, service):
        """Register a rule."""
        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        service.register_rule(rule)

        assert rule.id in service._rules

    def test_handle_true_evaluation(self, service):
        """Handle evaluation that evaluates to True."""
        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        result = RuleEvaluationResult(
            rule_id=rule.id,
            vehicle_id="vehicle-001",
            evaluated=True,
            result=True,
            state_snapshot={"speed": 85.0},
        )

        # Run in async context
        async def run():
            alert = await service.handle_evaluation(rule, result, {"speed": 85.0})
            assert alert is not None
            assert alert.rule_id == rule.id
            assert alert.vehicle_id == "vehicle-001"

        asyncio.run(run())

    def test_handle_false_evaluation(self, service):
        """Handle evaluation that evaluates to False."""
        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        result = RuleEvaluationResult(
            rule_id=rule.id,
            vehicle_id="vehicle-001",
            evaluated=True,
            result=False,  # False
            state_snapshot={"speed": 50.0},
        )

        async def run():
            alert = await service.handle_evaluation(rule, result, {"speed": 50.0})
            assert alert is None  # No alert

        asyncio.run(run())

    def test_cooldown_suppression(self, service):
        """Alert should be suppressed during cooldown."""
        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        # Fire first alert
        async def fire_first():
            result = RuleEvaluationResult(
                rule_id=rule.id,
                vehicle_id="vehicle-001",
                evaluated=True,
                result=True,
                state_snapshot={"speed": 85.0},
            )
            return await service.handle_evaluation(rule, result, {"speed": 85.0})

        async def fire_second():
            result = RuleEvaluationResult(
                rule_id=rule.id,
                vehicle_id="vehicle-001",
                evaluated=True,
                result=True,
                state_snapshot={"speed": 86.0},
            )
            return await service.handle_evaluation(rule, result, {"speed": 86.0})

        # Run both in same event loop
        async def run():
            alert1 = await fire_first()
            assert alert1 is not None

            alert2 = await fire_second()
            assert alert2 is None  # Suppressed by cooldown

        asyncio.run(run())

    def test_get_recent_alerts(self, service):
        """Get recent alerts."""
        service._alerts = [
            type("Alert", (), {"vehicle_id": "v1", "triggered_at": datetime.now(timezone.utc)})(),
            type("Alert", (), {"vehicle_id": "v2", "triggered_at": datetime.now(timezone.utc)})(),
            type("Alert", (), {"vehicle_id": "v1", "triggered_at": datetime.now(timezone.utc)})(),
        ]

        # Filter by vehicle
        v1_alerts = service.get_recent_alerts(vehicle_id="v1")
        assert len(v1_alerts) == 2

        # All alerts
        all_alerts = service.get_recent_alerts()
        assert len(all_alerts) == 3

    def test_get_stats(self, service):
        """Get alert statistics."""
        service._alerts = [
            type("Alert", (), {"triggered_at": datetime.now(timezone.utc)})(),
        ]
        service._rules = {"rule-1": "mock"}

        stats = service.get_stats()
        assert stats["total_alerts"] == 1
        assert stats["active_rules"] == 1


class TestAlertCooldown:
    """Tests for cooldown behavior."""

    def test_cooldown_config(self):
        """Test cooldown configuration."""
        config = AlertConfig(cooldown_seconds=300)  # 5 minutes
        service = AlertService(config=config)

        assert service._config.cooldown_seconds == 300

    def test_no_cooldown_immediate(self):
        """Immediate alerts without cooldown."""
        config = AlertConfig(cooldown_seconds=0)
        service = AlertService(config=config)

        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        async def run():
            for i in range(5):
                result = RuleEvaluationResult(
                    rule_id=rule.id,
                    vehicle_id="vehicle-001",
                    evaluated=True,
                    result=True,
                    state_snapshot={"speed": 85.0 + i},
                )
                alert = await service.handle_evaluation(rule, result, {"speed": 85.0 + i})
                assert alert is not None

        asyncio.run(run())

        # All 5 should fire with 0 cooldown
        assert len(service._alerts) == 5