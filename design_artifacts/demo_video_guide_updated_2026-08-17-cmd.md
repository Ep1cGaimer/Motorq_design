# MotorQ Telemetry Rule Engine — Updated Demo Video Guide (`cmd.exe` + curl)

**Recorded against:** 2026-08-17 implementation  
**Recommended length:** 8–12 minutes

This guide is for Windows `cmd.exe`. It uses the installed `curl.exe` client and CMD variable/quoting syntax. The PowerShell versions remain available separately.

## Terminal 1 — start the API

Open `cmd.exe` and run:

```bat
cd /d C:\Vivek_projects\motorq_design
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe run.py
```

For a clean recording database, use a separate CMD window and run these before starting the server:

```bat
cd /d C:\Vivek_projects\motorq_design
set MOTORQ_DATABASE_URL=sqlite+aiosqlite:///./demo_video.db
set MOTORQ_PACKET_OFFSET_SECONDS=5
.venv\Scripts\python.exe run.py
```

Do not delete `motorq.db`; the isolated database option preserves the existing data.

## Terminal 2 — common CMD setup

Open a second `cmd.exe` window:

```bat
cd /d C:\Vivek_projects\motorq_design
set BASE_URL=http://127.0.0.1:8000
set VEHICLE_ID=video-cmd-vehicle
set RULE_ID=video-cmd-speed-rule
```

CMD has no built-in JSON pretty-printer or JSON parser. The commands below print compact JSON directly and use repeated polling commands for queue observation.

## 1. Health and readiness

```bat
curl.exe -sS "%BASE_URL%/health"
curl.exe -sS "%BASE_URL%/ready"
```

Expected: `healthy`, `ready`, `processor_running: true`, and `database_initialized: true`.

Suggested narration: “The API is live, the database is initialized, and the asynchronous processor is running.”

## 2. Register a vehicle and rule

```bat
curl.exe -sS -X POST "%BASE_URL%/vehicles" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"field_ttls\":{\"speed\":60},\"window_config\":{}}"
```

**Note:** The rule requires a JSON file because the `>=` operator contains `>` which CMD treats as output redirection.

First, create `rule.json` with this content:
```json
{
  "vehicle_id": "video-cmd-vehicle",
  "rule_id": "video-cmd-speed-rule",
  "name": "CMD demo speed rule",
  "expression": {">=":[{"var":"speed"},80]},
  "required_fields": ["speed"],
  "cooldown_seconds": 60,
  "priority": 10
}
```

Then send it:
```bat
curl.exe -sS -X POST "%BASE_URL%/rules" -H "Content-Type: application/json" --data-binary @rule.json

curl.exe -sS "%BASE_URL%/vehicles"
curl.exe -sS "%BASE_URL%/rules?vehicle_id=%VEHICLE_ID%"
```

The rule fires when `speed >= 80` for this vehicle.

## 3. Enqueue telemetry and show HTTP 202

Generate a current UTC timestamp with the project’s Python environment. At an interactive CMD prompt use `%T`; inside a `.bat` file use `%%T`.

```bat
for /f "delims=" %T in ('".venv\Scripts\python.exe" -c "from datetime import datetime,timezone,timedelta; print((datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat())"') do set EVENT_TS=%T
```

Send the packet:

```bat
curl.exe -sS -i -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS%\",\"event_id\":\"video-cmd-event-001\",\"payload\":{\"speed\":85}}"

curl.exe -sS "%BASE_URL%/telemetry/queue/size"
curl.exe -sS "%BASE_URL%/telemetry/queue/peek"
```

Point out `HTTP/1.1 202 Accepted`: the packet entered the queue, while rule evaluation happens asynchronously.

## 4. Poll processing and inspect the alert

Run the metrics command repeatedly until both `queued` and `in_flight` are zero:

```bat
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
timeout /t 2 /nobreak
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
timeout /t 2 /nobreak
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
```

Then inspect state and alerts:

```bat
curl.exe -sS "%BASE_URL%/state/%VEHICLE_ID%"
curl.exe -sS "%BASE_URL%/alerts?vehicle_id=%VEHICLE_ID%"
```

