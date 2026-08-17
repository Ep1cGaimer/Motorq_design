# Vehicle Telemetry Rule Engine - Database Schema Design

## Design Rationale

### SQL vs NoSQL Decision: **PostgreSQL with TimescaleDB**

| Consideration | SQL (TimescaleDB) | NoSQL (MongoDB/DynamoDB) |
|---------------|-------------------|--------------------------|
| **Structured rules/conditions** | ✅ Strong typing, JSON support | ✅ Flexible |
| **Historical queries** | ✅ Window functions, time-series optimization | ✅ Good for append-only |
| **Alert correlation queries** | ✅ JOINs across vehicles, rules, alerts | ⚠️ Requires denormalization |
| **ACID guarantees** | ✅ Critical for alert deduplication and rule state | ⚠️ Eventual consistency issues |
| **Operational complexity** | Single engine | Multiple systems |
| **Rule evaluation** | ✅ Can store compiled rules, use JSONPath | Requires custom parser |
| **Cost at scale** | ✅ Vertical scaling + partitioning | Higher at scale |

**Why not NoSQL:**
- Rules and alerts are highly relational (user → vehicle → rule → alert)
- You need **correlated queries** (e.g., "which alerts fired in the last hour for vehicles where speed > 100")
- JSONB in PostgreSQL gives you flexibility where you need it
- TimescaleDB provides the time-series optimization NoSQL systems have, WITH relational power

---

## Entity Relationship Diagram

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                                    USERS                                         │
├─────────────────────────────────────────────────────────────────────────────────┤
│ id              UUID PRIMARY KEY                                                 │
│ email           VARCHAR(255) UNIQUE NOT NULL                                     │
│ name            VARCHAR(255) NOT NULL                                            │
│ notification_config JSONB NOT NULL DEFAULT '{}'                                  │
│ created_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
│ updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
└─────────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      │ 1:N
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────────┐
│                                  VEHICLES                                        │
├─────────────────────────────────────────────────────────────────────────────────┤
│ id              UUID PRIMARY KEY                                                 │
│ user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE             │
│ external_id     VARCHAR(100) NOT NULL  -- vehicle's hardware ID                  │
│ name            VARCHAR(255) NOT NULL                                            │
│ vehicle_type    VARCHAR(50) NOT NULL  -- 'car', 'truck', 'bus'                   │
│ metadata        JSONB NOT NULL DEFAULT '{}'  -- manufacturer, year, etc          │
│ field_ttls      JSONB NOT NULL DEFAULT '{}'  -- staleness config per field       │
│ is_active       BOOLEAN NOT NULL DEFAULT true                                    │
│ created_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
│ updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
│                                                                                 │
│ UNIQUE(user_id, external_id)                                                    │
│ INDEX (user_id, is_active)                                                      │
└─────────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      │ 1:N
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────────┐
│                                  RULES                                           │
├─────────────────────────────────────────────────────────────────────────────────┤
│ id              UUID PRIMARY KEY                                                 │
│ vehicle_id      UUID NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE          │
│ name            VARCHAR(255) NOT NULL                                            │
│ description     TEXT                                                             │
│ expression      JSONB NOT NULL  -- the rule condition (JSONLogic format)         │
│ window_config   JSONB  -- { type: 'time'|'count', size: N, unit: 'seconds' }     │
│ required_fields TEXT[] NOT NULL  -- fields this rule needs for evaluation        │
│ evaluation_mode VARCHAR(20) NOT NULL DEFAULT 'point'  -- 'point'|'window'        │
│ is_active       BOOLEAN NOT NULL DEFAULT true                                    │
│ priority        INTEGER NOT NULL DEFAULT 0  -- higher = evaluated first          │
│ created_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
│ updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
│                                                                                 │
│ INDEX (vehicle_id, is_active, priority)                                          │
└─────────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      │ 1:N
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────────┐
│                                  ALERTS                                          │
├─────────────────────────────────────────────────────────────────────────────────┤
│ id              UUID PRIMARY KEY                                                 │
│ rule_id         UUID NOT NULL REFERENCES rules(id) ON DELETE CASCADE             │
│ vehicle_id      UUID NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE          │
│ triggered_at    TIMESTAMPTZ NOT NULL  -- when rule evaluated TRUE                │
│ evaluated_state JSONB NOT NULL  -- snapshot of state that triggered alert        │
│ resolved_at     TIMESTAMPTZ  -- NULL if still active                             │
│ cooldown_until  TIMESTAMPTZ  -- next allowed alert time (for dedup)              │
│ notification_status VARCHAR(20) DEFAULT 'pending'  -- pending|sent|failed        │
│ created_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
│                                                                                 │
│ INDEX (rule_id, vehicle_id, triggered_at DESC)                                   │
│ INDEX (cooldown_until) WHERE cooldown_until IS NOT NULL                          │
└─────────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      │ N:1
                                      ▼ (for audit/history)
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              TELEMETRY_EVENTS                                    │
│                        (TimescaleDB hypertable)                                  │
├─────────────────────────────────────────────────────────────────────────────────┤
│ id              BIGSERIAL PRIMARY KEY                                            │
│ vehicle_id      UUID NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE          │
│ event_time      TIMESTAMPTZ NOT NULL  -- vehicle's timestamp (source of truth)   │
│ server_time     TIMESTAMPTZ NOT NULL DEFAULT now()  -- ingestion timestamp       │
│ data            JSONB NOT NULL  -- the telemetry payload                         │
│ fields_present  TEXT[] NOT NULL  -- indexed list of fields in payload             │
│ checksum        VARCHAR(64)  -- SHA256 hash for integrity                        │
│ is_valid        BOOLEAN NOT NULL DEFAULT true                                    │
│                                                                                 │
│ SELECTOR INDEX (vehicle_id, event_time DESC)                                     │
│ TIME INDEX on event_time                                                         │
└─────────────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────────────────┐
│                             STATE_SNAPSHOTS                                      │
│                        (TimescaleDB hypertable)                                  │
├─────────────────────────────────────────────────────────────────────────────────┤
│ id              BIGSERIAL PRIMARY KEY                                            │
│ vehicle_id      UUID NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE          │
│ snapshot_time   TIMESTAMPTZ NOT NULL                                             │
│ current_state   JSONB NOT NULL  -- latest value of each field                    │
│ window_states   JSONB NOT NULL  -- ring buffers for windowed rules               │
│ last_event_id   BIGINT NOT NULL REFERENCES telemetry_events(id)                  │
│                                                                                 │
│ INDEX (vehicle_id, snapshot_time DESC)                                           │
│ TIME INDEX on snapshot_time                                                      │
└─────────────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────────────────┐
│                            VEHICLE_CURRENT_STATE                                 │
│                        (PostgreSQL table - not hypertable)                       │
├─────────────────────────────────────────────────────────────────────────────────┤
│ vehicle_id      UUID PRIMARY KEY REFERENCES vehicles(id) ON DELETE CASCADE       │
│ current_state   JSONB NOT NULL  -- latest value per field                        │
│ window_states   JSONB NOT NULL  -- ring buffers for each field's window          │
│ last_field_updates JSONB NOT NULL  -- timestamp of last update per field         │
│ last_event_id   BIGINT NOT NULL  -- latest ingested event ID                     │
│ updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()                               │
│ version         BIGINT NOT NULL DEFAULT 1  -- optimistic locking                 │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

