# Vehicle Telemetry Rule Engine - Design Artifacts

## Problem Statement

Build a backend system that processes vehicle telemetry data in near real-time and triggers alerts based on user-defined rules.

### Data Characteristics

- Vehicles send telemetry data every ~5 seconds
- Fields arrive sparsely: at t1 only speed, at t2 only odometer, at t3 both or none
- Multiple vehicles per user, high volume (10k+ vehicles)
- Timestamps may vary (vehicle clock drift, network delay)

### Rule Types

1. **Point-in-time rules**: Evaluate state at a single moment
   - Example: "alert if speed > 80 AND engine_temp > 90"

2. **Windowed rules**: Evaluate over a sequence of data points
   - Example: "alert if average speed over last 10 readings > 80"

### Key Requirements

- Near real-time: alerts fire within seconds of condition met
- No incomplete state: rule only fires when all required fields are fresh
- Staleness handling: per-field TTL to distinguish between "old but valid" vs "unknown"
- Alert deduplication: configurable cooldown between repeated alerts
- Multiple vehicles: single async worker handles many vehicles

### Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Rule expression | JSONLogic | User-defined rules as JSON, no custom DSL |
| State storage | In-memory (Redis option) | Sub-ms read for real-time eval |
| Persistence | PostgreSQL + TimescaleDB | Time-series optimization + relational power |
| Evaluation trigger | Event-driven | On each telemetry event, not periodic |
| Window storage | Ring buffers | Fixed memory, O(1) insert |

## Done

### design.md
Initial notes on issues and considerations.

### design_v2.md
Refined design in 18 concise points covering:
- Heap-based queue for packet ordering
- Event-driven evaluation
- In-memory state with Redis option
- PostgreSQL + TimescaleDB for persistence
- JSONLogic for rule expressions
- Staleness handling, ring buffers, alert cooldown

### schema.md
Database schema design with:
- PostgreSQL + TimescaleDB rationale
- Entity relationships (users, vehicles, rules, alerts, telemetry_events, state_snapshots)
- Field TTL configuration per vehicle
- Ring buffer structure for windows
- Migration strategy

### simulator/
Telemetry simulator for testing and demo.

#### scenarios.py
Scenario definitions (events + edge case injection):
- sparse_fields: missing fields, staleness recovery
- out_of_order: packet reordering
- cooldown: alert deduplication
- multi_vehicle: multiple vehicles
- windowed_rule: average over last N points

#### api_client.py
Mock rule engine client that:
- Creates vehicles and rules
- Sends telemetry events
- Evaluates rules (freshness check, JSONLogic expressions, cooldown)
- Returns suppression/alert results

#### runner.py
Entry point that runs scenarios and prints results.

#### printer.py
Console output formatting.

## Upcoming

### FastAPI Backend
Real API implementation with:
- `/vehicles` - create/manage vehicles
- `/vehicles/{id}/rules` - create rules per vehicle
- `/telemetry` - ingest telemetry events
- `/alerts` - query fired alerts

### Real Rule Engine
Move rule evaluation from mock to actual FastAPI with:
- JSONLogic evaluation
- Per-field staleness checks
- Window buffer management
- Cooldown management

### State Persistence
Add:
- Periodic state snapshots
- Telemetry event logging
- WAL for crash recovery

### Redis Integration (scale)
Move in-memory state to Redis for:
- Multi-worker support
- Persistence across restarts

### Multi-Resolution Windows
Handle hour-long windows:
- Store aggregated summaries (per-minute avgs)
- Query DB for historical data when needed