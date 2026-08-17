# Telemetry batching fix and verification

Date: 2026-08-17

## Observed failure

The load generator accepted all packets, but the processor stopped making
progress. A reproduced run with 6,000 queued packets processed 100 merged
batches and then stayed healthy-looking with `5,499` packets reported in the
queue, `0` callback failures, and a still-running processor task.

## Root cause

`VehicleQueues.get_ready()` selected packets through the merge-window boundary
from `_vehicle_packets`. Some selected packets were newer than the readiness
cutoff and therefore had not yet been popped from `_heap`. The old code removed
selected entries from the per-vehicle state but restored only popped entries,
leaving those selected packets in the heap without pending state. Later polls
re-popped the orphaned entries and returned no work, so the queue could never
reach zero.

## Fixes

- `app/telemetry/ordering.py` now removes selected enqueue keys from both the
  remaining heap and the popped-item restoration list before heapifying.
- `app/alerts/service.py` normalizes SQLite-restored naive datetimes to UTC so
  persisted cooldowns do not prevent application startup.
- `tests/test_queue.py` covers a ready root plus a newer packet selected inside
  the same merge window and asserts that the queue is empty afterward.
- `tests/test_hardening.py` covers restoration of a SQLite-style naive alert
  cooldown.

## Verification evidence

| Check | Result |
|---|---|
| `python -m pytest tests -q` | `93 passed, 2 warnings` |
| `python -m compileall -q app simulator tests scripts` | Passed with no syntax errors |
| `python -m pip check` | `No broken requirements found.` |
| `scripts/generate_telemetry.py` | `5,000 sent, 0 failed`, `743 packets/second`, `6.7s` |
| Post-load queue metrics | `queued=0`, `in_flight=0`, `dead_letters=0`, processor running, failed count `0` |
| Server health after load | `database_initialized=true`, `processor_running=true` |
| Mypy | Not run: `mypy` is not installed in the project virtual environment |

The two pytest warnings are the existing Starlette/httpx deprecation warning
and the local pytest-cache directory warning; neither represents a test
failure.

## Follow-up persistence verification

The first verification above established queue draining but also exposed a
separate persistence contract gap: the callback persisted one merged event per
processing window. A follow-up fix now carries every raw accepted event
through `MergedPacket`, writes those events in the existing database batches,
and periodically flushes partial batches.

On a fresh database, the same load generator admitted 5,000 packets plus its
1,000-packet warm-up with zero failures. After queue drain and the one-second
flush interval, `telemetry_events` contained 6,000 rows with 6,000 unique
source event IDs. The full five-scenario simulator, smoke client, automated
suite (`93 passed, 2 warnings`), compilation, dependency check, type check,
and restart health check also passed. Full evidence is in
`design_artifacts/telemetry_persistence_fix_verification_2026-08-17.md`.
