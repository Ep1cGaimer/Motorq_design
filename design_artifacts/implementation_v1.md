# MotorQ Telemetry Rule Engine - Implementation Overview

## Goal

Build a real-time vehicle telemetry ingestion system that:
1. **Receives** telemetry packets from multiple vehicles
2. **Orders** packets correctly (handle out-of-order delivery)
3. **Merges** payloads within a time window (combine speed + odo from different packets)
4. **Evaluates** rules against vehicle state
5. **Fires** alerts when rules trigger

---

## The Problem We Solved

### Packet Ordering
Vehicles send telemetry with timestamps, but due to network delays, packets can arrive out of order. We needed to ensure packets are processed in the correct temporal sequence.

### Payload Merging
A vehicle might send speed at `t=10:30:00` and odometer at `t=10:30:02`. These should be merged into one payload before state update and rule evaluation.

### Staleness Detection
If a field hasn't been updated within its TTL (time-to-live), rules depending on it should not fire. We needed per-field staleness tracking.

### Alert Deduplication
When a rule fires, we shouldn't spam alerts. We implemented cooldown-based deduplication.

---

## Our Approach

### Architecture: Single Async Process

```
┌─────────────────────────────────────────────────────────────┐
│  FastAPI Application (Single Async Process)                 │
│                                                             │
│  ┌─────────────┐    ┌─────────────┐    ┌─────────────┐     │
│  │   Queue     │───▶│   State     │───▶│    Rule     │     │
│  │  Processor  │    │  Manager    │    │   Engine    │     │
│  └─────────────┘    └─────────────┘    └─────────────┘     │
│         │                                        │          │
│         ▼                                        ▼          │
│  ┌─────────────┐                        ┌─────────────┐    │
│  │   Alerts    │                        │   Rules     │    │
│  │   Service   │                        │   Storage   │    │
│  └─────────────┘                        └─────────────┘    │
└─────────────────────────────────────────────────────────────┘
```

**Why Single Process:**
- Simpler than multi-process (no IPC, no shared state management)
- Fast (no serialization overhead)
- Sufficient for initial scale (can scale to Redis + multiple workers later)

---

## Key Design Decisions

### 1. Heap + Map for Packet Ordering & Merging

```
┌────────────────────────────────────────────────────────────┐
│  VehicleQueues                                              │
│                                                             │
│  ┌──────────────┐         ┌──────────────┐                 │
│  │     HEAP     │         │     MAP      │                 │
│  │  (ordering)  │         │  (merging)   │                 │
│  │              │         │              │                 │
│  │ [A@10:30:00] │         │ v-001 ──┬──▶{speed:85,         │
│  │ [B@10:30:03] │         │ v-002 ──┼──▶{temp:92}          │
│  │ [C@10:30:08] │         │              }                  │
│  └──────────────┘         └──────────────┘                 │
└────────────────────────────────────────────────────────────┘
```

