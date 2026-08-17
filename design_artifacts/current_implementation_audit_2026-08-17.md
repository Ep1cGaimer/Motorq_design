# MotorQ Telemetry Rule Engine: Deep Implementation Audit

Audit date: 2026-08-17

Scope: all Python source under `app/`, `simulator/`, and `scripts/`; all
tests; configuration; database models/repositories; and the design artifacts
under the existing `design_artifacts/` directory.

This is an audit-only report. No product fixes were applied during this
scan.

## Verification performed

```powershell
.\.venv\Scripts\python -m pytest tests -q
.\.venv\Scripts\python -m compileall -q app simulator
.\.venv\Scripts\python -m pip check
mypy app simulator --ignore-missing-imports --show-error-codes
```

Results:

- `86 passed` in the current test suite.
- Python compilation passed.
- `pip check` reported no broken installed dependencies.
- Mypy found 8 errors in 5 files.
- Targeted runtime probes confirmed the database import failure, broken state
  snapshot path, expired-window averaging, packet loss after callback errors,
  unvalidated telemetry acceptance, and state rollback from late events.

Passing tests therefore show that the existing unit scenarios work; they do
not establish that the complete live application, persistence layer, or
production safeguards work.

## Priority summary

| Priority | Count | Meaning |
|---|---:|---|
| P0 | 6 | Must be addressed before treating the service as reliable or exposing it beyond a local demo |
| P1 | 11 | Significant correctness, operability, or integration gaps |
| P2 | 6 | Maintainability, test coverage, and documentation gaps |

## P0 findings

### AUD-001 — Database package cannot be imported

**Evidence:** `app/db/models.py:58` declares a mapped attribute named
`metadata`. `metadata` is reserved by SQLAlchemy's declarative base.

**Reproduction:**

```powershell
.\.venv\Scripts\python -c "import app.db"
```

Observed result:

```text
sqlalchemy.exc.InvalidRequestError:
Attribute name 'metadata' is reserved when using the Declarative API.
```

**Impact:** `app.db`, all repositories, and database initialization fail at
import time. The documented SQLite/PostgreSQL database layer is not usable.

**Fix direction:** Rename the Python attribute, for example `vehicle_metadata`,
while preserving the SQL column name with an explicit column name if needed.
Add a database import and `init_db()` test before claiming persistence works.

### AUD-002 — Persistence is neither configured nor connected to the app

**Evidence:** `app/config.py:9-30` has no `database_url` setting even though
`app/db/database.py:23-32` says it reads `MOTORQ_DATABASE_URL`. Because
`extra="ignore"` is configured, that environment variable is discarded and
`get_database_url()` falls back to SQLite.

`app/main.py` never calls `init_db()` or `close_db()`, and the live pipeline
uses `_demo_rules` at `app/main.py:57-68` rather than repositories.

**Impact:** Rules, alerts, raw telemetry, and snapshots disappear on restart;
the database code cannot currently provide recovery or audit history even if
the import error is repaired.

**Fix direction:** Add `database_url` to settings, initialize/close the engine
in lifespan, persist vehicles/rules/telemetry/alerts, and make one source of
truth for rules instead of `_demo_rules`.

### AUD-003 — Processor failures acknowledge and lose packets

**Evidence:** `app/core/processor.py:58-68` calls `queue.get_ready()` before
executing the callback. The callback exception is logged and swallowed, but
the packet has already been removed from the queue.

**Reproduction:** A callback that raises produced:

```text
processed_count: 0 queue_size_after_failure: 0
```

**Impact:** A transient rule, state, alert, or notification failure causes
irreversible telemetry loss with no retry, dead-letter queue, or failure
counter exposed through the API.

**Fix direction:** Use an explicit processing state/acknowledgement path,
retry bounded failures, preserve failed packets in a dead-letter store, and
expose failure metrics.

### AUD-004 — Late events can roll the current state backward

**Evidence:** `app/core/ring_buffer.py:163-165` always assigns incoming values
and timestamps. It does not compare an event timestamp with the field's
existing timestamp.

