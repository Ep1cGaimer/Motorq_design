# MotorQ Telemetry Rule Engine

## Current implementation architecture and verification

Updated: 2026-08-17

This document describes the implementation after the findings in
`current_implementation_audit_2026-08-17.md` were addressed. The existing
queue ordering, per-vehicle merge map, packet offset, rule evaluation, alert
cooldown, and alert ledger remain the core design. The fixes add safety around
those paths rather than replacing them.

## 1. System purpose and operating boundary

The service accepts sparse telemetry from many vehicles, delays processing by
a configurable packet offset so late packets can arrive, merges packets for a
vehicle, updates the vehicle's current state and time windows, evaluates the
vehicle's rules, and records alerts.

The current runtime is a single FastAPI/Uvicorn process. Queue contents,
in-memory state, active rules, cooldowns, and the live alert ledger are
process-local. The application now persists configuration, every accepted raw
telemetry event, processed merged-batch snapshots, and fired alerts, but
Redis/PostgreSQL shared runtime state and multi-worker coordination are still
deployment work.
Run one worker for deterministic behavior.

## 2. Component map

```text
Vehicle / simulator
        |
        v
POST /telemetry
        |
        v
TelemetryPacket (Pydantic)
  - UTC-normalized timestamp
  - non-empty finite numeric payload
  - optional checksum verification
  - explicit or deterministic event ID
        |
        v
VehicleQueues
  +----------------------+       +---------------------------+
  | min-heap             |       | vehicle merge map         |
  | timestamp ordering   |       | latest value per field    |
  | + enqueue tiebreaker |       | field timestamp per value |
  +----------+-----------+       +-------------+-------------+
             | offset elapsed                  |
             +----------------+----------------+
                              v
                    QueueProcessor
              get_ready -> in-flight batch
                              |
                 +------------+-------------+
                 | callback succeeds        | callback fails
                 v                          v
        ack only after callback       bounded retry/requeue
                 |                          |
                 v                          v
          state + rules + alerts       dead-letter store
                 |
       +---------+----------+
       |                    |
       v                    v
  SQLite/PostgreSQL     API snapshots/alerts
```

### Module responsibilities

| Module | Responsibility |
|---|---|
| `app/telemetry/models.py` | Input, merged-batch, response, and health models. |
| `app/telemetry/validation.py` | Canonical checksum/event-ID and payload validation helpers. |
| `app/telemetry/router.py` | Timestamp skew, checksum, idempotency, backpressure, and queue admission. |
| `app/telemetry/ordering.py` | Heap ordering, per-vehicle merge windows, offset readiness, in-flight batches, retry restoration, and dead letters. |
| `app/core/processor.py` | Background polling and callback acknowledgement policy. |
| `app/core/ring_buffer.py` | Current state, per-field event timestamps, TTL freshness, and timestamp-filtered windows. |
| `app/core/state.py` | Per-vehicle locks, state registry, API snapshots, and all-vehicle snapshots. |
| `app/rules/engine.py` | Freshness eligibility, JSONLogic evaluation, and window average resolution. |
| `app/alerts/service.py` | Rule registration, cooldown deduplication, hourly quota, suppression ledger, and notification status transitions. |
| `app/db/*` | SQLAlchemy models, async engine/session lifecycle, repositories, and durable records. |
| `app/main.py` | FastAPI lifespan, component wiring, persistence boundary, configuration endpoints, and health/readiness. |
| `simulator/*` | HTTP producer and observer; it exercises the live API path rather than duplicating backend logic. |

## 3. End-to-end data flow

### 3.1 Ingestion and validation

1. A vehicle or `simulator/runner.py` sends `POST /telemetry`.
2. Pydantic parses the packet. Naive timestamps are treated as UTC; aware
   timestamps are converted to UTC.
3. The payload must be non-empty. Measurements must be finite numbers or
   `null`; booleans and strings such as `"fast"` are rejected.
4. The route rejects timestamps outside
   `MOTORQ_MAX_TIMESTAMP_SKEW_SECONDS` (default 86,400 seconds), oversized
   payloads, and an invalid optional SHA-256 checksum.
5. The packet gets an event key. A supplied `event_id` is preferred. For
   legacy callers without one, the canonical vehicle/timestamp/payload hash
   gives identical retries the same key during the process lifetime.
6. A duplicate event is reported with `status: duplicate` and is not inserted
   into the heap. A full heap returns HTTP 503 so the producer can retry.

The 202 response means “accepted into the queue,” not “state and alert work is
complete.” The response includes the event ID and current queued count.

### 3.2 Heap, merge map, and packet offset

`VehicleQueues` intentionally keeps both structures:

- The heap is ordered by vehicle event timestamp, then an enqueue counter.
- The map is keyed by vehicle and keeps the newest timestamped value for each
  field in the currently pending merge view.
