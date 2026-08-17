"""Rule models for the rule engine."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EvaluationMode(str, Enum):
    """How a rule is evaluated."""

    POINT = "point"  # Evaluate against current state
    WINDOW = "window"  # Evaluate against window buffers


class Rule(BaseModel):
    """
    A rule that evaluates telemetry conditions.

    Supports both point-in-time and window-based evaluation.
    Uses JSONLogic format for conditions.
    """

    id: str = Field(..., description="Unique rule identifier")
    name: str = Field(..., description="Human-readable rule name")
    vehicle_id: str = Field(..., description="Vehicle this rule applies to")
    description: str | None = Field(default=None, description="Rule purpose")
    expression: dict[str, Any] = Field(
        ..., description="JSONLogic condition expression"
    )
    evaluation_mode: EvaluationMode = Field(
        default=EvaluationMode.POINT,
        description="How to evaluate this rule",
    )
    required_fields: list[str] = Field(
        default_factory=list,
        description="Fields required for evaluation",
    )
    window_config: dict[str, Any] | None = Field(
        default=None,
        description="Window configuration for windowed rules",
    )
    is_active: bool = Field(default=True, description="Whether rule is enabled")
    priority: int = Field(default=0, description="Higher = evaluated first")
    cooldown_seconds: int | None = Field(
        default=None,
        description="Optional per-rule alert cooldown; falls back to service configuration",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "rule-001",
                "name": "Speed Limit Alert",
                "vehicle_id": "vehicle-001",
                "expression": {
                    "and": [
                        {">=": [{"var": "speed"}, 80]},
                        {"<": [{"var": "speed"}, 120]},
                    ]
                },
                "evaluation_mode": "point",
                "required_fields": ["speed"],
                "is_active": True,
                "priority": 10,
            }
        }
    )


class RuleEvaluationResult(BaseModel):
    """Result of evaluating a rule."""

    rule_id: str
    vehicle_id: str
    evaluated: bool
    result: bool | None = None  # True if condition matched
    reason: str | None = None  # Why it didn't evaluate
    state_snapshot: dict[str, Any] = Field(
        default_factory=dict, description="State when evaluated"
    )
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "rule_id": "rule-001",
                "vehicle_id": "vehicle-001",
                "evaluated": True,
                "result": True,
                "reason": None,
                "state_snapshot": {"speed": 85},
            }
        }
    )