**Reproduction:** Updating `speed=100` at the current time, then `speed=20`
with a timestamp 30 seconds older, leaves the state at `speed=20`.

**Impact:** A packet arriving after its queue window can overwrite a newer
value, causing incorrect point rules, stale timestamps, and incorrect API
state.

**Related issue:** `MergedPacket` has one timestamp at
`app/telemetry/models.py:48-53`, even when its payload merges fields recorded
at different times. `app/main.py:50-55` applies that first timestamp to every
field. The `odo` field in a merged speed/odometer packet can therefore appear
older than it really is.

**Fix direction:** Carry per-field event timestamps through `MergedPacket`,
reject or quarantine older updates per field, and separately track ingestion
time for freshness decisions.

### AUD-005 — Window rules do not enforce their configured time window

**Evidence:** `app/core/ring_buffer.py:90-92` converts a window size to a
capacity using a hard-coded assumption of five samples per second.
`app/core/ring_buffer.py:100-108` returns all retained values, and
`app/rules/engine.py:138-141` calculates `avg` from those values without
calling `get_recent()` or using the configured window duration.

**Reproduction:** A `10s` window containing `100` from 100 seconds ago and
`0` now produced:

```text
buffer_values: [100.0, 0.0]
evaluation: True True None
```

The correct recent average should only include the current `0` and should not
meet a threshold of `50`.

**Impact:** Window rules can fire based on expired telemetry. Results also
depend on sample rate: high-frequency streams evict recent data too early and
low-frequency streams retain too little history.

**Fix direction:** Store timestamps with a time-aware deque, prune by the
actual configured duration, and evaluate a named window with
`avg_recent(window_seconds)`. Do not derive time-window capacity from a fixed
sample-rate assumption.

### AUD-006 — The live API has no authentication or authorization boundary

**Evidence:** All routes in `app/main.py` and `app/telemetry/router.py` are
public. `app/main.py:141-148` enables every origin, method, and header with
credentials allowed.

**Impact:** Any network client that can reach the service can inject telemetry,
create arbitrary rules, enumerate state, and read all alerts. A browser-based
deployment also has an overly permissive CORS policy.

**Fix direction:** Add authentication, vehicle/rule ownership checks, request
authorization, rate limits, payload limits, and an explicit production CORS
allowlist. Keep the current policy limited to local development.

## P1 findings

### AUD-007 — Telemetry validation code is dead and invalid values are accepted

`app/telemetry/validation.py:57-85` rejects empty payloads and non-finite
numbers, but `app/telemetry/router.py:18-59` never calls it. The Pydantic
model accepts `dict[str, Any]` at `app/telemetry/models.py:20`.

A direct ingestion probe accepted all of the following:

```text
{}
{'speed': nan}
{'speed': inf}
{'speed': 'fast'}
```

The checksum helpers are also not part of the request model or route. This
means neither integrity checking nor payload shape/value validation is active.

### AUD-008 — `snapshot_all()` is broken in two independent ways

`app/core/state.py:184` uses `async with self._global_lock`, but the lock is a
threading `RLock` created at line 31. This raises:

```text
TypeError: '_thread.RLock' object does not support the asynchronous context manager protocol
```

After replacing that context manager, `app/core/state.py:189` still calls
`isoformat()` on `k`, which is the field-name string; the timestamp is `v`.

The endpoint currently builds snapshots separately and does not exercise this
method, so the defect is invisible to the test suite.

### AUD-009 — Alert policy settings are incomplete

`AlertConfig.max_per_hour` exists at `app/alerts/models.py:54`, but
`AlertService` never enforces it. With `max_per_hour=1` and zero cooldown, a
probe generated two alerts.

Cooldown suppression returns `None` at `app/alerts/service.py:125-127` and is
not stored as a `SUPPRESSED` alert, so operators cannot distinguish “no rule
match” from “rule matched but was deduplicated”.

