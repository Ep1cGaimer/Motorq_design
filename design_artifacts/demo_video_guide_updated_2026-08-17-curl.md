# MotorQ Telemetry Rule Engine — Updated Demo Video Guide (`curl.exe`)

**Recorded against:** 2026-08-17 implementation  
**Recommended length:** 8–12 minutes

This is the curl-based companion to [`demo_video_guide_updated_2026-08-17.md`](./demo_video_guide_updated_2026-08-17.md). It follows the same demo flow but uses real `curl.exe` requests for API calls.

## Windows note

Use `curl.exe`, not `curl`. In Windows PowerShell, `curl` may resolve to the `Invoke-WebRequest` alias. The explicit `.exe` calls the actual curl binary.

Use two PowerShell terminals from the repository root.

## Terminal 1 — start the API

```powershell
Set-Location C:\Vivek_projects\motorq_design
.\.venv\Scripts\python -m pip check
.\.venv\Scripts\python run.py
```

For a clean recording database, use an isolated database instead of changing or deleting `motorq.db`:

```powershell
$env:MOTORQ_DATABASE_URL = "sqlite+aiosqlite:///./demo_video.db"
$env:MOTORQ_PACKET_OFFSET_SECONDS = "5"
.\.venv\Scripts\python run.py
```

## Terminal 2 — curl helpers

```powershell
Set-Location C:\Vivek_projects\motorq_design
$baseUrl = "http://127.0.0.1:8000"

function Get-CurlObject {
  param([string]$Path)
  $raw = curl.exe -sS "$baseUrl$Path"
  return ($raw | ConvertFrom-Json)
}

function Show-CurlObject {
  param($Value)
  $Value | ConvertTo-Json -Depth 20
}

function Post-CurlObject {
  param([string]$Path, [string]$Body)
  $raw = curl.exe -sS -X POST "$baseUrl$Path" `
    -H "Content-Type: application/json" `
    --data-raw $Body
  return ($raw | ConvertFrom-Json)
}
```

## 1. Health and readiness

```powershell
Show-CurlObject (Get-CurlObject "/health")
Show-CurlObject (Get-CurlObject "/ready")
```

Expected: `healthy`, `ready`, `processor_running: true`, and `database_initialized: true`.

## 2. Register a vehicle and rule

```powershell
$vehicleId = "video-curl-vehicle"
$ruleId = "video-curl-speed-rule"

$vehicleBody = '{"vehicle_id":"video-curl-vehicle","field_ttls":{"speed":60},"window_config":{}}'
Show-CurlObject (Post-CurlObject "/vehicles" $vehicleBody)

$ruleBody = '{"vehicle_id":"video-curl-vehicle","rule_id":"video-curl-speed-rule","name":"Curl demo speed rule","expression":{">=":[{"var":"speed"},80]},"required_fields":["speed"],"cooldown_seconds":60,"priority":10}'
Show-CurlObject (Post-CurlObject "/rules" $ruleBody)

Show-CurlObject (Get-CurlObject "/vehicles")
Show-CurlObject (Get-CurlObject "/rules?vehicle_id=video-curl-vehicle")
```

The rule fires when `speed >= 80` for this vehicle.

## 3. Enqueue telemetry and show HTTP 202

Create an event timestamp ten seconds in the past so the configured five-second offset is easy to demonstrate:

```powershell
$eventTimestamp = (Get-Date).ToUniversalTime().AddSeconds(-10).ToString("o")
$telemetryJson = @"
{
  "vehicle_id": "$vehicleId",
  "timestamp": "$eventTimestamp",
  "event_id": "video-curl-event-001",
  "payload": { "speed": 85 }
}
"@

curl.exe -sS -i -X POST "$baseUrl/telemetry" `
  -H "Content-Type: application/json" `
  --data-raw $telemetryJson

Show-CurlObject (Get-CurlObject "/telemetry/queue/size")
Show-CurlObject (Get-CurlObject "/telemetry/queue/peek")
```

Point out the `202 Accepted` response. It means the packet entered the queue; rule evaluation is still asynchronous.

## 4. Poll processing and inspect the alert

```powershell
do {
  $metrics = Get-CurlObject "/telemetry/queue/metrics"
  Show-CurlObject $metrics
  Start-Sleep -Seconds 1
} while (($metrics.queued -gt 0) -or ($metrics.in_flight -gt 0))

Show-CurlObject (Get-CurlObject "/state/$vehicleId")
Show-CurlObject (Get-CurlObject "/alerts?vehicle_id=$vehicleId")
```

Expected: vehicle state contains `speed: 85`, one alert exists, and the queue metrics show zero queued and in-flight batches.

## 5. Demonstrate duplicate suppression

Send the exact same JSON again:

```powershell
Show-CurlObject (Post-CurlObject "/telemetry" $telemetryJson)
Show-CurlObject (Get-CurlObject "/alerts?vehicle_id=$vehicleId")
```

Expected: the response status is `duplicate` and no second alert is created.

## 6. Demonstrate field-level merging

```powershell
$mergeBase = (Get-Date).ToUniversalTime().AddSeconds(-30)

$mergeOne = @"
{"vehicle_id":"$vehicleId","timestamp":"$($mergeBase.ToString("o"))","event_id":"video-curl-merge-001","payload":{"speed":80}}
"@
$mergeTwo = @"
{"vehicle_id":"$vehicleId","timestamp":"$($mergeBase.AddSeconds(1).ToString("o"))","event_id":"video-curl-merge-002","payload":{"engine_temp":90}}
"@
$mergeThree = @"
{"vehicle_id":"$vehicleId","timestamp":"$($mergeBase.AddSeconds(2).ToString("o"))","event_id":"video-curl-merge-003","payload":{"speed":81}}
"@

Show-CurlObject (Post-CurlObject "/telemetry" $mergeOne)
Show-CurlObject (Post-CurlObject "/telemetry" $mergeTwo)
Show-CurlObject (Post-CurlObject "/telemetry" $mergeThree)
Start-Sleep -Seconds 7
Show-CurlObject (Get-CurlObject "/state/$vehicleId")
```

Expected: the final state keeps `engine_temp: 90` and the newest speed value, `speed: 81`.

## 7. Run all simulator scenarios

```powershell
.\.venv\Scripts\python -m simulator.runner `
  --scenario all `
  --speed 4 `
  --timeout 20 `
  --run-id video-curl-simulator-20260817
```

The five scenarios are `sparse_fields`, `out_of_order`, `cooldown`, `multi_vehicle`, and `windowed_rule`. The sparse empty event is intentionally shown as `[skipped]`; it is a timed no-op in the simulator.

## 8. Run the load generator and prove queue drain

```powershell
.\.venv\Scripts\python scripts/generate_telemetry.py
```

Expected sender result:

```text
Total: 5000 sent, 0 failed
```

Capture the immediate backlog, then poll until it drains:

```powershell
Show-CurlObject (Get-CurlObject "/health")
Show-CurlObject (Get-CurlObject "/telemetry/queue/metrics")

do {
  $metrics = Get-CurlObject "/telemetry/queue/metrics"
  Show-CurlObject $metrics
  Start-Sleep -Seconds 2
} while (($metrics.queued -gt 0) -or ($metrics.in_flight -gt 0))
```

Final evidence should show `queued: 0`, `in_flight: 0`, `dead_letters: 0`, and `processor_failed_count: 0`. The load-generator rate is admission throughput, not proof that all packets have already been processed.

## 9. Inspect SQLite persistence

For the isolated database:

```powershell
sqlite3 .\demo_video.db ".tables"
sqlite3 .\demo_video.db "select count(*) from telemetry_events;"
sqlite3 .\demo_video.db "select count(*) from alerts;"
sqlite3 .\demo_video.db "select count(*) from state_snapshots;"
```

Replace `demo_video.db` with `motorq.db` if the default database was used.
Explain that persistence stores one raw telemetry row per accepted event ID,
plus processed merged-batch snapshots and alerts.

## 10. Optional restart check

Before stopping the server:

```powershell
Show-CurlObject (Get-CurlObject "/vehicles")
Show-CurlObject (Get-CurlObject "/rules")
Show-CurlObject (Get-CurlObject "/state/$vehicleId")
Show-CurlObject (Get-CurlObject "/alerts?vehicle_id=$vehicleId")
```

Stop with `Ctrl+C`, restart using the same database, and repeat the requests plus `/health` and `/ready`.

Current verified boundary: vehicles, rules, and persisted alerts are restored; hot field-level vehicle state is not replayed from raw telemetry on restart. Do not claim complete crash recovery.

## Closing command

```powershell
Show-CurlObject (Get-CurlObject "/health")
Show-CurlObject (Get-CurlObject "/telemetry/queue/metrics")
```

Close on a healthy service, a running processor, zero backlog, zero dead letters, and zero processor failures.

## Troubleshooting

- Use `curl.exe` explicitly in PowerShell.
- Wait for `/ready` to report `ready` before sending traffic.
- A nonzero queue immediately after `POST /telemetry` is expected.
- The API rejects an empty telemetry payload; the simulator’s sparse empty event is a separate intentional no-op.
- Do not use the obsolete `basic_telemetry` scenario; use `sparse_fields`.
- Do not describe raw-event persistence as complete hot-state replay; hot
  field-level state is still not replayed on restart.