## Field TTL Configuration (Per Vehicle)

```json
-- stored in vehicles.field_ttls
{
  "speed": 30,        // seconds - speed is stale after 30s without update
  "engine_temp": 60,  // seconds - less time-sensitive
  "odometer": 3600,   // seconds - rarely changes, long TTL
  "fuel_level": 120,  // seconds
  "latitude": 30,     // seconds - location needs freshness
  "default": 60       // fallback for unspecified fields
}
```

**Why per-field TTLs:**
- Location changes frequently → short TTL
- Odometer changes rarely → long TTL  
- Rules can check staleness: `WHERE last_field_updates.speed > NOW() - INTERVAL '30 seconds'`

---

## Rule Expression Format (JSONLogic)

```json
{
  "and": [
    { "var": "speed" },
    { ">=": [{ "var": "speed" }, 80] },
    { "<": [{ "var": "speed" }, 120] }
  ]
}
```

### Windowed Rule Example
```json
{
  "rule_id": "uuid",
  "type": "window",
  "window": {
    "type": "time",
    "size": 300,
    "unit": "seconds"
  },
  "condition": {
    "avg_speed": {
      "operator": ">=",
      "value": 80
    }
  }
}
```

**Compiled to JSONLogic at evaluation time:**
```json
{
  ">=": [
    { "avg": [{ "var": "window.speed" }] },
    80
  ]
}
```

---

## State Management Strategy

### Current State (VEHICLE_CURRENT_STATE)

```
vehicle_id: "uuid-123"
current_state: {
  "speed": 85,
  "engine_temp": 92,
  "odometer": 15420,
  "fuel_level": 0.65,
  "latitude": 37.7749,
  "longitude": -122.4194,
  "brake_pressure": null  -- never received this field
}
last_field_updates: {
  "speed": "2026-08-17T10:30:45Z",
  "engine_temp": "2026-08-17T10:30:45Z",
  "odometer": "2026-08-17T10:28:00Z",
  "fuel_level": "2026-08-17T10:30:40Z",
  "latitude": "2026-08-17T10:30:45Z",
  "longitude": "2026-08-17T10:30:45Z"
}
window_states: {
  "speed": [85, 82, 78, 75, 80, 83, 84, 86, 85, 87],  -- ring buffer
  "engine_temp": [91, 92, 92, 93, 92, 92, 92, 91, 92, 92]
}
```