- The per-vehicle packet list preserves membership so a ready older merge does
  not remove newer packets that belong to a later merge window.

For `packet_offset_seconds = O`, the processor reads the heap's oldest event
timestamp `T` and calculates:

```text
cutoff = server_wall_clock_now - O
```

An event is ready only when `T < cutoff`. When the oldest event for a vehicle
is selected, packets for that vehicle with timestamps through `T + O` are
merged in timestamp/enqueue order. A later packet remains in the heap and in
the vehicle packet list for a subsequent call to `get_ready()`.

This is a lateness buffer, not a fixed sample count and not a processing
interval. The offset is based on server wall-clock comparison with the
vehicle-provided event timestamp. The configured default is five seconds.

When a ready root selects packets through `root_timestamp + O`, the selected
packets are removed from both the per-vehicle pending list and the heap. This
also removes packets that were inside the merge window but had not individually
passed the readiness cutoff; leaving them in the heap would cause orphaned
entries to be re-polled forever.

### 3.3 Acknowledgement, retry, and dead-letter flow

The old loss mode was: `get_ready()` removed a batch before the callback ran.
The current flow is:

```text
get_ready()
   -> selected packets leave pending heap and enter in-flight map
   -> callback updates state, evaluates rules, and persists the batch
      -> success: queue.ack(batch)
      -> failure: queue.requeue(batch)
         -> retry up to MOTORQ_MAX_PROCESSOR_RETRIES (default 3)
         -> after the budget: queue.dead_letter(batch, error)
```

The retry key is the stable event-ID tuple, so a requeued batch cannot reset
its retry count merely because a new `MergedPacket` wrapper is created. A
dead-letter record retains the batch ID, vehicle ID, event IDs, error, and
failure time. Queue metrics expose queued, in-flight, and dead-letter counts.

The callback is acknowledged only after all state/rule/alert work and the
configured persistence step complete successfully. State updates are strict
by field timestamp, so a retry does not append the same event to a window or
roll a field backward.

### 3.4 State and freshness flow

Every merged batch carries:

- the batch's first event timestamp;
- the merged payload;
- the latest event timestamp for each field;
- the source event IDs; and
- the server ingestion time.

`VehicleState.update()` compares each incoming field timestamp with the
existing timestamp. An older or equal update is ignored. A newer update
changes the current value and its last-update timestamp. This is per field,
so an older `speed` does not block a newer `odometer` in the same payload.

Freshness is evaluated as:

```text
fresh(field) = field exists and now - last_field_event_time <= field TTL
```

Rules that require a missing or stale field return an ineligible evaluation;
they do not fire with incomplete state.

`snapshot_all()` now uses its synchronous thread lock correctly and serializes
`field -> timestamp` in the correct direction. `/state/{vehicle_id}` exposes
current values, last updates, freshness, and configured TTLs.

### 3.5 Time-window flow

Each configured field/window still uses a deque-backed ring-buffer abstraction,
but window membership is now time-based:

1. A numeric field update is appended with its field event timestamp.
2. The window returns only values whose timestamps are within its configured
   duration relative to current UTC time.
3. `avg_recent()` is used for the named window; retained samples are not
   treated as automatically current.

There is no five-samples-per-second capacity assumption. Therefore a 10-second
window containing `100` from 100 seconds ago and `0` now averages to `0`, not
`50`. The rule engine's `{"avg": [{"var": "speed"}]}` helper reads the first
configured window for that field.

### 3.6 Rule evaluation flow

For each active rule belonging to the processed vehicle:

1. The engine reads the current state.
2. It checks every `required_fields` entry for presence and TTL freshness.
3. For a point rule it evaluates JSONLogic against current fields.
4. For a window rule it adds named window values and resolves `avg` from the
   time-filtered deque before JSONLogic evaluation.
5. The result contains `evaluated`, `result`, `reason`, and a state snapshot.

Rules are kept in one active registry keyed by vehicle for the hot event path.
The registry is written through `POST /rules`, rejects the same ID across
vehicles, replaces an existing rule with the same ID for that vehicle, and
supports deactivation through `DELETE /rules/{rule_id}`. Active vehicles and
rules are loaded from the database during application startup.

### 3.7 Alert and notification flow

An alert is considered only when the rule result is both evaluated and true.
The core deduplication key remains:

```text
rule_id + ":" + vehicle_id
```

For that key, the service:

1. checks the rule-specific cooldown or the service default;
2. checks `max_per_hour` for emitted alerts on the vehicle;
3. creates a `pending` alert and sets `cooldown_until` when allowed;
4. appends it to the in-memory ledger and persists it after processing; and
5. invokes the configured notification callback.

