"""HTTP client used by the simulator to drive the real FastAPI backend."""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx


class ApiClient:
    """Small async client for the public MotorQ API.

    The simulator deliberately contains no rule evaluation or alert
    deduplication logic.  It creates vehicles and rules through the API,
    posts telemetry, and reads the resulting state and alerts back from the
    server.  This makes a simulator run exercise the same queue, state,
    window, JSONLogic, and cooldown code as a real vehicle would.
    """

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 10.0,
        run_id: str | None = None,
    ) -> None:
        configured_url = base_url or os.getenv("MOTORQ_SIMULATOR_BASE_URL") or "http://127.0.0.1:8000"
        self.base_url = configured_url.rstrip("/")
        self.run_id = run_id or f"sim-{uuid.uuid4().hex[:8]}"
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
        )
        self.vehicles: dict[str, dict[str, Any]] = {}
        self.rules: list[dict[str, Any]] = []
        self.alerts: list[dict[str, Any]] = []
        self._seen_alert_ids: set[str] = set()

    async def __aenter__(self) -> "ApiClient":
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs) -> dict[str, Any]:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise RuntimeError(
                f"Could not reach MotorQ backend at {self.base_url}. "
                "Start it with `python run.py` before running the simulator."
            ) from exc

        if response.is_error:
            detail = response.text[:500]
            raise RuntimeError(
                f"MotorQ API {method} {path} failed with "
                f"HTTP {response.status_code}: {detail}"
            )
        return response.json()

    async def health(self) -> dict[str, Any]:
        """Check that the backend is reachable and initialized."""
        return await self._request("GET", "/health")

    @staticmethod
    def _slug(value: str) -> str:
        return re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-") or "vehicle"

    async def create_vehicle(
        self,
        name: str,
        ttl_config: dict[str, int] | None = None,
        window_config: dict[str, dict[str, int]] | None = None,
    ) -> dict[str, Any]:
        """Register a simulator vehicle in the backend state manager."""
        vehicle_id = f"{self.run_id}-{self._slug(name)}"
        data = await self._request(
            "POST",
            "/vehicles",
            json={
                "vehicle_id": vehicle_id,
                "field_ttls": ttl_config or {},
                "window_config": window_config or {},
            },
        )
        vehicle = {
            "id": vehicle_id,
            "name": name,
            "field_ttls": data.get("field_ttls", ttl_config or {}),
            "window_config": window_config or {},
        }
        self.vehicles[name] = vehicle
        return vehicle

    async def create_rule(self, vehicle_id: str, rule: dict[str, Any]) -> dict[str, Any]:
        """Create a rule through POST /rules and return the server response."""
        request = {
            "vehicle_id": vehicle_id,
            "rule_id": rule.get("id") or rule.get("rule_id") or f"rule-{len(self.rules) + 1}",
            "name": rule["name"],
            "expression": rule["expression"],
            "required_fields": rule.get("required_fields", []),
            "evaluation_mode": rule.get("evaluation_mode", "point"),
            "window_config": rule.get("window_config"),
            "cooldown_seconds": rule.get("cooldown_seconds"),
            "priority": rule.get("priority", 0),
        }
        data = await self._request("POST", "/rules", json=request)
        created = {**request, **data, "id": request["rule_id"]}
        self.rules.append(created)
        return created

    async def send_telemetry(
        self,
        vehicle_id: str,
        fields: dict[str, Any],
        server_time: datetime | None = None,
        vehicle_time: datetime | None = None,
        wait_for_processing: bool = False,
        processing_timeout: float = 12.0,
    ) -> dict[str, Any]:
        """Post one packet and optionally observe its backend result.

        ``vehicle_time`` is the timestamp sent to the backend.  ``server_time``
        remains accepted for compatibility with the original scenario API;
        the telemetry endpoint intentionally evaluates ordering from the
        vehicle timestamp only.
        """
        timestamp = vehicle_time or server_time or datetime.now(timezone.utc)
        queued = await self._request(
            "POST",
            "/telemetry",
            json={
                "vehicle_id": vehicle_id,
                "timestamp": timestamp.isoformat(),
                "payload": fields,
            },
        )

        result: dict[str, Any] = {
            **queued,
            "vehicle_id": vehicle_id,
            "fields": fields,
            "processing_status": "queued",
            "alert_fired": False,
            "alerts": [],
        }
        if wait_for_processing:
            result.update(
                await self.wait_for_processing(
                    vehicle_id,
                    fields=fields,
                    timeout=processing_timeout,
                )
            )
        return result

    async def get_state(self, vehicle_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/state/{vehicle_id}")

    async def get_queue(self) -> dict[str, Any]:
        return await self._request("GET", "/telemetry/queue/peek")

    async def get_alerts(
        self,
        vehicle_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit}
        if vehicle_id:
            params["vehicle_id"] = vehicle_id
        data = await self._request("GET", "/alerts", params=params)
        alerts = data.get("alerts", [])
        self.alerts = alerts
        return alerts

    async def observe_vehicle(self, vehicle_id: str) -> dict[str, Any]:
        """Read state and alerts, marking newly fired alerts for the caller."""
        state = await self.get_state(vehicle_id)
        alerts = await self.get_alerts(vehicle_id=vehicle_id)
        new_alerts = [
            alert for alert in alerts
            if alert.get("id") not in self._seen_alert_ids
        ]
        for alert in alerts:
            alert_id = alert.get("id")
            if isinstance(alert_id, str):
                self._seen_alert_ids.add(alert_id)

        return {
            "state": state.get("state", {}),
            "state_snapshot": state,
            "alerts": alerts,
            "new_alerts": new_alerts,
            "alert_fired": bool(new_alerts),
            "alert_name": new_alerts[-1].get("message") if new_alerts else None,
            "processing_status": "processed",
        }

    async def wait_for_processing(
        self,
        vehicle_id: str,
        fields: dict[str, Any] | None = None,
        timeout: float = 12.0,
        poll_interval: float = 0.1,
    ) -> dict[str, Any]:
        """Wait until this vehicle leaves the backend queue, then observe it."""
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            queue = await self.get_queue()
            waiting = queue.get("waiting_vehicles", [])
            if vehicle_id not in waiting:
                observation = await self.observe_vehicle(vehicle_id)
                if not fields or all(field in observation["state"] for field in fields):
                    return observation
            await asyncio.sleep(poll_interval)

        observation = await self.observe_vehicle(vehicle_id)
        observation["processing_status"] = "timeout"
        return observation

    async def reset(self) -> None:
        """Reset only client bookkeeping; backend data is intentionally preserved."""
        self.vehicles.clear()
        self.rules.clear()
        self.alerts.clear()
        self._seen_alert_ids.clear()
