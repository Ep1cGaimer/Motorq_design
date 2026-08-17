"""Tests for the telemetry API endpoint."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    """Create a test client."""
    return TestClient(app)


@pytest.fixture(autouse=True)
def reset_queue():
    """Reset the global queue before each test."""
    from app.telemetry import ordering as ordering_module

    ordering_module._queue = None
    yield
    ordering_module._queue = None


class TestTelemetryEndpoint:
    """Tests for POST /telemetry."""

    def test_ingest_valid_packet(self, client):
        """Should accept valid telemetry packet."""
        response = client.post(
            "/telemetry",
            json={
                "vehicle_id": "test-vehicle-001",
                "timestamp": "2026-08-17T10:30:00Z",
                "payload": {"speed": 85.5, "engine_temp": 92.0},
            },
        )

        assert response.status_code == 202
        data = response.json()
        assert data["status"] == "queued"
        assert "queue_size" in data
        assert "received_at" in data

    def test_ingest_multiple_packets(self, client):
        """Should handle multiple packets in sequence."""
        for i in range(5):
            response = client.post(
                "/telemetry",
                json={
                    "vehicle_id": f"vehicle-{i}",
                    "timestamp": "2026-08-17T10:30:00Z",
                    "payload": {"speed": 80 + i},
                },
            )
            assert response.status_code == 202

        # Check queue size
        response = client.get("/telemetry/queue/size")
        assert response.json()["size"] == 5

    def test_missing_vehicle_id(self, client):
        """Should reject packet without vehicle_id."""
        response = client.post(
            "/telemetry",
            json={
                "timestamp": "2026-08-17T10:30:00Z",
                "payload": {"speed": 85},
            },
        )

        assert response.status_code == 422  # Validation error

    def test_missing_timestamp(self, client):
        """Should reject packet without timestamp."""
        response = client.post(
            "/telemetry",
            json={
                "vehicle_id": "test-001",
                "payload": {"speed": 85},
            },
        )

        assert response.status_code == 422

    def test_missing_payload(self, client):
        """Should reject packet without payload."""
        response = client.post(
            "/telemetry",
            json={
                "vehicle_id": "test-001",
                "timestamp": "2026-08-17T10:30:00Z",
            },
        )

        assert response.status_code == 422

    def test_empty_payload_rejected(self, client):
        """Empty telemetry payloads should be rejected at the API boundary."""
        response = client.post(
            "/telemetry",
            json={
                "vehicle_id": "test-001",
                "timestamp": "2026-08-17T10:30:00Z",
                "payload": {},
            },
        )

        assert response.status_code == 422


class TestQueueEndpoints:
    """Tests for queue monitoring endpoints."""

    def test_queue_size_empty(self, client):
        """Should return 0 for empty queue."""
        response = client.get("/telemetry/queue/size")
        assert response.json()["size"] == 0

    def test_queue_peek_empty(self, client):
        """Should return message when queue is empty."""
        response = client.get("/telemetry/queue/peek")
        assert response.json()["message"] == "Queue is empty"

    def test_queue_peek_with_data(self, client):
        """Should return next vehicle info."""
        # Add a packet
        client.post(
            "/telemetry",
            json={
                "vehicle_id": "test-001",
                "timestamp": "2026-08-17T10:30:00Z",
                "payload": {"speed": 85},
            },
        )

        # Peek
        response = client.get("/telemetry/queue/peek")
        data = response.json()

        assert data["next_vehicle_id"] == "test-001"
        assert "test-001" in data["waiting_vehicles"]
        assert data["total_packets"] == 1


class TestHealthEndpoints:
    """Tests for health check endpoints."""

    def test_health_check(self, client):
        """Health endpoint should return status."""
        response = client.get("/health")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "queue_size" in data
        assert "uptime_seconds" in data

    def test_readiness_check(self, client):
        """An app not entered through lifespan must not claim readiness."""
        response = client.get("/ready")

        assert response.status_code == 200
        assert response.json()["status"] == "not_ready"
