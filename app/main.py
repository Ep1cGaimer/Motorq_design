"""FastAPI application entry point - wires all components together."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import get_settings
from app.db import (
    close_db,
    get_session_context,
    init_db,
    is_db_initialized,
)
from app.db.models import (
    Alert as DBAlert,
    Rule as DBRule,
    StateSnapshot,
    TelemetryEvent,
    Vehicle as DBVehicle,
)
from app.alerts.models import Alert as AlertModel, NotificationStatus
from app.telemetry.models import HealthResponse
from app.telemetry.ordering import init_queue, get_queue
from app.core.state import init_state_manager, get_state_manager
from app.core.processor import init_processor, get_processor
from app.rules.engine import init_engine, get_engine
from app.rules.models import EvaluationMode, Rule
from app.alerts.service import init_alert_service, get_alert_service, AlertConfig

# Configure logging.  Use the same level as the application settings so
# MOTORQ_LOG_LEVEL=DEBUG also enables diagnostics emitted by this module.
_settings = get_settings()
_log_level = getattr(logging, _settings.log_level.upper(), logging.INFO)
logging.basicConfig(
    level=_log_level,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
# Keep DEBUG focused on the window values used to explain windowed rules.
# Other application and dependency internals are noisy at DEBUG level.
logging.getLogger("app").setLevel(logging.INFO)
logging.getLogger("app.rules.engine").setLevel(_log_level)
for _noisy_logger in ("aiosqlite", "sqlalchemy", "httpx", "httpcore"):
    logging.getLogger(_noisy_logger).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Track startup time
_start_time: float = time.time()
_lifecycle_started = False
_LOCAL_USER_ID = "local-development-user"


class PersistenceBatcher:
    """
    Batch database writes for better throughput.

    Instead of writing every packet to the DB immediately, we queue raw event
    writes and processed snapshots, then flush them in batches (by size or
    time interval).
    """

    def __init__(self, batch_size: int = 100, flush_interval: float = 1.0):
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._pending_events: list[dict] = []
        self._pending_alerts: list[dict] = []
        self._pending_snapshots: list[dict] = []
        self._last_flush = time.time()
        self._lock = asyncio.Lock()
        self._flush_task: asyncio.Task | None = None

    async def start(self) -> None:
        """Start the periodic flush task used for partial batches."""
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = asyncio.create_task(
                self._run_periodic_flush(),
                name="motorq-persistence-flusher",
            )

    async def _run_periodic_flush(self) -> None:
        """Flush pending records even when no later packet arrives."""
        try:
            while True:
                await asyncio.sleep(self._flush_interval)
                try:
                    async with self._lock:
                        await self._flush()
                except Exception:
                    logger.exception("Persistence batcher periodic flush failed")
        except asyncio.CancelledError:
            raise

    async def stop(self) -> None:
        """Stop periodic flushing and persist the final partial batch."""
        if self._flush_task is not None:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
            self._flush_task = None

        async with self._lock:
            await self._flush()

    async def add(self, packet, alerts: list[Any]) -> None:
        """Queue a packet and its alerts for batch persistence."""
        async with self._lock:
            # Queue each raw accepted event.  Processing still evaluates one
            # merged packet, but persistence must retain the event history.
            raw_packets = packet.raw_packets or [{
                "vehicle_id": packet.vehicle_id,
                "event_time": packet.timestamp,
                "server_time": packet.ingested_at,
                "data": packet.payload,
                "fields_present": list(packet.payload.keys()),
                "source_event_id": packet.batch_id,
            }]
            for raw_packet in raw_packets:
                event_time = raw_packet.get("timestamp", raw_packet.get("event_time"))
                payload = raw_packet.get("payload", raw_packet.get("data", {}))
                self._pending_events.append({
                    "vehicle_id": raw_packet.get("vehicle_id", packet.vehicle_id),
                    "event_time": event_time,
                    "server_time": raw_packet.get("server_time", packet.ingested_at),
                    "data": payload,
                    "fields_present": list(payload.keys()),
                    "source_event_id": raw_packet.get(
                        "source_event_id", packet.batch_id
                    ),
                    "is_valid": True,
                })

            # Queue alerts
            for alert in alerts:
                self._pending_alerts.append({
                    "id": alert.id,
                    "rule_id": alert.rule_id,
                    "vehicle_id": alert.vehicle_id,
                    "triggered_at": alert.triggered_at,
                    "evaluated_state": alert.evaluated_state,
                    "cooldown_until": alert.cooldown_until,
                    "notification_status": alert.notification_status.value,
                })

            # Queue snapshot
            state_snapshot = get_state_manager().get_snapshot(packet.vehicle_id) or {}
            self._pending_snapshots.append({
                "vehicle_id": packet.vehicle_id,
                "snapshot_time": datetime.now(timezone.utc),
                "current_state": state_snapshot.get("current_state", {}),
                "window_states": {},
                "last_event_id": 0,  # Will be updated after insert
            })

            # Check if we should flush
            await self._check_and_flush(unlocked=False)

    async def _check_and_flush(self, unlocked: bool = True) -> None:
        """Check if we should flush and do so if needed."""
        should_flush = (
            len(self._pending_events) >= self._batch_size
            or (time.time() - self._last_flush) >= self._flush_interval
        )

        if should_flush and self._pending_events:
            await self._flush()

    async def _flush(self) -> None:
        """Write all pending items to DB in one transaction."""
        if not self._pending_events:
            return

        from app.db.database import batch_insert_events, batch_insert_alerts, batch_insert_snapshots

        async with get_session_context() as session:
            await batch_insert_events(session, self._pending_events)
            if self._pending_alerts:
                await batch_insert_alerts(session, self._pending_alerts)
            if self._pending_snapshots:
                await batch_insert_snapshots(session, self._pending_snapshots)
            await session.commit()

        logger.debug(
            f"Flushed {len(self._pending_events)} events, "
            f"{len(self._pending_alerts)} alerts, "
            f"{len(self._pending_snapshots)} snapshots"
        )

        self._pending_events.clear()
        self._pending_alerts.clear()
        self._pending_snapshots.clear()
        self._last_flush = time.time()

    async def flush(self) -> None:
        """Force flush all pending writes. Call on shutdown."""
        async with self._lock:
            await self._flush()


# Global batcher instance
_batcher: PersistenceBatcher | None = None


async def on_packet_processed(packet) -> None:
    """
    Callback when a MergedPacket is processed from the queue.

    Updates state, evaluates rules, and fires alerts.
    """
    state_manager = get_state_manager()
    if state_manager is None:
        return  # Not initialized yet

    rule_engine = get_engine()
    alert_service = get_alert_service()

    if alert_service is None:
        return  # Not initialized yet

    # Update the state and observation windows one raw input at a time.  The
    # queue preserves raw packets even when it merges them for rule evaluation;
    # consuming them here keeps the displayed window dynamic and complete.
    raw_packets = packet.raw_packets or [{
        "timestamp": packet.timestamp,
        "payload": packet.payload,
        "field_timestamps": packet.field_timestamps,
    }]
    for raw_packet in raw_packets:
        payload = raw_packet.get("payload", raw_packet.get("data", {}))
        timestamp = raw_packet.get(
            "timestamp",
            raw_packet.get("event_time", packet.timestamp),
        )
        field_timestamps = raw_packet.get("field_timestamps") or {
            field: timestamp for field in payload
        }
        await state_manager.update_state(
            vehicle_id=packet.vehicle_id,
            payload=payload,
            timestamp=timestamp,
            field_timestamps=field_timestamps,
        )

        for field, windows in state_manager.get_windows(
            packet.vehicle_id,
            list(payload),
        ).items():
            for window_name, values in windows.items():
                logger.info(
                    "Window update: vehicle=%s | %s.%s: %s",
                    packet.vehicle_id,
                    field,
                    window_name,
                    values,
                )

    # The active registry is loaded from and written to the database at the
    # application boundary; evaluation reads the same registry used by the API.
    rules = _rules_by_vehicle.get(packet.vehicle_id, [])
    # Evaluate each rule
    ledger_start = alert_service.ledger_size()
    for rule in rules:
        result = rule_engine.evaluate(rule, packet.vehicle_id)
        await alert_service.handle_evaluation(
            rule, result, result.state_snapshot
        )

    if _batcher is not None:
        await _batcher.add(packet, alert_service.get_alerts_since(ledger_start))


# Active rule registry.  SQLite/PostgreSQL is the durable source across
# restarts; this indexed view keeps the event path fast.
_rules_by_vehicle: dict[str, list[Rule]] = {
    "vehicle-001": [
        Rule(
            id="speed-limit",
            name="Speed Limit Alert",
            vehicle_id="vehicle-001",
            expression={">=": [{"var": "speed"}, 80]},
            required_fields=["speed"],
            priority=10,
        ),
    ],
    "vehicle-002": [
        Rule(
            id="engine-temp-high",
            name="Engine Temperature Alert",
            vehicle_id="vehicle-002",
            expression={">=": [{"var": "engine_temp"}, 95]},
            required_fields=["engine_temp"],
            priority=20,
        ),
    ],
}

# Compatibility name for existing local tooling; the registry above is the
# single in-process source used by both evaluation and the rules endpoints.
_demo_rules = _rules_by_vehicle


async def _persist_processed_packet(packet, alerts: list[Any]) -> None:
    """Persist the processed batch and snapshot when the DB is available."""
    if not is_db_initialized():
        return

    async with get_session_context() as session:
        event = await session.scalar(
            select(TelemetryEvent).where(
                TelemetryEvent.source_event_id == packet.batch_id
            )
        )
        if event is None:
            event = TelemetryEvent(
                vehicle_id=packet.vehicle_id,
                event_time=packet.timestamp,
                server_time=packet.ingested_at,
                data=packet.payload,
                fields_present=list(packet.payload),
                source_event_id=packet.batch_id,
                is_valid=True,
            )
            session.add(event)
            await session.flush()

        state_snapshot = get_state_manager().get_snapshot(packet.vehicle_id) or {}
        session.add(StateSnapshot(
            vehicle_id=packet.vehicle_id,
            snapshot_time=datetime.now(timezone.utc),
            current_state=state_snapshot.get("current_state", {}),
            window_states={},
            last_event_id=event.id,
        ))

        for alert in alerts:
            existing_alert = await session.scalar(
                select(DBAlert).where(DBAlert.id == alert.id)
            )
            if existing_alert is None:
                session.add(DBAlert(
                    id=alert.id,
                    rule_id=alert.rule_id,
                    vehicle_id=alert.vehicle_id,
                    triggered_at=alert.triggered_at,
                    evaluated_state=alert.evaluated_state,
                    cooldown_until=alert.cooldown_until,
                    notification_status=alert.notification_status.value,
                ))
        await session.commit()


async def _persist_vehicle(vehicle_id: str, field_ttls: dict[str, int]) -> None:
    """Upsert the local vehicle configuration in the persistence layer."""
    if not is_db_initialized():
        return
    async with get_session_context() as session:
        vehicle = await session.scalar(select(DBVehicle).where(DBVehicle.id == vehicle_id))
        if vehicle is None:
            session.add(DBVehicle(
                id=vehicle_id,
                user_id=_LOCAL_USER_ID,
                external_id=vehicle_id,
                name=vehicle_id,
                vehicle_type="car",
                field_ttls=field_ttls,
                vehicle_metadata={},
            ))
        else:
            vehicle.field_ttls = field_ttls
        await session.commit()


async def _persist_rule(rule: Rule) -> None:
    """Upsert a rule so a restart can restore the active registry."""
    if not is_db_initialized():
        return
    async with get_session_context() as session:
        stored = await session.scalar(select(DBRule).where(DBRule.id == rule.id))
        values = {
            "vehicle_id": rule.vehicle_id,
            "name": rule.name,
            "description": rule.description,
            "expression": rule.expression,
            "window_config": rule.window_config,
            "required_fields": rule.required_fields,
            "evaluation_mode": rule.evaluation_mode.value,
            "is_active": rule.is_active,
            "priority": rule.priority,
            "cooldown_seconds": rule.cooldown_seconds,
        }
        if stored is None:
            session.add(DBRule(id=rule.id, **values))
        else:
            for key, value in values.items():
                setattr(stored, key, value)
        await session.commit()


async def _load_persisted_configuration() -> None:
    """Restore active vehicles and rules before the processor starts."""
    if not is_db_initialized():
        return
    async with get_session_context() as session:
        vehicles = (
            await session.scalars(select(DBVehicle).where(DBVehicle.is_active.is_(True)))
        ).all()
        for vehicle in vehicles:
            get_state_manager().configure_vehicle(
                vehicle.id,
                field_ttls=vehicle.field_ttls,
            )

        stored_rules = (
            await session.scalars(select(DBRule).where(DBRule.is_active.is_(True)))
        ).all()
        for stored in stored_rules:
            rule = Rule(
                id=stored.id,
                name=stored.name,
                description=stored.description,
                vehicle_id=stored.vehicle_id,
                expression=stored.expression,
                required_fields=stored.required_fields,
                evaluation_mode=EvaluationMode(stored.evaluation_mode),
                window_config=stored.window_config,
                is_active=stored.is_active,
                priority=stored.priority,
                cooldown_seconds=stored.cooldown_seconds,
            )
            get_state_manager().configure_vehicle(
                rule.vehicle_id,
                window_config=rule.window_config,
            )
            rules = _rules_by_vehicle.setdefault(rule.vehicle_id, [])
            rules[:] = [existing for existing in rules if existing.id != rule.id]
            rules.append(rule)


async def _load_persisted_alerts() -> None:
    """Restore the alert ledger so history and cooldowns survive restart."""
    if not is_db_initialized():
        return
    async with get_session_context() as session:
        stored_alerts = (
            await session.scalars(select(DBAlert).order_by(DBAlert.triggered_at))
        ).all()
    alerts = [
        AlertModel(
            id=stored.id,
            rule_id=stored.rule_id,
            vehicle_id=stored.vehicle_id,
            triggered_at=stored.triggered_at,
            evaluated_state=stored.evaluated_state,
            resolved_at=stored.resolved_at,
            cooldown_until=stored.cooldown_until,
            notification_status=NotificationStatus(stored.notification_status),
            created_at=stored.created_at,
        )
        for stored in stored_alerts
    ]
    get_alert_service().restore_alerts(alerts)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: startup and shutdown."""
    global _lifecycle_started, _start_time, _batcher
    settings = get_settings()
    _start_time = time.time()
    logger.info(f"Starting MotorQ Telemetry Engine on {settings.host}:{settings.port}")
    logger.info(f"Packet offset: {settings.packet_offset_seconds}s")

    await init_db()

    # Initialize components
    init_queue(
        offset_seconds=settings.packet_offset_seconds,
        max_size=settings.max_queue_size,
    )
    init_state_manager()

    # Initialize persistence batcher
    _batcher = PersistenceBatcher(batch_size=100, flush_interval=1.0)
    await _batcher.start()

    await _load_persisted_configuration()
    init_engine(get_state_manager())
    init_alert_service(AlertConfig(cooldown_seconds=60, max_per_hour=100))

    # Keep the built-in demo rules visible in alert statistics and ready for
    # evaluation when the application is started without the simulator.
    alert_service = get_alert_service()
    for rules in _rules_by_vehicle.values():
        for rule in rules:
            alert_service.register_rule(rule)
    await _load_persisted_alerts()

    async def local_notification_sink(event) -> None:
        logger.info(
            "Notification accepted by local sink: alert=%s rule=%s vehicle=%s",
            event.alert.id,
            event.rule_name,
            event.vehicle_id,
        )

    alert_service.set_callback(local_notification_sink)

    # Initialize and start the queue processor
    processor = init_processor(on_process=on_packet_processed)
    await processor.start()
    _lifecycle_started = True

    logger.info("All components initialized")

    yield

    # Shutdown
    logger.info("Shutting down...")

    shutdown_processor = get_processor()
    if shutdown_processor:
        await shutdown_processor.stop()

    # Stop periodic flushing after processing has stopped, then flush the
    # final partial batch before closing the database.
    if _batcher:
        await _batcher.stop()
        logger.info("Persistence batcher flushed")
    _lifecycle_started = False
    await close_db()

    logger.info("Shutdown complete")


