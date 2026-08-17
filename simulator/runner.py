"""Run telemetry scenarios against a live MotorQ FastAPI server."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

sys.path.insert(0, ".")

if __package__:
    from .api_client import ApiClient
    from .printer import Printer
    from .scenarios import SCENARIOS
else:
    from api_client import ApiClient
    from printer import Printer
    from scenarios import SCENARIOS


SCENARIO_ORDER = [
    "sparse_fields",
    "out_of_order",
    "cooldown",
    "multi_vehicle",
    "windowed_rule",
    "live_ring_buffer",
]


def get_scenario_rules(scenario_name: str, vehicle_id: str) -> list[dict[str, Any]]:
    """Build API rule payloads for a scenario."""
    templates: dict[str, dict[str, Any]] = {
        "sparse_fields": {
            "name": "Speed and engine temperature check",
            "expression": {
                "and": [
                    {">": [{"var": "speed"}, 80]},
                    {">": [{"var": "engine_temp"}, 90]},
                ]
            },
            "required_fields": ["speed", "engine_temp"],
            "cooldown_seconds": 5,
            "priority": 10,
        },
        "out_of_order": {
            "name": "Ordered speed alert",
            "expression": {">=": [{"var": "speed"}, 80]},
            "required_fields": ["speed"],
            "cooldown_seconds": 2,
            "priority": 10,
        },
        "cooldown": {
            "name": "Speed alert with cooldown",
            "expression": {">": [{"var": "speed"}, 80]},
            "required_fields": ["speed"],
            "cooldown_seconds": 10,
            "priority": 10,
        },
        "multi_vehicle": {
            "name": "Fleet speed alert",
            "expression": {">": [{"var": "speed"}, 80]},
            "required_fields": ["speed"],
            "cooldown_seconds": 2,
            "priority": 10,
        },
        "windowed_rule": {
            "name": "Average speed window alert",
            "expression": {">=": [{"avg": [{"var": "speed"}]}, 80]},
            "evaluation_mode": "window",
            "window_config": {"speed": {"10s": 30}},
            "required_fields": ["speed"],
            "cooldown_seconds": 5,
            "priority": 10,
        },
        "live_ring_buffer": {
            "name": "Live ring buffer monitor",
            "expression": {">": [{"var": "speed"}, 50]},
            "evaluation_mode": "window",
            "window_config": {"speed": {"10s": 30}},
            "required_fields": ["speed"],
            "cooldown_seconds": 2,
            "priority": 10,
        },
    }
    template = templates[scenario_name].copy()
    template["id"] = f"{vehicle_id}-{scenario_name}-rule"
    return [template]


def get_vehicle_config(scenario_name: str) -> dict[str, Any]:
    """Return state configuration needed by the scenario."""
    if scenario_name == "sparse_fields":
        return {"ttl_config": {"default": 60}, "window_config": {}}
    if scenario_name == "windowed_rule":
        return {"ttl_config": {}, "window_config": {"speed": {"10s": 30}}}
    if scenario_name == "live_ring_buffer":
        return {"ttl_config": {}, "window_config": {"speed": {"10s": 30}}}
    return {"ttl_config": {}, "window_config": {}}


async def send_event(
    client: ApiClient,
    vehicle_id: str,
    event_spec: dict[str, Any],
    speed: float,
    previous_arrival_offset: float,
    wait_each: bool,
    timeout: float,
) -> float:
    arrival_offset = float(event_spec.get("arrival_offset", event_spec["offset"]))
    delay = max(0.0, (arrival_offset - previous_arrival_offset) / speed)
    if delay:
        await asyncio.sleep(delay)

    now = datetime.now(timezone.utc)
    vehicle_time = now + timedelta(
        seconds=float(event_spec.get("vehicle_offset", 0))
    )
    if "timestamp_age" in event_spec:
        vehicle_time -= timedelta(seconds=float(event_spec["timestamp_age"]))

    fields = event_spec.get("fields", {})
    if not fields:
        Printer.event(
            float(event_spec["offset"]),
            fields,
            {"processing_status": "skipped"},
        )
        return max(previous_arrival_offset, arrival_offset)

    # Calculate vehicle timestamp offset for display
    vehicle_offset = event_spec.get("vehicle_offset", 0)
    vehicle_time_display = float(event_spec["offset"]) + vehicle_offset
    display_str = f"(vehicle_t={vehicle_time_display:.1f}s)" if vehicle_offset != 0 else ""

    result = await client.send_telemetry(
        vehicle_id=vehicle_id,
        fields=fields,
        server_time=now,
        vehicle_time=vehicle_time,
        wait_for_processing=wait_each,
        processing_timeout=timeout,
    )
    Printer.event(float(event_spec["offset"]), fields, result, vehicle_time=vehicle_time_display)
    return max(previous_arrival_offset, arrival_offset)


async def run_single_vehicle_scenario(
    client: ApiClient,
    scenario: dict[str, Any],
    scenario_key: str,
    speed: float,
    wait_each: bool,
    timeout: float,
) -> None:
    Printer.scenario_header(scenario["name"])

    config = get_vehicle_config(scenario_key)
    vehicle = await client.create_vehicle(
        scenario["vehicle"],
        ttl_config=config["ttl_config"],
        window_config=config["window_config"],
    )
    vehicle_id = vehicle["id"]
    for rule in get_scenario_rules(scenario_key, vehicle_id):
        await client.create_rule(vehicle_id, rule)

    arrival_offset = 0.0
    for event_spec in scenario["events"]:
        arrival_offset = await send_event(
            client,
            vehicle_id,
            event_spec,
            speed,
            arrival_offset,
            wait_each,
            timeout,
        )
        if scenario_key == "windowed_rule":
            current_offset = float(event_spec["offset"])
            window_values = [
                float(item["fields"]["speed"])
                for item in scenario["events"]
                if current_offset - 10 <= float(item["offset"]) <= current_offset
            ]
            print(
                f"window={window_values}",
                # f"average={sum(window_values) / len(window_values):.2f}",
                flush=True,
            )

    observation = await client.wait_for_processing(
        vehicle_id,
        timeout=timeout,
    )
    Printer.scenario_result(vehicle_id, observation)
    Printer.scenario_end()


async def run_multi_vehicle_scenario(
    client: ApiClient,
    scenario: dict[str, Any],
    speed: float,
    wait_each: bool,
    timeout: float,
) -> None:
    Printer.scenario_header(scenario["name"])

    vehicle_ids: dict[str, str] = {}
    for name in scenario["vehicles"]:
        vehicle = await client.create_vehicle(name)
        vehicle_ids[name] = vehicle["id"]
        for rule in get_scenario_rules("multi_vehicle", vehicle["id"]):
            await client.create_rule(vehicle["id"], rule)

    arrival_offset = 0.0
    for event_spec in scenario["events"]:
        vehicle_name = event_spec["vehicle"]
        event_with_fields = dict(event_spec)
        event_with_fields["fields"] = event_spec.get("fields", {})
        arrival_offset = await send_event(
            client,
            vehicle_ids[vehicle_name],
            event_with_fields,
            speed,
            arrival_offset,
            wait_each,
            timeout,
        )

    for name, vehicle_id in vehicle_ids.items():
        observation = await client.wait_for_processing(vehicle_id, timeout=timeout)
        Printer.scenario_result(vehicle_id, observation, label=name)
    Printer.scenario_end()


async def run(args: argparse.Namespace) -> None:
    async with ApiClient(
        base_url=args.base_url,
        run_id=args.run_id,
    ) as client:
        health = await client.health()
        print(
            f"Connected to {client.base_url} "
            f"(queue={health.get('queue_size', '?')})"
        )

        selected = SCENARIO_ORDER if args.scenario == "all" else [args.scenario]
        for scenario_key in selected:
            scenario = SCENARIOS[scenario_key]
            if "vehicles" in scenario:
                await run_multi_vehicle_scenario(
                    client,
                    scenario,
                    args.speed,
                    args.wait_each,
                    args.timeout,
                )
            else:
                await run_single_vehicle_scenario(
                    client,
                    scenario,
                    scenario_key,
                    args.speed,
                    args.wait_each,
                    args.timeout,
                )

        print(f"\nSimulator run complete. Run ID: {client.run_id}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=None,
        help="MotorQ API base URL (default: MOTORQ_SIMULATOR_BASE_URL or localhost:8000)",
    )
    parser.add_argument(
        "--scenario",
        choices=["all", *SCENARIO_ORDER],
        default="all",
        help="Scenario to run (default: all)",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=4.0,
        help=(
            "Transport speed multiplier only; backend cooldowns, TTLs, and "
            "windows remain wall-clock seconds"
        ),
    )
    parser.add_argument(
        "--wait-each",
        action="store_true",
        help="Wait for each packet to be processed before sending the next one",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=12.0,
        help="Seconds to wait for backend processing after a scenario (default: 12)",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Prefix for generated vehicle/rule IDs (default: random sim-* value)",
    )
    args = parser.parse_args()
    if args.speed <= 0:
        parser.error("--speed must be greater than zero")
    if args.timeout <= 0:
        parser.error("--timeout must be greater than zero")
    return args


if __name__ == "__main__":
    try:
        asyncio.run(run(parse_args()))
    except RuntimeError as exc:
        print(f"Simulator error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
