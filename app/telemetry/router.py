"""Telemetry ingestion API endpoint."""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status

from app.config import get_settings

from .models import TelemetryPacket, TelemetryResponse
from .ordering import get_queue

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/telemetry", tags=["telemetry"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def ingest_telemetry(packet: TelemetryPacket) -> TelemetryResponse:
    """
    Receive telemetry data from a vehicle.

    The packet is validated and queued for processing. Returns immediately
    after queueing (async processing happens in the background).

    Args:
        packet: Telemetry data from vehicle

    Returns:
        Confirmation with queue status

    Raises:
        HTTPException: 503 if queue is full (backpressure)
    """
    settings = get_settings()
    queue = get_queue()
    now = datetime.now(timezone.utc)

    if abs((packet.timestamp - now).total_seconds()) > settings.max_timestamp_skew_seconds:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Telemetry timestamp is outside the permitted clock-skew window "
                f"of {settings.max_timestamp_skew_seconds:g} seconds."
            ),
        )

    if len(packet.payload) > settings.max_payload_fields:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Telemetry payload may contain at most {settings.max_payload_fields} fields.",
        )

    if not packet.checksum_is_valid():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Telemetry checksum mismatch.",
        )

    event_id = packet.resolved_event_id()
    if queue.has_event_id(event_id):
        return TelemetryResponse(
            status="duplicate",
            queue_size=queue.size(),
            received_at=now,
            event_id=event_id,
        )

    # Attempt to queue the packet
    queued = queue.add(packet)

    if not queued and queue.has_event_id(event_id):
        return TelemetryResponse(
            status="duplicate",
            queue_size=queue.size(),
            received_at=now,
            event_id=event_id,
        )

    if not queued:
        logger.warning(
            "Queue full, rejecting packet from vehicle=%s",
            packet.vehicle_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server is experiencing high load. Please retry.",
        )

    logger.debug(
        "Queued packet from vehicle=%s, queue_size=%d",
        packet.vehicle_id,
        queue.size(),
    )

    return TelemetryResponse(
        status="queued",
        queue_size=queue.size(),
        received_at=now,
        event_id=event_id,
    )


@router.get("/queue/size")
async def get_queue_size() -> dict[str, int]:
    """Get current queue size for monitoring."""
    queue = get_queue()
    return {"size": queue.size()}


@router.get("/queue/peek")
async def peek_next_packet() -> dict:
    """
    Preview the next vehicle to be processed.

    Does not remove from queue.
    """
    queue = get_queue()

    if queue.is_empty():
        return {"message": "Queue is empty"}

    next_vehicle = queue.get_next_vehicle()
    waiting_vehicles = queue.get_waiting_vehicles()

    return {
        "next_vehicle_id": next_vehicle,
        "waiting_vehicles": waiting_vehicles,
        "total_packets": queue.size(),
    }


@router.get("/queue/metrics")
async def get_queue_metrics() -> dict[str, int]:
    """Return queued, in-flight, and dead-letter batch counts."""
    return get_queue().get_metrics()
