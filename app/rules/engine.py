"""Rule evaluation engine using JSONLogic."""

import logging
from typing import Any

from json_logic import jsonLogic

from .models import Rule, RuleEvaluationResult, EvaluationMode

logger = logging.getLogger(__name__)

class RuleEngine:
    """
    Evaluates rules against vehicle state.

    Supports both point-in-time and window-based evaluation.
    Uses JSONLogic for condition expressions.

    Usage:
        engine = RuleEngine(state_manager)
        result = engine.evaluate(rule, vehicle_id)
    """

    def __init__(self, state_manager=None):
        """
        Initialize the rule engine.

        Args:
            state_manager: VehicleStateManager instance for state lookups
        """
        self._state_manager = state_manager

    def set_state_manager(self, state_manager) -> None:
        """Set or update the state manager."""
        self._state_manager = state_manager

    def _prepare_context(
        self,
        rule: Rule,
        vehicle_id: str,
        current_state: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Prepare the evaluation context from state.

        Adds window data to context if rule uses window evaluation.
        """
        context = dict(current_state)

        # Add window data if needed
        if rule.evaluation_mode == EvaluationMode.WINDOW:
            if self._state_manager:
                state = self._state_manager._vehicles.get(vehicle_id)
                if state:
                    # Add window values to context with special prefix
                    for field in rule.required_fields:
                        window_data = {}
                        if rule.window_config and field in rule.window_config:
                            for window_name, window_size in rule.window_config[field].items():
                                values = state.get_window(field, window_name)
                                if values:
                                    window_data[window_name] = values
                        
                        if window_data:
                            context[f"window_{field}"] = window_data
                            

        return context

    def _check_eligibility(
        self,
        rule: Rule,
        vehicle_id: str,
    ) -> tuple[bool, str | None]:
        """
        Check if all required fields are available and fresh.

        Args:
            rule: Rule to check
            vehicle_id: Vehicle ID

        Returns:
            (eligible, reason) - True if eligible, reason if not
        """
        if not self._state_manager:
            return True, None  # Can't check, assume eligible

        state = self._state_manager._vehicles.get(vehicle_id)
        if not state:
            return False, "vehicle_not_found"

        # Check each required field
        for field in rule.required_fields:
            if field not in state.get_state():
                return False, f"field_not_received:{field}"

            if state.is_stale(field):
                return False, f"field_stale:{field}"

        return True, None

    def _resolve_custom_operators(
        self,
        expression: Any,
        rule: Rule,
        vehicle_id: str,
        context: dict[str, Any],
    ) -> Any:
        """Resolve the small set of window helpers used by the engine.

        ``json-logic-qubit`` intentionally implements the standard JSONLogic
        operators and does not provide an ``avg`` operator.  Window rules in
        this project use ``{"avg": [{"var": "speed"}]}``, so resolve that
        operator before delegating the rest of the expression to JSONLogic.
        This keeps rule definitions JSONLogic-shaped while using the ring
        buffer as the source of window values.
        """
        if isinstance(expression, list):
            return [
                self._resolve_custom_operators(item, rule, vehicle_id, context)
                for item in expression
            ]

        if not isinstance(expression, dict):
            return expression

        if len(expression) == 1 and "avg" in expression:
            arguments = expression["avg"]
            operand = arguments[0] if isinstance(arguments, list) and arguments else None

            values = None
            if isinstance(operand, dict) and set(operand) == {"var"}:
                field = operand["var"]
                if isinstance(field, list):
                    field = field[0] if field else None

                state = self._state_manager._vehicles.get(vehicle_id) if self._state_manager else None
                if state and rule.window_config and field in rule.window_config:
                    window_names = list(rule.window_config[field])
                    if window_names:
                        values = state.get_window(field, window_names[0])

                if values is None and field in context:
                    values = context[field]
            else:
                values = self._resolve_custom_operators(
                    operand, rule, vehicle_id, context
                )

            if isinstance(values, (list, tuple)) and values:
                return sum(values) / len(values)
            return None

        return {
            operator: self._resolve_custom_operators(value, rule, vehicle_id, context)
            for operator, value in expression.items()
        }

    def evaluate(self, rule: Rule, vehicle_id: str) -> RuleEvaluationResult:
        """
        Evaluate a single rule against a vehicle's current state.

        Args:
            rule: Rule to evaluate
            vehicle_id: Vehicle to evaluate against

        Returns:
            RuleEvaluationResult with evaluation outcome
        """
        result = RuleEvaluationResult(
            rule_id=rule.id,
            vehicle_id=vehicle_id,
            evaluated=False,
        )

        # Skip inactive rules
        if not rule.is_active:
            result.reason = "rule_inactive"
            return result

        # Get current state
        if self._state_manager:
            current_state = self._state_manager.get_state(vehicle_id)
        else:
            current_state = {}

        if current_state is None:
            result.reason = "vehicle_not_found"
            return result

        # Check eligibility (field availability and freshness)
        eligible, reason = self._check_eligibility(rule, vehicle_id)
        if not eligible:
            result.reason = reason
            return result

        # Prepare context with window data if needed
        context = self._prepare_context(rule, vehicle_id, current_state)
        result.state_snapshot = context

        # Evaluate the expression
        try:
            prepared_expression = self._resolve_custom_operators(
                rule.expression,
                rule,
                vehicle_id,
                context,
            )
            evaluation_result = jsonLogic(prepared_expression, context)
            result.evaluated = True
            result.result = bool(evaluation_result)

        except Exception as e:
            logger.error(f"Error evaluating rule {rule.id}: {e}")
            result.evaluated = False
            result.reason = f"evaluation_error:{str(e)}"

        return result

    def evaluate_batch(
        self,
        rules: list[Rule],
        vehicle_id: str,
    ) -> list[RuleEvaluationResult]:
        """
        Evaluate multiple rules for a vehicle.

        Sorts by priority before evaluation.

        Args:
            rules: List of rules to evaluate
            vehicle_id: Vehicle to evaluate against

        Returns:
            List of evaluation results
        """
        # Sort by priority (higher first)
        sorted_rules = sorted(rules, key=lambda r: r.priority, reverse=True)

        return [self.evaluate(rule, vehicle_id) for rule in sorted_rules]

    def evaluate_all_for_vehicle(
        self,
        rules: list[Rule],
        vehicle_id: str,
    ) -> list[RuleEvaluationResult]:
        """
        Evaluate all rules that apply to a specific vehicle.

        Filters rules by vehicle_id before evaluation.
        """
        vehicle_rules = [r for r in rules if r.vehicle_id == vehicle_id]
        return self.evaluate_batch(vehicle_rules, vehicle_id)


# Default engine instance
_engine: RuleEngine | None = None


def get_engine() -> RuleEngine:
    """Get the global rule engine instance."""
    global _engine
    if _engine is None:
        _engine = RuleEngine()
    return _engine


def init_engine(state_manager=None) -> RuleEngine:
    """Initialize the global rule engine."""
    global _engine
    _engine = RuleEngine(state_manager)
    return _engine
