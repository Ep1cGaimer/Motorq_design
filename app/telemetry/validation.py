"""Telemetry validation including checksum verification."""

import hashlib
import json
import logging
import math
from typing import Any

logger = logging.getLogger(__name__)


def compute_checksum(data: dict[str, Any], vehicle_id: str, timestamp: str) -> str:
    """
    Compute SHA256 checksum for telemetry payload.

    Args:
        data: The telemetry payload
        vehicle_id: Vehicle identifier
        timestamp: ISO format timestamp

    Returns:
        SHA256 hex digest
    """
    content = f"{vehicle_id}:{timestamp}:{json.dumps(data, sort_keys=True, separators=(',', ':'))}"
    return hashlib.sha256(content.encode()).hexdigest()


def compute_event_id(
    data: dict[str, Any], vehicle_id: str, timestamp: str, event_id: str | None = None
) -> str:
    """Return a stable event key for explicit IDs and legacy packets alike."""
    if event_id:
        return event_id
    return compute_checksum(data, vehicle_id, timestamp)


def verify_checksum(
    data: dict[str, Any],
    vehicle_id: str,
    timestamp: str,
    expected_checksum: str,
) -> bool:
    """
    Verify the checksum of a telemetry packet.

    Args:
        data: The telemetry payload
        vehicle_id: Vehicle identifier
        timestamp: ISO format timestamp
        expected_checksum: The checksum to verify against

    Returns:
        True if checksum matches, False otherwise
    """
    computed = compute_checksum(data, vehicle_id, timestamp)
    matches = computed == expected_checksum

    if not matches:
        logger.warning(
            f"Checksum mismatch for vehicle {vehicle_id}: "
            f"expected={expected_checksum[:16]}..., computed={computed[:16]}..."
        )

    return matches


def validate_payload(payload: dict[str, Any]) -> tuple[bool, str | None]:
    """
    Validate telemetry payload structure and values.

    Args:
        payload: The telemetry payload to validate

    Returns:
        (is_valid, error_message)
    """
    if not isinstance(payload, dict):
        return False, "Payload must be a dictionary"

    if not payload:
        return False, "Payload cannot be empty"

    # Check for valid numeric values
    for field, value in payload.items():
        if value is None:
            continue

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False, f"Field '{field}' must be numeric or null"

        if not math.isfinite(value):
            return False, f"Field '{field}' has invalid numeric value"

    return True, None
