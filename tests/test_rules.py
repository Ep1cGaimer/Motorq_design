"""Tests for the rule engine."""

from datetime import datetime, timezone

import pytest

from app.rules.engine import RuleEngine
from app.rules.models import Rule, EvaluationMode


class MockStateManager:
    """Mock state manager for testing."""

    def __init__(self, states: dict[str, dict] = None):
        self._states = states or {}

    def get_state(self, vehicle_id: str):
        return self._states.get(vehicle_id)

    @property
    def _vehicles(self):
        class VehicleMap:
            def __init__(self, states):
                self._states = states

            def get(self, vehicle_id):
                if vehicle_id not in self._states:
                    return None

                class MockVehicle:
                    def __init__(self, state):
                        self._state = state

                    def get_state(self):
                        return self._state

                    def is_stale(self, field, ttl=None):
                        return False  # Never stale in mock

                    def get_window(self, field, window_name):
                        return [85.0]  # Mock window data

                return MockVehicle(self._states[vehicle_id])

        return VehicleMap(self._states)


class TestRuleEngine:
    """Tests for RuleEngine."""

    def test_evaluate_simple_expression(self):
        """Evaluate a simple > rule."""
        engine = RuleEngine()
        engine.set_state_manager(MockStateManager({
            "vehicle-001": {"speed": 85.0}
        }))

        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        result = engine.evaluate(rule, "vehicle-001")

        assert result.evaluated
        assert result.result is True

    def test_evaluate_false_condition(self):
        """Evaluate a rule that evaluates to false."""
        engine = RuleEngine()
        engine.set_state_manager(MockStateManager({
            "vehicle-001": {"speed": 50.0}
        }))

        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        result = engine.evaluate(rule, "vehicle-001")

        assert result.evaluated
        assert result.result is False

    def test_evaluate_missing_field(self):
        """Evaluate rule with missing field."""
        engine = RuleEngine()
        engine.set_state_manager(MockStateManager({
            "vehicle-001": {"engine_temp": 92.0}  # No speed
        }))

        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
        )

        result = engine.evaluate(rule, "vehicle-001")

        assert not result.evaluated
        assert "field_not_received" in (result.reason or "")

    def test_evaluate_and_expression(self):
        """Evaluate AND expression."""
        engine = RuleEngine()
        engine.set_state_manager(MockStateManager({
            "vehicle-001": {"speed": 85.0, "engine_temp": 92.0}
        }))

        rule = Rule(
            id="speed-and-temp",
            name="Speed and Temperature",
            vehicle_id="vehicle-001",
            expression={
                "and": [
                    {">=": [{"var": "speed"}, 80]},
                    {">=": [{"var": "engine_temp"}, 90]},
                ]
            },
            required_fields=["speed", "engine_temp"],
        )

        result = engine.evaluate(rule, "vehicle-001")

        assert result.evaluated
        assert result.result is True

    def test_evaluate_inactive_rule(self):
        """Evaluate inactive rule."""
        engine = RuleEngine()

        rule = Rule(
            id="speed-high",
            name="Speed High",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
            is_active=False,
        )

        result = engine.evaluate(rule, "vehicle-001")

        assert not result.evaluated
        assert result.reason == "rule_inactive"

    def test_evaluate_batch(self):
        """Evaluate batch of rules."""
        engine = RuleEngine()
        engine.set_state_manager(MockStateManager({
            "vehicle-001": {"speed": 85.0, "engine_temp": 92.0}
        }))

        rules = [
            Rule(
                id="speed-high",
                name="Speed High",
                vehicle_id="vehicle-001",
                expression={">=": [{"var": "speed"}, 80]},
                required_fields=["speed"],
                priority=10,
            ),
            Rule(
                id="temp-high",
                name="Temp High",
                vehicle_id="vehicle-001",
                expression={">=": [{"var": "engine_temp"}, 95]},
                required_fields=["engine_temp"],
                priority=20,
            ),
        ]

        results = engine.evaluate_batch(rules, "vehicle-001")

        assert len(results) == 2
        # Should be sorted by priority (higher first)
        assert results[0].rule_id == "temp-high"
        assert results[1].rule_id == "speed-high"

    def test_evaluate_all_for_vehicle(self):
        """Evaluate all rules for a vehicle."""
        engine = RuleEngine()
        engine.set_state_manager(MockStateManager({
            "vehicle-001": {"speed": 85.0},
            "vehicle-002": {"speed": 50.0},
        }))

        rules = [
            Rule(
                id="speed-high-1",
                name="Speed High 1",
                vehicle_id="vehicle-001",
                expression={">=": [{"var": "speed"}, 80]},
                required_fields=["speed"],
            ),
            Rule(
                id="speed-high-2",
                name="Speed High 2",
                vehicle_id="vehicle-002",
                expression={">=": [{"var": "speed"}, 80]},
                required_fields=["speed"],
            ),
        ]

        results = engine.evaluate_all_for_vehicle(rules, "vehicle-001")

        assert len(results) == 1
        assert results[0].vehicle_id == "vehicle-001"