async def require_api_key(
    x_motorq_api_key: str | None = Header(default=None),
) -> None:
    """Enforce an API key when the deployment config enables one."""
    configured_key = get_settings().api_key
    if configured_key and x_motorq_api_key != configured_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key",
        )


# Create FastAPI app
app = FastAPI(
    title="MotorQ Telemetry Rule Engine",
    description="Vehicle telemetry ingestion with real-time rule evaluation",
    version="0.1.0",
    lifespan=lifespan,
    dependencies=[Depends(require_api_key)],
)

# CORS for future web dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-MotorQ-API-Key"],
)

# Include routers
from app.telemetry.router import router as telemetry_router

app.include_router(telemetry_router)


# === Health Endpoints ===

@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Basic health check."""
    queue = get_queue()
    processor = get_processor()
    metrics = queue.get_metrics()

    return HealthResponse(
        status="healthy",
        queue_size=queue.size(),
        uptime_seconds=time.time() - _start_time,
        processor_running=bool(processor and processor.is_running),
        database_initialized=is_db_initialized(),
        dead_letter_count=metrics["dead_letters"],
        processor_failed_count=processor.failed_count if processor else 0,
    )


@app.get("/ready")
async def readiness_check() -> dict[str, str]:
    """Readiness check."""
    processor = get_processor()
    ready = (
        _lifecycle_started
        and processor is not None
        and processor.is_running
        and is_db_initialized()
    )
    return {
        "status": "ready" if ready else "not_ready",
        "processor_running": str(bool(processor and processor.is_running)).lower(),
        "database_initialized": str(is_db_initialized()).lower(),
    }


# === State & Stats Endpoints ===

@app.get("/state")
async def get_all_state() -> dict[str, Any]:
    """Get current state of all vehicles."""
    state_mgr = get_state_manager()
    result = state_mgr.get_stats()
    result["vehicles"] = {
        vehicle_id: state_mgr.get_snapshot(vehicle_id)
        for vehicle_id in result["vehicle_ids"]
    }
    return result


@app.get("/state/{vehicle_id}")
async def get_vehicle_state(vehicle_id: str) -> dict[str, Any]:
    """Get state for a specific vehicle."""
    state_mgr = get_state_manager()
    snapshot = state_mgr.get_snapshot(vehicle_id)
    if snapshot is None:
        return {"error": "vehicle not found"}
    return {
        "vehicle_id": vehicle_id,
        "state": snapshot["current_state"],
        "last_updates": snapshot["last_updates"],
        "field_freshness": snapshot["field_freshness"],
        "field_ttls": snapshot["field_ttls"],
    }


@app.get("/alerts")
async def get_alerts(
    vehicle_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict[str, Any]:
    """Get recent alerts."""
    alert_svc = get_alert_service()
    alerts = alert_svc.get_recent_alerts(vehicle_id=vehicle_id, limit=limit)
    return {
        "alerts": [a.model_dump() for a in alerts],
        "stats": alert_svc.get_stats(),
    }


@app.get("/alerts/stats")
async def get_alert_stats() -> dict[str, Any]:
    """Get alert statistics."""
    return get_alert_service().get_stats()


# === Vehicles and rules ===


class CreateVehicleRequest(BaseModel):
    vehicle_id: str
    field_ttls: dict[str, int] = Field(default_factory=dict)
    window_config: dict[str, dict[str, int]] = Field(default_factory=dict)


@app.post("/vehicles")
async def create_vehicle(request: CreateVehicleRequest) -> dict[str, Any]:
    """Register a vehicle and its state/window configuration in memory."""
    state = get_state_manager().configure_vehicle(
        vehicle_id=request.vehicle_id,
        field_ttls=request.field_ttls,
        window_config=request.window_config,
    )
    await _persist_vehicle(request.vehicle_id, request.field_ttls)
    return {
        "status": "registered",
        "vehicle_id": state.vehicle_id,
        "field_ttls": state.get_field_ttls(),
        "window_config": request.window_config,
    }


@app.get("/vehicles")
async def list_vehicles() -> dict[str, Any]:
    """List vehicles currently held by the in-memory state manager."""
    state_mgr = get_state_manager()
    return {"vehicle_ids": state_mgr.get_all_vehicle_ids()}


# === Demo: Add Rules ===

class AddRuleRequest(BaseModel):
    vehicle_id: str
    rule_id: str
    name: str
    description: str | None = None
    expression: dict[str, Any]
    required_fields: list[str]
    evaluation_mode: EvaluationMode = EvaluationMode.POINT
    window_config: dict[str, Any] | None = None
    cooldown_seconds: int | None = None
    priority: int = 0
    is_active: bool = True


@app.post("/rules")
async def add_rule(request: AddRuleRequest) -> dict[str, str]:
    """Create or replace one rule in the active registry."""

    rule = Rule(
        id=request.rule_id,
        name=request.name,
        description=request.description,
        vehicle_id=request.vehicle_id,
        expression=request.expression,
        required_fields=request.required_fields,
        evaluation_mode=request.evaluation_mode,
        window_config=request.window_config,
        cooldown_seconds=request.cooldown_seconds,
        priority=request.priority,
        is_active=request.is_active,
    )

    for existing_vehicle_id, existing_rules in _rules_by_vehicle.items():
        if existing_vehicle_id != request.vehicle_id and any(
            existing.id == rule.id for existing in existing_rules
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Rule ID '{rule.id}' already belongs to another vehicle.",
            )

    # A rule may be posted before the first telemetry packet.  Registering its
    # window configuration here ensures the first processed packet populates
    # the ring buffer used by window rules.
    get_state_manager().configure_vehicle(
        vehicle_id=request.vehicle_id,
        window_config=request.window_config,
    )

    rules = _rules_by_vehicle.setdefault(request.vehicle_id, [])
    duplicate = next(
        (existing for existing in rules if existing.id == rule.id),
        None,
    )
    if duplicate is not None:
        rules[:] = [existing for existing in rules if existing.id != rule.id]
        get_alert_service().unregister_rule(duplicate.id)
        result_status = "updated"
    else:
        result_status = "added"
    rules.append(rule)
    get_alert_service().register_rule(rule)
    await _persist_rule(rule)
    logger.info(f"Added rule {rule.id} for vehicle {request.vehicle_id}")

    return {"status": result_status, "rule_id": rule.id}


@app.get("/rules")
async def list_rules(vehicle_id: str | None = None) -> dict[str, Any]:
    """List all rules."""
    if vehicle_id:
        rules = _rules_by_vehicle.get(vehicle_id, [])
    else:
        rules = [r for rules in _rules_by_vehicle.values() for r in rules]

    return {"rules": [r.model_dump() for r in rules]}


@app.delete("/rules/{rule_id}")
async def deactivate_rule(rule_id: str) -> dict[str, str]:
    """Deactivate a rule without removing its audit record."""
    for vehicle_id, rules in _rules_by_vehicle.items():
        for index, rule in enumerate(rules):
            if rule.id == rule_id:
                rules[index] = rule.model_copy(update={"is_active": False})
                get_alert_service().unregister_rule(rule_id)
                await _persist_rule(rules[index])
                return {"status": "deactivated", "rule_id": rule_id}
    raise HTTPException(status_code=404, detail="Rule not found")
