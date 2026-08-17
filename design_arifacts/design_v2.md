# Vehicle Telemetry Rule Engine - Design

## Architecture
1. Heap-based queue for packet ordering (server timestamp)
2. Event-driven evaluation, not periodic scan
3. In-memory state store (Redis for multi-worker, in-process for single-node)
4. PostgreSQL + TimescaleDB for persistence
5. JSONLogic for user-defined rule expressions

## Data Model
6. State lives in memory, not queried from DB at eval time
7. Per-field TTLs on vehicles (staleness config)
8. Ring buffers for window state per vehicle
9. State snapshots to DB periodically for crash recovery

## Rule Evaluation
10. Point-in-time: evaluate current state + check staleness
11. Window: evaluate against ring buffer data
12. Suppress alert if any required field is stale or unknown
13. Alert cooldown managed in DB (user-configurable frequency)

## Alerts
14. Deduplication via cooldown_until timestamp
15. Store evaluated_state snapshot in alert record

## Stack
16. Python + FastAPI (good for JSONLogic, async)
17. Redis (state) + PostgreSQL (persistence)
18. Single async worker handles multiple vehicles (not per-vehicle process)