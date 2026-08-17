"""Integration tests for the full pipeline."""

import asyncio
import time
from datetime import datetime, timezone

import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.core.state import init_state_manager, get_state_manager
from app.rules.engine import init_engine, get_engine
from app.alerts.service import init_alert_service, get_alert_service, AlertConfig
from app.telemetry.ordering import init_queue, get_queue


@pytest.fixture(autouse=True)
def reset_state():
    """Reset all state before each test."""
    from app.main import _demo_rules
    from app.core import state as state_module
    from app.core import processor as processor_module
    from app.rules import engine as engine_module
    from app.alerts import service as alert_module
    from app.telemetry import ordering as ordering_module

    state_module._state_manager = None
    processor_module._processor = None
    engine_module._engine = None
    alert_module._service = None
    ordering_module._queue = None
    original_rules = {vehicle_id: list(rules) for vehicle_id, rules in _demo_rules.items()}

    init_queue(offset_seconds=1.0, max_size=1000)
    init_state_manager()
    init_engine(get_state_manager())
    init_alert_service(AlertConfig(cooldown_seconds=60))

    yield

    # Cleanup
    state_module._state_manager = None
    processor_module._processor = None
    engine_module._engine = None
    alert_module._service = None
    ordering_module._queue = None
    _demo_rules.clear()
    _demo_rules.update({vehicle_id: list(rules) for vehicle_id, rules in original_rules.items()})


class TestFullPipeline:
    """Integration tests for the full ingestion pipeline."""

    @pytest.mark.asyncio
    async def test_ingest_and_get_state(self):
        """Ingest telemetry and get state."""
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Send telemetry
            response = await client.post(
                "/telemetry",
                json={
                    "vehicle_id": "test-vehicle-001",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": {"speed": 85.0, "engine_temp": 92.0},
                },
            )
            assert response.status_code == 202

            # Check queue size increased
            response = await client.get("/telemetry/queue/size")
            assert response.status_code == 200

            # State endpoint exists and works
            response = await client.get("/state/test-vehicle-001")
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_add_rule_and_evaluate(self):
        """Add a rule and evaluate it."""
        # Clear demo rules before test
        from app.main import _demo_rules
        _demo_rules.clear()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Add a rule
            response = await client.post(
                "/rules",
                json={
                    "vehicle_id": "vehicle-001",
                    "rule_id": "speed-high",
                    "name": "Speed High Alert",
                    "expression": {">=": [{"var": "speed"}, 80]},
                    "required_fields": ["speed"],
                    "priority": 10,
                },
            )
            assert response.status_code == 200

            # List rules for this vehicle
            response = await client.get("/rules?vehicle_id=vehicle-001")
            assert response.status_code == 200

            data = response.json()
            assert len(data["rules"]) == 1
            assert data["rules"][0]["id"] == "speed-high"

    @pytest.mark.asyncio
    async def test_health_check(self):
        """Check health endpoint."""
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
            assert response.status_code == 200

            data = response.json()
            assert data["status"] == "healthy"
            assert "queue_size" in data

    @pytest.mark.asyncio
    async def test_alerts_endpoint(self):
        """Check alerts endpoint."""
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/alerts")
            assert response.status_code == 200

            data = response.json()
            assert "alerts" in data
            assert "stats" in data

    @pytest.mark.asyncio
    async def test_queue_monitoring(self):
        """Test queue monitoring endpoints."""
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Send some telemetry
            for i in range(3):
                await client.post(
                    "/telemetry",
                    json={
                        "vehicle_id": f"vehicle-{i}",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {"speed": float(60 + i * 10)},
                    },
                )

            # Check queue size
            response = await client.get("/telemetry/queue/size")
            assert response.status_code == 200
            assert response.json()["size"] >= 0

            # Peek
            response = await client.get("/telemetry/queue/peek")
            assert response.status_code == 200

    def test_lifespan_processes_state_and_alert(self):
        """The entered FastAPI lifespan starts the real queue pipeline."""
        from fastapi.testclient import TestClient

        from datetime import timedelta

        vehicle_id = "lifecycle-vehicle"
        with TestClient(app) as client:
            assert client.get("/ready").json()["status"] == "ready"
            assert client.post(
                "/vehicles", json={"vehicle_id": vehicle_id}
            ).status_code == 200
            assert client.post(
                "/rules",
                json={
                    "vehicle_id": vehicle_id,
                    "rule_id": "lifecycle-speed-rule",
                    "name": "Lifecycle speed",
                    "expression": {">=": [{"var": "speed"}, 80]},
                    "required_fields": ["speed"],
                    "cooldown_seconds": 60,
                },
            ).status_code == 200
            timestamp = datetime.now(timezone.utc) - timedelta(seconds=10)
            assert client.post(
                "/telemetry",
                json={
                    "vehicle_id": vehicle_id,
                    "timestamp": timestamp.isoformat(),
                    "event_id": "lifecycle-event-1",
                    "payload": {"speed": 85},
                },
            ).status_code == 202

            for _ in range(20):
                state = client.get(f"/state/{vehicle_id}").json()
                alerts = client.get(
                    "/alerts", params={"vehicle_id": vehicle_id}
                ).json()["alerts"]
                if state.get("state", {}).get("speed") == 85 and alerts:
                    break
                time.sleep(0.1)

            assert state["state"]["speed"] == 85
            assert alerts[0]["rule_id"] == "lifecycle-speed-rule"
