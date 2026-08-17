# MotorQ Telemetry Rule Engine — Updated Demo Video Guide

**Recorded against:** 2026-08-17 implementation  
**Recommended length:** 8–12 minutes  
**Audience:** reviewers, interviewers, and developers validating the telemetry pipeline

## Demo objective

Show the complete path from telemetry admission to background processing:

1. API health and readiness.
2. Vehicle and rule registration.
3. Queue admission and the five-second processing offset.
4. Rule evaluation and alert creation.
5. Duplicate suppression.
6. Merging several telemetry packets into one vehicle state.
7. All deterministic simulator scenarios.
8. Load generation and queue drain.
9. SQLite persistence and the current restart boundary.

The video should distinguish an accepted packet from a processed packet. A `202` response means the packet entered the queue; it does not mean that rule evaluation has completed.

## Before recording

Use two PowerShell terminals. Run all commands from the repository root.

### Terminal 1 — start the API

```powershell
Set-Location C:\Vivek_projects\motorq_design
.\.venv\Scripts\python -m pip check
.\.venv\Scripts\python run.py
```

The default database is `motorq.db`. To keep the recording isolated from existing data, use a separate terminal session and start the server with:

```powershell
$env:MOTORQ_DATABASE_URL = "sqlite+aiosqlite:///./demo_video.db"
$env:MOTORQ_PACKET_OFFSET_SECONDS = "5"
.\.venv\Scripts\python run.py
```

Do not delete `motorq.db`; the isolated database option is only for a clean recording.

### Terminal 2 — API helpers

```powershell
Set-Location C:\Vivek_projects\motorq_design
$baseUrl = "http://127.0.0.1:8000"

function Get-ApiJson {
  param([string]$Path)
  Invoke-RestMethod -Uri "$baseUrl$Path"
}

function Post-ApiJson {
  param([string]$Path, [hashtable]$Body)
  Invoke-RestMethod -Uri "$baseUrl$Path" -Method Post `
    -ContentType "application/json" `
    -Body ($Body | ConvertTo-Json -Depth 20)
}
```

## Shot 1 — health and readiness

Run:

```powershell
Get-ApiJson "/health" | ConvertTo-Json -Depth 5
Get-ApiJson "/ready" | ConvertTo-Json -Depth 5
```

Point out:

- `status` is `healthy`.
- `processor_running` is `true`.
- `database_initialized` is `true`.
- Readiness reports the service as ready.

Suggested narration: “The API is live, the database is initialized, and the background processor is running before any demo traffic is sent.”

## Shot 2 — register a vehicle and rule

Run:

```powershell
$vehicleId = "video-demo-vehicle"
$ruleId = "video-demo-speed-rule"

Post-ApiJson "/vehicles" @{
  vehicle_id = $vehicleId
  field_ttls = @{ speed = 60 }
  window_config = @{}
} | ConvertTo-Json -Depth 10

Post-ApiJson "/rules" @{
  rule_id = $ruleId
  name = "Video demo speed rule"
  expression = @{ ">=" = @(@{ var = "speed" }, 80) }
  required_fields = @("speed")
  cooldown_seconds = 60
  priority = 10
} | ConvertTo-Json -Depth 10

Get-ApiJson "/vehicles" | ConvertTo-Json -Depth 10
Get-ApiJson "/rules" | ConvertTo-Json -Depth 10
```

Suggested narration: “This vehicle keeps a short-lived speed value, and the rule fires when speed is at least 80.”

## Shot 3 — enqueue telemetry

Use an old event timestamp so the five-second offset is visible without waiting for the event timestamp itself:

```powershell
$eventTimestamp = (Get-Date).ToUniversalTime().AddSeconds(-10).ToString("o")
$telemetry = @{
  vehicle_id = $vehicleId
  timestamp = $eventTimestamp
  event_id = "video-demo-event-001"
  payload = @{ speed = 85 }
}

Post-ApiJson "/telemetry" $telemetry | ConvertTo-Json -Depth 10
Get-ApiJson "/telemetry/queue/size" | ConvertTo-Json -Depth 5
Get-ApiJson "/telemetry/queue/peek?limit=5" | ConvertTo-Json -Depth 10
```