### Window Buffer Ring Structure

```sql
-- Each field's window is a separate ring buffer
-- Size determined by rule requirements (stored in window_config)
-- O(1) insert, fixed memory footprint

CREATE TYPE window_buffer AS (
  values   BIGINT[],      -- circular buffer of raw values
  times    TIMESTAMPTZ[], -- corresponding timestamps
  head     INTEGER,       -- current write position
  count    INTEGER        -- number of valid entries
);
```

---

## Staleness Handling Logic

### Evaluation Pseudocode

```
function evaluate_rule(rule, vehicle_state):
  required_fields = rule.required_fields
  window_config = rule.window_config
  
  # 1. Check staleness for all required fields
  for field in required_fields:
    ttl = vehicle.field_ttls.get(field, vehicle.field_ttls.default)
    last_update = vehicle_state.last_field_updates[field]
    
    if last_update is NULL:
      return { eligible: false, reason: "field never received" }
    
    if (now - last_update) > ttl:
      return { eligible: false, reason: "field stale" }
  
  # 2. For point-in-time rules, check current state
  if rule.evaluation_mode == 'point':
    result = evaluate_jsonlogic(rule.expression, vehicle_state.current_state)
    return { eligible: true, result: result }
  
  # 3. For window rules, check window buffer
  if rule.evaluation_mode == 'window':
    window_data = vehicle_state.window_states
    result = evaluate_jsonlogic(rule.expression, window_data)
    return { eligible: true, result: result }
  
  return { eligible: false, reason: "incomplete state" }
```

---

## Why Not Store Windows in DB?

| Aspect | In-Memory (Redis/Current_State table) | Time-Series DB |
|--------|---------------------------------------|----------------|
| **Read latency** | <1ms | 10-50ms |
| **Update complexity** | O(1) ring buffer insert | Requires read-modify-write |
| **Memory at scale** | ~1KB per vehicle per window field | N/A |
| **Rule evaluation speed** | Can evaluate 10k rules/second | Too slow for real-time |
| **Persistence** | Snapshot to DB periodically | Native |

**Conclusion:** Real-time state lives in memory (or Redis). DB stores snapshots for crash recovery and audit.

---

## Alert Cooldown Implementation

```sql
-- When rule evaluates TRUE:
INSERT INTO alerts (rule_id, vehicle_id, triggered_at, evaluated_state, cooldown_until)
VALUES (
  rule_id,
  vehicle_id,
  now(),
  evaluated_state,
  now() + (user.notification_config ->> 'cooldown_seconds')::interval
);

-- Before firing alert, check:
SELECT 1 FROM alerts 
WHERE rule_id = rule_id 
  AND vehicle_id = vehicle_id 
  AND cooldown_until > now()
LIMIT 1;
-- If rows returned: suppress alert
```

---

## Migration Strategy

### Phase 1: Core tables (no TimescaleDB)
```sql
-- Deploy basic PostgreSQL schema first
-- telemetry_events as regular table with indexes
-- Works for <1M events/day
```

### Phase 2: Convert to TimescaleDB (when needed)
```sql
SELECT create_hypertable('telemetry_events', 'event_time');
SELECT create_hypertable('state_snapshots', 'snapshot_time');

-- Retains all data, adds time-series optimization
-- No schema migration needed
```

### Phase 3: Scale to multi-node (TimescaleDB Cloud)
```sql
-- Add chunk interval and retention policies
-- Set compression policies for old data
-- Sub-second queries across billions of events
```

---

## Estimated Storage

| Entity | Per Record | At Scale (10k vehicles, 5s interval) |
|--------|------------|--------------------------------------|
| telemetry_events | ~500 bytes (JSONB) | **~86 GB/day**, compress to ~20 GB/day |
| state_snapshots | ~2 KB | **~1.7 GB/day** (snapshot every 30s) |
| alerts | ~1 KB | **~100 MB/day** (at 1% alert rate) |
| rules | ~1 KB | **~10 MB** (static) |

**Retention recommendation:**
- Raw telemetry: 7 days (hot storage)
- Compressed telemetry: 90 days
- Alerts: 1 year
- Snapshots: 30 days

---

## Next: Stack Discussion

Ready to discuss:
1. Python + FastAPI suitability?
2. Redis vs in-process state management?
3. Event-driven vs request-driven evaluation?
4. Deployment topology?