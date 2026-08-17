# Telemetry persistence fix — final verification

Date: 2026-08-17  
Workspace: `C:\Vivek_projects\motorq_design`

## Final verdict

**PASS for the local demo path.** The telemetry queue, processor, SQLite
persistence, simulator scenarios, smoke client, and restart health path all
worked after the fix. The original count mismatch is resolved for fresh
databases: accepted raw telemetry events now persist one row per unique event
ID, while rule evaluation and state updates still use merged processing
batches.

## Root causes confirmed

Two observations had been conflated:

1. `sqlite3 motorq.db` run from `scripts\` opened `scripts\motorq.db`, a
   separate empty relative SQLite file. The application database used by the
   server started from the repository root is `C:\Vivek_projects\motorq_design\motorq.db`.
2. The processing callback received merged packets and persisted only one
   `telemetry_events` row per merged batch. A 5,000-packet load therefore did
   not imply 5,000 database rows.

## Implemented fix

- `MergedPacket` now carries the raw accepted events that formed the merge.
- The persistence batcher inserts each raw event with its original timestamp,
  payload, and source event ID, while retaining one processed state snapshot
  per merged batch.
- A periodic one-second flusher persists partial batches without requiring a
  later packet or server shutdown.
- Event inserts are idempotent against already persisted source event IDs, so
  rerunning lifespan tests or retrying a completed persistence operation does
  not fail on the unique constraint.
- Queue coverage now asserts that merged packets retain every raw event ID.

## Before/after live evidence

Both runs used a fresh isolated SQLite database and the same load generator
from `scripts\`.

| Check | Before fix | After fix |
|---|---:|---:|
| Load-generator packets | 5,000 sent, 0 failed | 5,000 sent, 0 failed |
| Warm-up packets | 1,000 | 1,000 |
| Queue after drain | `queued=0`, `in_flight=0`, `dead_letters=0` | `queued=0`, `in_flight=0`, `dead_letters=0` |
| Processor/DB health | healthy, running, initialized | healthy, running, initialized |
| `telemetry_events` after load | 111 merged rows | 6,000 raw rows |
| Unique persisted source IDs | not equivalent to raw load count | 6,000 |

The post-fix database was then used for the complete HTTP simulator and smoke
client. Final counts were `6025` telemetry events, `126` state snapshots, and
`7` alerts. After stopping and restarting the server against the same
database, counts remained unchanged and `/health`, `/ready`, and queue metrics
returned healthy/ready, `queued=0`, `in_flight=0`, and `dead_letters=0`.

## Automated and demo verification

| Check | Result |
|---|---|
| `\.venv\Scripts\python -m pytest tests -q` | **PASS — 93 passed, 2 warnings** |
| `\.venv\Scripts\python -m compileall -q app simulator tests scripts` | **PASS** |
| `\.venv\Scripts\python -m pip check` | **PASS — no broken requirements** |
| `mypy app simulator --ignore-missing-imports --show-error-codes` | **PASS — no issues in 27 files** |
| `python simulator\runner.py --scenario all --speed 4 --timeout 20 --run-id postfix-20260817` | **PASS — all five scenarios** |
| `python scripts\test_client.py` | **PASS — five packets, queue empty** |
| Restart using the same SQLite database | **PASS — health/readiness and counts preserved** |

The two pytest warnings are the existing Starlette/httpx deprecation warning
and pytest-cache directory warning. The project virtual environment does not
expose `mypy` as a Python module, so the successful type check used the
available `mypy` command on PATH.

## Operational command correction

To inspect the database used by a server started from the repository root,
run SQLite from that root or pass an absolute path:

```powershell
cd C:\Vivek_projects\motorq_design
sqlite3 .\motorq.db "SELECT COUNT(*) FROM telemetry_events"
```

Do not query `scripts\motorq.db` unless the server itself was intentionally
started with that working directory/database. The application does not copy
or mirror its SQLite database into the generator directory.

## Remaining boundary

The raw telemetry history is now durable, but startup still restores vehicles,
rules, and alerts rather than replaying field-level hot state from
`state_snapshots`. The local notification sink is also not an external
email/SMS/webhook integration. Those are separate product boundaries and do
not block this telemetry persistence verdict.