Expected result: an accepted/queued response, followed briefly by a nonzero queue size. Explain that the producer accepted the packet while the worker processes it asynchronously.

## Shot 4 — show processing and alerting

Poll until the queue is drained:

```powershell
do {
  $metrics = Get-ApiJson "/telemetry/queue/metrics"
  $metrics | ConvertTo-Json -Depth 5
  Start-Sleep -Seconds 1
} while (($metrics.queued -gt 0) -or ($metrics.in_flight -gt 0))

Get-ApiJson "/state/$vehicleId" | ConvertTo-Json -Depth 10
Get-ApiJson "/alerts?vehicle_id=$vehicleId" | ConvertTo-Json -Depth 10
```

Expected result:

- Vehicle state contains `speed: 85`.
- One alert exists for the speed rule.
- `queued` and `in_flight` are zero.

Suggested narration: “The worker has now merged the packet into the vehicle state and evaluated the rule. The alert is visible only after background processing completes.”

## Shot 5 — duplicate suppression

Send the exact same event again:

```powershell
Post-ApiJson "/telemetry" $telemetry | ConvertTo-Json -Depth 10
Get-ApiJson "/alerts?vehicle_id=$vehicleId" | ConvertTo-Json -Depth 10
```

Expected result: the API identifies the event as a duplicate and does not create a second alert. Explain that `event_id` is the idempotency key for this demonstration.

## Shot 6 — merge out-of-order fields

Send three packets with the same vehicle and older timestamps. They contain different fields so the final state demonstrates field-level merging:

```powershell
$mergeId = "video-demo-merge"
$mergeBase = (Get-Date).ToUniversalTime().AddSeconds(-30)

Post-ApiJson "/telemetry" @{
  vehicle_id = $vehicleId
  timestamp = $mergeBase.ToString("o")
  event_id = "$mergeId-001"
  payload = @{ speed = 80 }
} | ConvertTo-Json -Depth 10

Post-ApiJson "/telemetry" @{
  vehicle_id = $vehicleId
  timestamp = $mergeBase.AddSeconds(1).ToString("o")
  event_id = "$mergeId-002"
  payload = @{ engine_temp = 90 }
} | ConvertTo-Json -Depth 10

Post-ApiJson "/telemetry" @{
  vehicle_id = $vehicleId
  timestamp = $mergeBase.AddSeconds(2).ToString("o")
  event_id = "$mergeId-003"
  payload = @{ speed = 81 }
} | ConvertTo-Json -Depth 10

Start-Sleep -Seconds 7
Get-ApiJson "/state/$vehicleId" | ConvertTo-Json -Depth 10
```

Expected result: the state contains `engine_temp: 90` and the latest speed value, `speed: 81`. Explain that packets are merged by field rather than replacing the complete vehicle snapshot.

## Shot 7 — run every simulator scenario

The simulator supports both module and direct-script execution. Use module execution for the recording:

```powershell
.\.venv\Scripts\python -m simulator.runner `
  --scenario all `
  --speed 4 `
  --timeout 20 `
  --run-id video-simulator-20260817
```

Expected scenarios:

- `sparse_fields` — an empty event is a timed no-op and is shown as `[skipped]`.
- `out_of_order` — delayed fields are merged without losing newer field values.
- `cooldown` — repeated matches are suppressed during the cooldown period.
- `multi_vehicle` — events remain isolated by vehicle.
- `windowed_rule` — a rule is evaluated over its configured time window.

The final line should report all five scenarios as passed. Optional focused runs:

```powershell
.\.venv\Scripts\python -m simulator.runner --scenario cooldown --speed 1
.\.venv\Scripts\python -m simulator.runner --scenario windowed_rule --speed 4
```

## Shot 8 — generate load and observe queue drain

Run:

```powershell
.\.venv\Scripts\python scripts/generate_telemetry.py
```

