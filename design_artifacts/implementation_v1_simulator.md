# Implementation v1: Live Telemetry Simulator

## What changed

The simulator now drives the real FastAPI application over HTTP. It no
longer keeps a second local copy of vehicle state, JSONLogic evaluation, or
alert cooldown behavior.

### Simulator

- `simulator/api_client.py` now uses `httpx.AsyncClient` against
  `MOTORQ_SIMULATOR_BASE_URL` or `http://127.0.0.1:8000`.
- Vehicles are registered with `POST /vehicles`, rules with `POST /rules`,
  and telemetry with `POST /telemetry`.
- The client can wait for a vehicle to leave the backend queue and then reads
  `/state/{vehicle_id}` and `/alerts?vehicle_id=...`.
- Every run gets a unique `sim-*` ID by default, so the in-memory backend can
  be reused without accidentally mixing a previous run's rules with a new
  run. Use `--run-id` when a stable prefix is useful.
- `simulator/runner.py` supports all five existing scenarios, configurable
  dispatch speed, optional per-packet waiting, backend timeouts, and a custom
  API URL.
- The simulator output distinguishes packets that were queued from the final
  state and alerts returned by the backend.

### Backend integration fixes required by the live path

- Added `POST /vehicles` and `GET /vehicles` so the simulator can explicitly
  register state, TTL, and ring-buffer configuration.
- Added per-rule `cooldown_seconds`, `evaluation_mode`, and `window_config`
  handling to `POST /rules`. Rules are registered with `AlertService`, so
  alert statistics include simulator rules.
- Added state metadata to `/state/{vehicle_id}`: last update timestamps,
  field freshness, and configured TTLs. `/state` now includes snapshots for
  all registered vehicles.
- Fixed packet merging so one vehicle's merged state is emitted once, rather
  than once for every heap entry. The earliest vehicle timestamp is retained
  when packets arrive out of order.
- Added backend handling for the simulator's JSONLogic-shaped `avg` window
  operator using the configured ring buffer.
- Vehicle TTL/window configuration is copied and can be applied safely when a
  vehicle is registered before or after its rule is created.

## Why this design

The rule engine, queue offset, state freshness checks, ring buffers, and alert
deduplication all live in the backend. Keeping those decisions in one place
means simulator results are representative of the deployed processing path.
The simulator is only a producer and observer, just like an external vehicle
gateway and monitoring client.

The default runner streams packets according to each scenario's offsets and
settles the scenario at the end. This lets packets for one vehicle arrive in
the same backend offset window and exercise payload merging. Add
`--wait-each` when packet-by-packet processing is more useful than streaming.

## How to run

From `C:\Vivek_projects\motorq_design`, activate the existing environment if
needed:

```powershell
.\.venv\Scripts\Activate.ps1
```

Start the backend in one terminal:

```powershell
python run.py
```

The default packet offset is five seconds. For a quicker interactive demo,
use a separate server terminal with a smaller offset:

```powershell
$env:MOTORQ_PACKET_OFFSET_SECONDS = "0.5"
python run.py
```

Run the complete simulator in a second terminal:

```powershell
python simulator\runner.py --scenario all --speed 4
```

Useful focused runs:

```powershell
python simulator\runner.py --scenario cooldown --speed 1
python simulator\runner.py --scenario windowed_rule --speed 4
python simulator\runner.py --scenario out_of_order --speed 4 --run-id ordering-demo
```

If the backend is on another URL:

```powershell
python simulator\runner.py --base-url http://127.0.0.1:8000 --scenario all
```

The runner prints the generated run ID and vehicle IDs. Use those IDs to
query the live backend while or after the simulator runs:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/state
Invoke-RestMethod http://127.0.0.1:8000/state/<vehicle-id>
Invoke-RestMethod http://127.0.0.1:8000/alerts
Invoke-RestMethod http://127.0.0.1:8000/alerts?vehicle_id=<vehicle-id>
Invoke-RestMethod http://127.0.0.1:8000/alerts/stats
Invoke-RestMethod http://127.0.0.1:8000/rules
```

The backend is intentionally in-memory, so restarting it clears vehicles,
rules, state, and alerts. A new simulator run uses unique IDs to avoid
collisions when the same backend process stays running.

## Verification

The existing test suite remains green:

```powershell
.\.venv\Scripts\python -m pytest tests -q
```

The final live check used the backend process, then ran the cooldown,
windowed, sparse-field, out-of-order, and multi-vehicle scenarios through the
HTTP client. The returned states and alerts came from the backend endpoints,
not simulator-side evaluation.
deep scan find current implementation issues and add it in the design artifacts look into entire project