Expected: state contains `speed: 85`, one alert exists, and queue metrics show zero queued and in-flight batches.

## 5. Demonstrate duplicate suppression

Send the exact same telemetry request again:

```bat
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS%\",\"event_id\":\"video-cmd-event-001\",\"payload\":{\"speed\":85}}"
curl.exe -sS "%BASE_URL%/alerts?vehicle_id=%VEHICLE_ID%"
```

Expected: the response status is `duplicate` and no second alert is created.

## 6. Demonstrate field-level merging

Use three unique event IDs with different fields:

```bat
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS%\",\"event_id\":\"video-cmd-merge-001\",\"payload\":{\"speed\":80}}"
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS%\",\"event_id\":\"video-cmd-merge-002\",\"payload\":{\"engine_temp\":90}}"
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS%\",\"event_id\":\"video-cmd-merge-003\",\"payload\":{\"speed\":81}}"

timeout /t 7 /nobreak
curl.exe -sS "%BASE_URL%/state/%VEHICLE_ID%"
```

Expected: the final state keeps `engine_temp: 90` and the newest speed value, `speed: 81`.

## 7. Run all simulator scenarios

```bat
.venv\Scripts\python.exe -m simulator.runner --scenario all --speed 4 --timeout 20 --run-id video-cmd-simulator-20260817
```

The five scenarios are `sparse_fields`, `out_of_order`, `cooldown`, `multi_vehicle`, and `windowed_rule`. The sparse empty event is intentionally shown as `[skipped]`; it is a timed no-op in the simulator.

## 8. Run the load generator and prove queue drain

```bat
.venv\Scripts\python.exe scripts\generate_telemetry.py
```

Expected sender result:

```text
Total: 5000 sent, 0 failed
```

Capture the immediate backlog, then repeat the metrics command until the queue drains:

```bat
curl.exe -sS "%BASE_URL%/health"
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
timeout /t 2 /nobreak
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
```

Final evidence should show `queued: 0`, `in_flight: 0`, `dead_letters: 0`, and `processor_failed_count: 0`. The load-generator rate is admission throughput, not proof that all packets have already been processed.

## 9. Inspect SQLite persistence

For the isolated database:

```bat
sqlite3.exe demo_video.db ".tables"
sqlite3.exe demo_video.db "select count(*) from telemetry_events;"
sqlite3.exe demo_video.db "select count(*) from alerts;"
sqlite3.exe demo_video.db "select count(*) from state_snapshots;"
```

Replace `demo_video.db` with `motorq.db` if the default database was used.
Explain that persistence stores one raw telemetry row per accepted event ID,
plus processed merged-batch snapshots and alerts.

## 10. Optional restart check

Before stopping the server:

```bat
curl.exe -sS "%BASE_URL%/vehicles"
curl.exe -sS "%BASE_URL%/rules"
curl.exe -sS "%BASE_URL%/state/%VEHICLE_ID%"
curl.exe -sS "%BASE_URL%/alerts?vehicle_id=%VEHICLE_ID%"
```

Stop the server with `Ctrl+C`, restart it using the same database, and repeat those requests plus:

```bat
curl.exe -sS "%BASE_URL%/health"
curl.exe -sS "%BASE_URL%/ready"
```

Current verified boundary: vehicles, rules, and persisted alerts are restored; hot field-level vehicle state is not replayed from raw telemetry on restart. Do not claim complete crash recovery.

## Closing commands

```bat
curl.exe -sS "%BASE_URL%/health"
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
```

Close on a healthy service, a running processor, zero backlog, zero dead letters, and zero processor failures.

## CMD troubleshooting

- Use `curl.exe` explicitly.
- Use `%NAME%` for CMD variables; use `%%T` instead of `%T` inside a batch file.
- Wait for `/ready` to report `ready` before sending traffic.
- A nonzero queue immediately after `POST /telemetry` is expected.
- The API rejects an empty telemetry payload; the simulator’s sparse empty event is a separate intentional no-op.
- Do not use the obsolete `basic_telemetry` scenario; use `sparse_fields`.
- Do not describe raw-event persistence as complete hot-state replay; hot
  field-level state is still not replayed on restart.