Cooldown and quota decisions now append a `suppressed` ledger alert instead of
silently disappearing. Suppressed entries do not invoke the notification
callback and are counted separately in alert statistics. `GET /alerts` also
enforces a positive limit with an upper bound, so `limit=0` cannot accidentally
return the full ledger.

In the local application lifespan, the callback is a local logging sink. The
service marks an alert `sent` after that sink accepts it and marks it `failed`
if the callback raises. This is an implemented local delivery state machine,
not an external SMS/email/webhook integration; production delivery requires a
real adapter to be supplied through `AlertService.set_callback()`.

## 4. Persistence and lifecycle

Application startup performs the following in order:

1. `init_db()` creates an async SQLAlchemy engine and tables.
2. The generic SQL/JSON model types work with the default SQLite database and
   PostgreSQL-compatible URLs.
3. Vehicle and rule configuration is loaded into the active runtime registry.
4. Queue, state manager, rule engine, and alert service are initialized; the
   persisted alert ledger and active cooldown markers are restored.
5. The processor starts before readiness is reported.

Shutdown stops the processor and calls `close_db()`.

The Python database attribute for the vehicle metadata column is
`vehicle_metadata`; its SQL column remains `metadata`, avoiding SQLAlchemy's
reserved declarative `metadata` name. Identifiers are stored as strings so
simulator IDs such as `sim-...` and UUID-shaped IDs use the same API/schema
contract.

The current persistence boundary stores:

- vehicles and their TTL configuration;
- active/inactive rules and their JSONLogic/window configuration;
- every accepted raw telemetry event with server and event times, persisted in
  database batches;
- a processed merged telemetry batch used for state and rule evaluation;
- a state snapshot linked to that processed event; and
- fired alert records and notification status.

The live state and windows remain in memory for low-latency evaluation. A
future recovery worker can replay persisted events/snapshots into the runtime;
startup currently restores configuration and alert history/cooldowns, while
complete field-level hot-state replay remains a later recovery enhancement.

## 5. API and operational checks

| Endpoint | Purpose | Completion meaning |
|---|---|---|
| `POST /telemetry` | Validate and enqueue telemetry | 202 means queued; `duplicate` means already accepted; 503 means backpressure. |
| `GET /telemetry/queue/size` | Queued packet count | Does not include in-flight callbacks. |
| `GET /telemetry/queue/peek` | Oldest waiting vehicle and waiting IDs | Does not remove a packet. |
| `GET /telemetry/queue/metrics` | Queued, in-flight, and dead-letter counts | Failure visibility for operations. |
| `POST /vehicles` | Register/configure a vehicle | Updates runtime and persistence when DB is initialized. |
| `GET /vehicles` | List runtime vehicles | Current process view. |
| `POST /rules` | Add or replace an active rule | Persists rule and registers it for evaluation. |
| `GET /rules` | List rules | Active registry view, optionally filtered by vehicle. |
| `DELETE /rules/{rule_id}` | Deactivate a rule | Retains the database row for audit history. |
| `GET /state/{vehicle_id}` | Current state/freshness | State after the processor has handled a batch. |
| `GET /state` | All vehicle snapshots | Uses the repaired `snapshot_all` path conceptually; endpoint builds per-vehicle snapshots. |
| `GET /alerts` | Alert ledger and statistics | Includes fired and suppressed entries; positive limit 1-1000. |
| `GET /health` | Liveness plus component indicators | Includes processor, database, queue, and dead-letter information. |
| `GET /ready` | Readiness gate | Ready only after lifespan, DB initialization, and a running processor. |

When `MOTORQ_API_KEY` is set, every route requires the `X-MotorQ-API-Key`
header. Without it, the application is intentionally in local-development
mode. Configure a concrete CORS origin through `MOTORQ_CORS_ORIGINS` for a
browser deployment; the default is not an all-origins credentialed policy.

## 6. How to run

From `C:\Vivek_projects\motorq_design` in PowerShell:

### Start the backend

```powershell
.\.venv\Scripts\python run.py
```

The runner uses `reload=False` by default so a development reload process does
not create a second independent queue/state/alert runtime. The default URL is
`http://127.0.0.1:8000`.

Useful local configuration examples:

```powershell
$env:MOTORQ_PACKET_OFFSET_SECONDS = "5"
$env:MOTORQ_DATABASE_URL = "sqlite+aiosqlite:///./motorq.db"
$env:MOTORQ_MAX_PROCESSOR_RETRIES = "3"
$env:MOTORQ_MAX_TIMESTAMP_SKEW_SECONDS = "86400"
# Optional production boundary:
$env:MOTORQ_API_KEY = "replace-with-a-secret"
```