**How it works:**
- **Heap**: Orders packets by `original_timestamp` (vehicle's clock, not server arrival time). The oldest packet sits at the top.
- **Map**: Per-vehicle merged state. When a new packet arrives, its payload is merged directly into the vehicle's state (no pop needed).
- **Offset**: A packet only becomes "ready" when `heap[0].timestamp < (now - offset_seconds)`. This gives late-arriving packets time to merge before processing.

**Why this design:**
- Heap gives us O(log n) insertion and O(1) front access
- Map allows in-place updates without removing from heap
- Offset prevents processing packets that might still have late arrivals

### 2. Per-Vehicle State with Ring Buffers

Each vehicle maintains:
- **Current values**: Latest reading for each field
- **Last update timestamps**: For staleness detection
- **Window buffers**: Ring buffers for time-windowed rules (e.g., avg speed over last 5 minutes)

**Why per-vehicle:**
- Vehicles are independent
- Allows concurrent updates across vehicles
- Natural isolation for scaling later

### 3. JSONLogic for Rules

Rules are stored as JSONLogic expressions:

```json
{
  "and": [
    {">=": [{"var": "speed"}, 80]},
    {"<": [{"var": "speed"}, 120]}
  ]
}
```

**Why JSONLogic:**
- Human-readable and writable
- Standard format with many language implementations
- Allows complex conditions without custom DSL
- Supports variables (`{"var": "speed"}`), comparisons, logical operators, and aggregations

### 4. Offset-Based Processing

```python
offset_seconds = 5  # Configurable via MOTORQ_PACKET_OFFSET_SECONDS
```

- Packet at `t=10:30:00` arrives
- System waits until `t=10:30:05`
- Any packets for the same vehicle within this window get merged
- At `t=10:30:05`, the merged packet is processed

**Why offset:**
- Accounts for network jitter
- Allows out-of-order packets to arrive and merge
- Prevents premature processing of data that might have late arrivals

### 5. Alert Cooldown

```python
cooldown_seconds = 60  # Don't fire same alert within 60 seconds
```

- When a rule fires, record the `cooldown_until` timestamp
- Before firing again, check if `now < cooldown_until`
- If in cooldown, suppress the alert

**Why cooldown:**
- Prevents alert spam
- Reduces noise for operators
- Gives the underlying condition time to change

---

## Components

### 1. Telemetry Ingestion (`app/telemetry/`)

| File | Purpose |
|------|---------|
| `models.py` | `TelemetryPacket`, `MergedPacket`, `VehicleMergedState` |
| `ordering.py` | `VehicleQueues` - Heap + Map for packet ordering and merging |
| `router.py` | FastAPI endpoints (`POST /telemetry`) |

### 2. State Management (`app/core/`)

| File | Purpose |
|------|---------|
| `ring_buffer.py` | `RingBuffer`, `WindowState`, `VehicleState` - Ring buffers and per-vehicle state |
| `state.py` | `VehicleStateManager` - Manages state for all vehicles |
| `processor.py` | `QueueProcessor` - Background task that drains queue and processes packets |

### 3. Rule Engine (`app/rules/`)

| File | Purpose |
|------|---------|
| `models.py` | `Rule`, `RuleEvaluationResult` - Rule definition and evaluation results |
| `engine.py` | `RuleEngine` - JSONLogic evaluation against vehicle state |

### 4. Alert System (`app/alerts/`)

| File | Purpose |
|------|---------|
| `models.py` | `Alert`, `AlertConfig`, `NotificationStatus` |
| `service.py` | `AlertService` - Alert firing, cooldown, deduplication |

### 5. Database Layer (`app/db/`)

| File | Purpose |
|------|---------|
| `models.py` | SQLAlchemy models matching design schema |
| `database.py` | Async SQLAlchemy setup (SQLite for dev, PostgreSQL for prod) |
| `repositories.py` | Data access layer for CRUD operations |

---

## Data Flow

```
Vehicle sends telemetry
        │
        ▼
┌───────────────────┐
│ POST /telemetry   │ ← FastAPI endpoint
└─────────┬─────────┘
          │
          ▼
┌───────────────────┐
│ VehicleQueues.add │ ← Add to heap + merge into map
└─────────┬─────────┘
          │
          ▼ (async, every 100ms)
┌───────────────────┐
│ QueueProcessor    │ ← Checks if packets are ready
└─────────┬─────────┘
          │
          ▼ (when ready)
┌───────────────────┐
│ get_ready()       │ ← Returns MergedPacket
└─────────┬─────────┘
          │
    ┌─────┴─────┐
    │           │
    ▼           ▼
┌───────┐   ┌────────┐
│State  │   │ Rules  │
│Update │   │Evaluate│
└───┬───┘   └────┬───┘
    │            │
    └─────┬──────┘
          │
          ▼
┌───────────────────┐
│ AlertService      │ ← Fire if rule matches, check cooldown
└───────────────────┘
```

---

## Configuration

| Environment Variable | Default | Description |
|---------------------|---------|-------------|
| `MOTORQ_HOST` | `0.0.0.0` | Server host |
| `MOTORQ_PORT` | `8000` | Server port |
| `MOTORQ_LOG_LEVEL` | `INFO` | Logging level |
| `MOTORQ_MAX_QUEUE_SIZE` | `100000` | Max packets in queue (backpressure) |
| `MOTORQ_PACKET_OFFSET_SECONDS` | `5.0` | Time to wait before processing |

---

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/telemetry` | POST | Ingest telemetry packet |
| `/telemetry/queue/size` | GET | Queue size |
| `/telemetry/queue/peek` | GET | Next vehicle to process |
| `/health` | GET | Health check |
| `/ready` | GET | Readiness check |
| `/state` | GET | All vehicle states |
| `/state/{vehicle_id}` | GET | Specific vehicle state |
| `/alerts` | GET | Recent alerts |
| `/alerts/stats` | GET | Alert statistics |
| `/rules` | GET/POST | List/add rules |

---

## Testing

```bash
pytest tests/ -v
```

**85 tests** covering:
- Queue ordering and merging
- Offset-based processing
- State management
- Rule evaluation
- Alert cooldown
- Integration tests

---

## What's Implemented

✅ Packet receiving endpoint  
✅ Heap-based packet ordering (by vehicle timestamp)  
✅ Per-vehicle payload merging  
✅ Offset-based processing (configurable wait time)  
✅ In-memory vehicle state management  
✅ Ring buffers for window-based rules  
✅ JSONLogic rule evaluation  
✅ Alert cooldown/deduplication  
✅ FastAPI application with health endpoints  
✅ SQLite database layer (ready for PostgreSQL)  
✅ 85 passing tests  

---

## What's Next (Not Implemented Yet)

❌ State snapshots to database (for crash recovery)  
❌ TimescaleDB conversion for time-series optimization  
❌ Redis for multi-worker scaling  
❌ WebSocket for real-time dashboard  
❌ Telemetry persistence (storing raw events)  
❌ Rule storage in database (currently in-memory)  
❌ Multi-worker deployment with load balancing  
(NOTE: DONT DO THIS YET, IGNORE)

---

## Files Created

```
motorq_design/
├── app/
│   ├── __init__.py
│   ├── config.py                 # Settings from env vars
│   ├── main.py                   # FastAPI entry point
│   ├── telemetry/
│   │   ├── __init__.py
│   │   ├── models.py             # TelemetryPacket, MergedPacket
│   │   ├── ordering.py           # VehicleQueues (heap + map)
│   │   ├── router.py             # POST /telemetry endpoint
│   │   └── validation.py         # Checksum utilities
│   ├── core/
│   │   ├── __init__.py
│   │   ├── ring_buffer.py        # Ring buffers for windows
│   │   ├── state.py              # VehicleStateManager
│   │   └── processor.py          # QueueProcessor
│   ├── rules/
│   │   ├── __init__.py
│   │   ├── models.py             # Rule, RuleEvaluationResult
│   │   └── engine.py             # JSONLogic evaluator
│   ├── alerts/
│   │   ├── __init__.py
│   │   ├── models.py             # Alert, AlertConfig
│   │   └── service.py            # AlertService
│   └── db/
│       ├── __init__.py
│       ├── models.py             # SQLAlchemy models
│       ├── database.py           # Async DB setup
│       └── repositories.py       # Data access
├── tests/                        # 85 tests
├── scripts/                      # Test clients
├── design_artifacts/             # This document
├── requirements.txt
└── run.py
```

---

## Running

```bash
cd C:\Vivek_projects\motorq_design

# Start server
python run.py

# In another terminal, send telemetry
curl -X POST http://localhost:8000/telemetry \
  -H "Content-Type: application/json" \
  -d '{"vehicle_id":"v1","timestamp":"2026-08-17T10:30:00Z","payload":{"speed":85}}'

# Check health
curl http://localhost:8000/health

# Run tests
pytest tests/ -v
```
YOUR GOAL: go through this entire project in a detialed manner, your goal is to modify the simualtor to make it run and simulate the working of the actaul rule engine, ideally i want it to run and then in real time we can query the backend and check statuses and also get the alerts based on all the alterts, implement them in the same way everything else is being done after your done add a file in design artifacts telling what you have done and why and how to run the final product.
Simulator run complete. Run ID: sim-3b896062