`get_recent_alerts()` returns `alerts[-limit:]` at line 177. A request with
`limit=0` returns all alerts because Python treats `-0` as `0`. Query limits
also have no positive upper bound.

### AUD-010 — Health and readiness can report a false healthy service

`/health` only reports the queue size and uptime at `app/main.py:158-167`.
`/ready` always returns `{"status": "ready"}` at lines 170-173. Neither
endpoint checks whether the queue processor is running, whether the database
is initialized, or whether the rule/alert pipeline is accepting work.

**Impact:** Orchestrators and the simulator can treat an uninitialized or
partially failed process as ready.

### AUD-011 — Rule storage and lifecycle are not safe for a live service

`POST /rules` appends to `_demo_rules` at `app/main.py:294-298`. There is no
unique-ID check, update, delete, deactivation endpoint, user ownership, or
database persistence. Reposting the same rule creates duplicate evaluation
entries; the alert service's dictionary and the evaluation list can then
disagree about how many rules exist.

The API does not expose `is_active`, description, or rule versioning even
though the domain model contains some of those concepts.

### AUD-012 — Telemetry has no idempotency key or duplicate-event handling

`TelemetryPacket` has only `vehicle_id`, `timestamp`, and `payload`; there is
no event ID or source sequence number. Retries from a vehicle or gateway are
therefore treated as new packets, which can duplicate ring-buffer samples and
trigger repeated rule evaluations.

### AUD-013 — Timestamp trust and clock skew are unbounded

Queue readiness compares the vehicle timestamp directly with server wall time
(`app/telemetry/ordering.py:142-143`). There is no maximum past/future skew,
clock correction, or quarantine path. A far-future packet can remain queued
indefinitely; a far-past packet can be processed immediately and become stale.
Naive timestamps are also accepted by Pydantic, and `.timestamp()` then
depends on local timezone interpretation.

### AUD-014 — Database schema and API identifiers do not agree

The SQLAlchemy models use PostgreSQL UUID columns (`app/db/models.py`), while
the live API accepts arbitrary strings and the simulator generates IDs such as
`sim-xxxx-test-vehicle-001`. Even after the import blocker is fixed, these IDs
cannot be inserted into UUID columns without a mapping or schema change.

`app/db/database.py:80` documents `async with get_session()`, but `get_session`
is an async generator, not an async context manager. The separate
`get_session_context()` helper is the usable context-manager path.

### AUD-015 — The simulator's speed multiplier changes rule semantics

`simulator/runner.py:233-255` changes wall-clock dispatch timing with
`--speed`, but rule cooldowns and window sizes are sent unchanged. At a high
speed, a scenario's simulated 12 seconds may be less than one real second,
while a backend cooldown remains 10 real seconds. The same mismatch applies
to window durations and TTL behavior.

**Impact:** A run with `--speed 4` or higher is useful for load generation but
cannot be interpreted as an accelerated version of the scenario's real-time
semantics.

**Fix direction:** Either document speed as transport-only, or scale the
scenario's timestamps/configured cooldown/window/TTL consistently and label
the run as virtual-time simulation.

### AUD-016 — Notification delivery is not implemented

New alerts remain `NotificationStatus.PENDING` in
`app/alerts/service.py:134-142`. No notification adapter is configured, the
callback is unset in lifespan, and no route transitions alerts to SENT or
FAILED. The current `/alerts` endpoint is an alert ledger, not an alert
delivery system.

### AUD-017 — Runtime state is not safe for multi-worker deployment

Queues, vehicles, rules, cooldowns, and alerts are module-level process-local
objects. `run.py` also starts Uvicorn with `reload=True`. A second worker or a
reload process would have a different state view and could evaluate the same
telemetry inconsistently. The design artifacts mention Redis/PostgreSQL as a
future path, but the current service must be treated as single-process only.

## P2 findings

### AUD-018 — The integration tests do not exercise application lifespan

`tests/test_integration.py:52` and other tests use `ASGITransport(app=app)`;
the tests reset private globals but do not start the FastAPI lifespan. The
router tests use a `TestClient` fixture without entering it as a context
manager. Consequently, the background `QueueProcessor` created at
`app/main.py:115-117` is not covered by the HTTP integration tests.

