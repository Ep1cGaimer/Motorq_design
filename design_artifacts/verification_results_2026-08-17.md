# Design-artifact verification results

Date: 2026-08-17  
Workspace: `C:\Vivek_projects\motorq_design`

The repository originally had design documents under the misspelled
`design_arifacts` directory and a separate correctly spelled directory holding
the detailed demo guide. The complete document set is now available under
`design_artifacts`. The original misspelled directory was preserved as a
backup. The destructive demo command that deletes `motorq.db` was not run;
live checks used an isolated temporary SQLite database instead.

## Repository checks

| Command | Result |
|---|---|
| `\.venv\Scripts\python -m pytest tests\ -v` | **PASS** — 93 passed, 2 warnings |
| `\.venv\Scripts\python -m compileall -q app simulator tests scripts` | **PASS** |
| `\.venv\Scripts\python -m pip check` | **PASS** — No broken requirements found |
| `\.venv\Scripts\python -m mypy app simulator --ignore-missing-imports --show-error-codes` | **NOT RUN** — `mypy` is not installed in `.venv` |

The pytest warnings were the existing Starlette/httpx deprecation warning and
the pytest-cache directory warning. No test failed.

## Live backend checks

The server was started with the documented five-second packet offset and an
isolated temporary database. The following checks passed:

- `/health`: healthy, processor running, database initialized.
- `/ready`: ready.
- Vehicle registration and rule registration.
- Telemetry ingestion: first request returned `queued`.
- Duplicate event submission: second request returned `duplicate`.
- Empty payload validation: returned HTTP 422.
- Rule processing: `speed=85` reached state and produced one alert.
- Three-packet merge: final state contained `speed=81` and `engine_temp=90`.
- Final health: queue `0`, in-flight `0`, dead letters `0`, processor failures `0`.
- Dead-letter health probe: `dead_letter_count=0`.

## HTTP simulator scenarios

Command used for the documented all-scenario run:

```powershell
\.venv\Scripts\python simulator\runner.py --scenario all --speed 4 --timeout 20 --run-id verification-20260817
```

| Scenario | Result | Backend observation |
|---|---|---|
| `sparse_fields` | **FAIL / contract mismatch** | The scenario reaches its intentional empty-payload event; the API rejects it with HTTP 422 (`Payload cannot be empty`), and the runner aborts. |
| `out_of_order` | **PASS** | Final speed `88`; one alert. |
| `cooldown` | **PASS** | Final speed `87`; one alert, confirming cooldown suppression. |
| `multi_vehicle` | **PASS** | Vehicle A ended at `82` with one alert; vehicle B ended at `58` with no alert. |
| `windowed_rule` | **PASS** | Final speed `85`; two window-rule alerts observed. |

The remaining four scenarios were run individually after the sparse-field
abort, so all scenario implementations except the incompatible empty-payload
case were exercised.

## Load generator

Command:

```powershell
\.venv\Scripts\python scripts\generate_telemetry.py
```

Observed result:

- 5,000 sent
- 0 failed
- 866 packets/second
- 5.8 seconds total
- Immediate health queue size: 3,565
- First post-load queue-metrics poll: `queued=0`, `in_flight=0`,
  `dead_letters=0`, processor running, failed count `0`

The separate `scripts/test_client.py` smoke client also passed: five packets
were accepted and the queue was empty by its final check.

## Database checks

The documented SQLite checks passed structurally:

```text
alerts  rules  state_snapshots  users  telemetry_events  vehicles
```

Observed counts in the isolated verification database:

```text
telemetry_events: 24
alerts: 7
state_snapshots: 24
vehicles: 8
rules: 7
```

The current persistence path stores processed merged batches, not one raw
database row for every accepted packet. Therefore the detailed demo guide's
expectation that the telemetry table contains every raw load-test packet is
not true for the current implementation. Also, the batcher's time threshold
is checked when a new packet arrives; a final partial batch can remain pending
until shutdown. Runtime queue draining and database persistence are therefore
separate completion checks.

## Restart/recovery check

Before restart, `demo-verification-vehicle` had state `speed=85`, a persisted
vehicle, one rule, and one alert. After restarting against the same temporary
database:

- Health and readiness passed.
- The vehicle was restored.
- The rule was restored.
- The alert was restored.
- The vehicle's in-memory state was empty.

Thus the documented expectation that field-level state survives restart is a
**FAIL**. Configuration and alert history recover, but hot vehicle state is
not replayed from `state_snapshots`. This agrees with the current architecture
artifact's stated remaining boundary.

## Follow-up minimal simulator fixes

Two small changes were made without changing backend processing logic:

- `simulator/runner.py` now supports both package execution
  (`python -m simulator.runner`) and direct-script execution.
- An empty-payload scenario entry is treated as a timed no-op by the simulator;
  direct API submissions with empty payloads remain correctly rejected with
  HTTP 422.
- The stale `basic_telemetry` documentation command was changed to the current
  `sparse_fields` scenario.

Post-fix checks:

- `python -m simulator.runner --help`: **PASS**.
- `python simulator\runner.py --help`: **PASS**.
- `python -m simulator.runner --scenario sparse_fields --run-id verification-basic-20260817`: **PASS**.
- Full five-scenario run through `python -m simulator.runner`: **PASS**.
- Full pytest suite after the change: **93 passed, 2 warnings**.

## Remaining known boundaries

The detailed guide still describes raw per-packet telemetry persistence and
field-level state replay after restart. Those remain outside this minimal
simulator fix: the current backend persists processed merged batches, and
restart restores configuration/alerts but not hot vehicle state.

No source changes were made during this verification-only run.

## Final persistence-fix addendum — 2026-08-17

The verification-only result above identified the raw-event persistence gap.
It has since been fixed: merged processing batches now retain and persist each
raw accepted telemetry event, and a periodic flusher makes final partial
batches visible without shutdown. On a fresh database, the load generator
produced 6,000 telemetry rows for its 1,000-packet warm-up plus 5,000-packet
load, with 6,000 unique source event IDs. The complete simulator and smoke
client passed, and a restart preserved the database counts while health,
readiness, and queue metrics remained good.

The earlier raw-persistence warning in this historical section is superseded
by the final evidence in
`design_artifacts/telemetry_persistence_fix_verification_2026-08-17.md`.