The expected admission result is approximately:

```text
Total: 5000 sent, 0 failed
```

Immediately capture:

```powershell
Get-ApiJson "/health" | ConvertTo-Json -Depth 5
Get-ApiJson "/telemetry/queue/metrics" | ConvertTo-Json -Depth 5
```

Then poll until processing completes:

```powershell
do {
  $metrics = Get-ApiJson "/telemetry/queue/metrics"
  $metrics | ConvertTo-Json -Depth 5
  Start-Sleep -Seconds 2
} while (($metrics.queued -gt 0) -or ($metrics.in_flight -gt 0))
```

Expected final health/metrics include:

```text
processor_running: true
dead_letters: 0
processor_failed_count: 0
queued: 0
in_flight: 0
```

Narration: “The load-generator rate is admission throughput. The queue metric is the processing backlog, so it can remain nonzero after the sender has finished and should be checked again after the worker drains it.”

## Shot 9 — inspect SQLite persistence

If the isolated database was used:

```powershell
sqlite3 .\demo_video.db ".tables"
sqlite3 .\demo_video.db "select count(*) from telemetry_events;"
sqlite3 .\demo_video.db "select count(*) from alerts;"
sqlite3 .\demo_video.db "select count(*) from state_snapshots;"
```

For the default database, replace `demo_video.db` with `motorq.db`.

Important wording: persistence stores one raw telemetry row per accepted event
ID, while state evaluation and snapshots are produced from processed merged
batches. The persistence batcher flushes partial batches periodically, so a
queue-drained database check can be performed without stopping the server.

## Shot 10 — optional restart boundary

Before stopping the server, capture:

```powershell
Get-ApiJson "/vehicles" | ConvertTo-Json -Depth 10
Get-ApiJson "/rules" | ConvertTo-Json -Depth 10
Get-ApiJson "/state/$vehicleId" | ConvertTo-Json -Depth 10
Get-ApiJson "/alerts?vehicle_id=$vehicleId" | ConvertTo-Json -Depth 10
```

Stop the server with `Ctrl+C`, restart it using the same database, and repeat the four requests plus:

```powershell
Get-ApiJson "/health" | ConvertTo-Json -Depth 5
Get-ApiJson "/ready" | ConvertTo-Json -Depth 5
```

Current verified boundary:

- Vehicles, rules, and persisted alerts are restored.
- Hot field-level vehicle state is not replayed from raw telemetry on restart.
- Do not claim complete crash recovery or raw-event replay in the video.

## Closing shot

Finish with:

```powershell
Get-ApiJson "/health" | ConvertTo-Json -Depth 5
Get-ApiJson "/telemetry/queue/metrics" | ConvertTo-Json -Depth 5
```

Close on `healthy`, a running processor, zero queue backlog, zero dead letters, and zero processor failures.

## Troubleshooting notes

- If `/ready` is unavailable, wait for the server startup message before sending traffic.
- A nonzero queue immediately after submission is expected because processing is asynchronous and uses the configured offset.
- Old timestamps in the examples make the demo deterministic; they are not evidence that the API accepts stale events specially.
- The API rejects an empty telemetry payload, while the simulator’s sparse empty event is intentionally a timed no-op.
- Both `python -m simulator.runner` and `python simulator\runner.py` are supported.
- Do not use the pre-fix `basic_telemetry` simulator name; the current sparse-fields scenario is `sparse_fields`.

## Claims checklist for the presenter

Use these precise claims:

- “Packets are accepted into a bounded asynchronous queue.”
- “The worker merges fields and evaluates rules after admission.”
- “Duplicate event IDs are suppressed.”
- “The simulator covers sparse fields, out-of-order data, cooldowns, multiple vehicles, and windowed rules.”
- “The verified load run admitted 5,000 packets with zero sender failures; processing completion must be shown separately through queue metrics.”
- “SQLite persists raw telemetry events, processed snapshots, and configured entities; complete hot-state replay is not currently demonstrated.”