The tests assert that telemetry is accepted and that endpoints exist, but do
not assert that a POST causes state mutation and alert creation through the
live app lifecycle.

### AUD-019 — Test isolation mutates production-like global state

`tests/test_integration.py:77-78` clears `_demo_rules` directly and does not
restore the built-in rules. Fixtures reset several private singleton fields,
but not `_demo_rules`, settings caches, or lifecycle tasks. Test order can
therefore influence later behavior.

### AUD-020 — Simulator and database layers have no automated coverage

There are no tests for `simulator/api_client.py`, `runner.py`, `printer.py`,
`app/db/*`, or the checksum/validation module. The 86 passing tests mostly
cover pure queue/state/rule/alert units and route shape, leaving the live
producer path and persistence path unprotected.

### AUD-021 — Static typing currently reports real and maintainability errors

The mypy scan reported:

- `app/telemetry/ordering.py:173`: `set[int]` conflicts with the declared
  float `enqueue_time` type.
- `app/core/state.py:189`: `str` has no `isoformat` method.
- `app/main.py:126`: optional processor assigned to a non-optional local.
- `app/main.py:280`: a string is passed where `EvaluationMode` is typed.
- `app/db/models.py:58`: `metadata` conflicts with SQLAlchemy's base metadata.
- `simulator/api_client.py:35`: optional URL narrowing is incomplete.
- `simulator/api_client.py:196`: an optional/Any alert ID is inserted into a
  string set.

Mypy is not listed in `requirements.txt`, so this check is not reproducible
from the project environment without an external installation.

### AUD-022 — Pydantic deprecation warnings are unresolved

The test run emits six warnings because the models use class-based `Config`.
The affected models include telemetry, rules, and alerts. These warnings do
not currently fail tests, but they indicate an upcoming Pydantic migration
break risk.

### AUD-023 — Documentation is already drifting from the implementation

- `implementation_v1.md` still reports 85 tests; the current suite has 86.
- `design_artifacts.md` describes a local mock simulator, while
  `implementation_v1_simulator.md` describes the newer HTTP simulator.
- The original implementation document says database, persistence, Redis,
  WebSocket, and database rule storage are future work; those boundaries are
  important but are not surfaced by the current health/readiness API.
- A legacy backup directory named `design_arifacts` (missing the second `t`)
  remains for preservation; the active artifact directory is `design_artifacts`.

## Recommended remediation order

1. Repair and test the database module; add the database URL setting and wire
   lifespan initialization, or explicitly remove the unused database claim.
2. Add authentication/authorization, request limits, active validation, event
   IDs, and timestamp skew handling before network exposure.
3. Make queue processing acknowledge only after successful state/rule/alert
   handling, with retry and dead-letter behavior.
4. Preserve per-field timestamps and reject stale overwrites in state; repair
   `snapshot_all()`.
5. Rebuild window evaluation around time-based pruning and named windows.
6. Make alert quotas/suppression observable and implement a notification
   delivery state machine.
7. Add a true lifespan-based end-to-end test that posts telemetry and waits
   for state plus alert results; add database, simulator, validation, and
   failure-path tests.
8. Resolve the static typing/deprecation findings and synchronize all design
   artifact counts and implementation boundaries.

## Follow-up verification — 2026-08-17

The batching/queue stall identified after this audit was reproduced and fixed.
`VehicleQueues.get_ready()` now removes packets selected inside a merge window
from the heap as well as the pending merge state. A second restart issue found
during verification was also fixed by normalizing SQLite-restored alert
datetimes to UTC.

The current suite reports `93 passed, 2 warnings`; compilation and `pip check`
also pass. The HTTP load generator accepted 5,000 packets with zero failures,
and the queue subsequently reached `queued=0`, `in_flight=0`, and
`dead_letters=0` while the processor remained running. Full evidence is in
`telemetry_batching_fix_2026-08-17.md`.