### Smoke-check the service

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/ready
```

With an API key, add:

```powershell
$headers = @{ "X-MotorQ-API-Key" = $env:MOTORQ_API_KEY }
Invoke-RestMethod http://127.0.0.1:8000/health -Headers $headers
```

### Send one packet and inspect the result

```powershell
$ts = (Get-Date).ToUniversalTime().ToString("o")
$body = @{
  vehicle_id = "vehicle-local-001"
  timestamp = $ts
  event_id = "vehicle-local-001-event-001"
  payload = @{ speed = 85; engine_temp = 92 }
} | ConvertTo-Json -Depth 5

Invoke-RestMethod http://127.0.0.1:8000/vehicles -Method Post `
  -ContentType "application/json" -Body (@{vehicle_id="vehicle-local-001"} | ConvertTo-Json)
Invoke-RestMethod http://127.0.0.1:8000/telemetry -Method Post `
  -ContentType "application/json" -Body $body
Invoke-RestMethod http://127.0.0.1:8000/state/vehicle-local-001
Invoke-RestMethod "http://127.0.0.1:8000/alerts?vehicle_id=vehicle-local-001"
```

Use an event timestamp older than the configured offset when a deterministic
immediate simulator check is needed. Otherwise wait for the offset to elapse.

### Run the HTTP simulator

Keep the backend running in one PowerShell window and run this in another:

```powershell
.\.venv\Scripts\python simulator\runner.py --scenario cooldown --speed 1
.\.venv\Scripts\python simulator\runner.py --scenario windowed_rule --speed 1
```

`--speed` changes producer arrival timing only. Backend cooldowns, TTLs, and
window durations remain real wall-clock seconds; a speed-4 run is therefore a
transport/load run, not a mathematically accelerated virtual-time run.

## 7. Verification evidence

The following checks were run against this implementation on 2026-08-17:

```powershell
.\.venv\Scripts\python -m pytest tests -q
.\.venv\Scripts\python -m compileall -q app simulator tests scripts
.\.venv\Scripts\python -m pip check
```

Observed verification results:

- `93 passed, 2 warnings` from the regression suite. The warnings are the
  existing Starlette/httpx deprecation and pytest cache-directory warnings;
  no test failed.
- Compilation completed without Python syntax errors.
- `pip check` reported `No broken requirements found.`
- Mypy was not run because it is not installed in the project virtual
  environment.

The regression suite covers validation, heap/offset merge behavior, retry and
dead-letter handling, stale-field protection, repaired snapshots, alert
quota/suppression, and a real entered FastAPI lifespan path.

The following direct runtime probes also passed during the fix:

| Probe | Observed confirmation |
|---|---|
| `import app.db` and `init_db()` | DB initialized; tables created: `alerts`, `rules`, `state_snapshots`, `telemetry_events`, `users`, `vehicles`. |
| Processor callback that always raises with `max_retries=2` | 3 callback attempts, queue size 0, one dead-letter batch. |
| New `speed=100`, then an event 30 seconds older with `speed=20` | Current state remains `speed=100`. |
| 10-second window with `100` at -100 seconds and `0` now | Recent values `[0]`; average `0.0`. |
| Entered `TestClient(app)` lifespan | `/health` showed `processor_running=true` and `database_initialized=true`; `/ready` returned `ready`; a queued speed event produced state `speed=85` and an alert with notification status `sent`. |
| Queue merge regression | A ready root plus a newer packet inside the five-second merge window produced one two-packet batch and left queue size `0`. |
| HTTP load generator | `scripts/generate_telemetry.py` accepted `5,000` packets with `0` failures at `743 packets/second` in `6.7s`; immediate health reported queue size `9`, then the next queue-metrics poll reported `queued=0`, `in_flight=0`, `dead_letters=0`, `processor_running=true`, and `processor_failed_count=0`. |

The successful HTTP smoke path takes at least the configured packet offset
before the alert is expected. A 202 response alone is not evidence that state
or alert handling has completed; poll `/state/{vehicle_id}`, `/alerts`, and
`/telemetry/queue/peek` as shown above.

The load result is recorded separately in
`design_artifacts/telemetry_batching_fix_2026-08-17.md`, including the failure
reproduction and the SQLite datetime restoration fix that was required for a
clean restart against the existing local database.

## 8. Intentional remaining boundaries

- The default no-key mode is for local development. Set `MOTORQ_API_KEY` and a
  deployment-specific CORS allowlist before network exposure.
- Rate limiting, per-user ownership authorization, and a multi-process shared
  queue/state backend are not silently claimed by this implementation.
- The local notification sink records a `sent` state but does not deliver
  email, SMS, or webhook messages.
- Database table creation is suitable for this local implementation; a
  production deployment still needs an explicit migration tool and migration
  history.
- The simulator does not alter backend time semantics. Use `--speed 1` when
  interpreting cooldown/window behavior as a real-time scenario.
