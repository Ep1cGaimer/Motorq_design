# Detailed Demo Guide - Telemetry Rule Engine

## Overview of What We're Demonstrating

1. **Packet ingestion & queue buffering** - How data enters the system
2. **5-second offset processing** - Why we wait before processing
3. **Multi-vehicle state management** - Tracking multiple vehicles
4. **Rule evaluation & alerts** - How rules trigger alerts
5. **Alert cooldown** - Preventing alert spam
6. **Database persistence** - Everything saved to SQLite
7. **Crash recovery** - State survives restarts
8. **Event deduplication** - Duplicate packets rejected

---

## PRE-DEMO SETUP

### Terminal 1: Start the Server

```bash
cd C:\Vivek_projects\motorq_design

# Clear any existing database for clean demo
rm motorq.db

# Start the server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# You should see:
# INFO: Uvicorn running on http://0.0.0.0:8000
# INFO: Database initialized
# INFO: All components initialized
# INFO: Queue processor started
```

### Terminal 2: Open Swagger UI (in browser)

```
http://localhost:8000/docs
```

This is where you'll interact with the API during the demo.

---

## DEMO STEP 1: Check Health & Empty State

### Command:
```bash
curl http://localhost:8000/health
```

### Expected Output:
```json
{
  "status": "healthy",
  "queue_size": 0,
  "uptime_seconds": 10.5,
  "processor_running": true,
  "database_initialized": true,
  "dead_letter_count": 0,
  "processor_failed_count": 0
}
```

### What This Shows:
- Server is healthy
- Queue is empty (no packets yet)
- Processor is running (background loop active)
- Database is initialized

### Say:
> "The system is running. Notice the queue is empty - no data has arrived yet. The processor is running in the background, waiting for packets."

---

## DEMO STEP 2: Check Initial Vehicle State

### Command:
```bash
curl http://localhost:8000/vehicles
```

### Expected Output:
```json
{"vehicle_ids": ["vehicle-001", "vehicle-002"]}
```

### What This Shows:
- Two demo vehicles are pre-registered
- This is loaded from database on startup

### Say:
> "Two demo vehicles are already registered from the database. These have pre-configured rules."

---

## DEMO STEP 3: Check Pre-Configured Rules

### Command:
```bash
curl http://localhost:8000/rules
```

### Expected Output:
```json
{
  "rules": [
    {
      "id": "speed-limit",
      "vehicle_id": "vehicle-001",
      "name": "Speed Limit Alert",
      "expression": {">=": [{"var": "speed"}, 80]},
      "cooldown_seconds": null,
      ...
    },
    {
      "id": "engine-temp-high",
      "vehicle_id": "vehicle-002",
      "name": "Engine Temperature Alert",
      "expression": {">=": [{"var": "engine_temp"}, 95]},
      ...
    }
  ]
}
```

### What This Shows:
- vehicle-001 has a "if speed >= 80 then alert" rule
- vehicle-002 has a "if engine_temp >= 95 then alert" rule

### Say:
> "We have two rules configured. vehicle-001 fires an alert when speed exceeds 80. vehicle-002 fires when engine temperature exceeds 95."

---

## DEMO STEP 4: Send a Single Telemetry Packet (via Swagger)

### Action in Swagger UI:
1. Expand `POST /telemetry`
2. Click "Try it out"
3. Enter this JSON:

```json
{
  "vehicle_id": "vehicle-001",
  "timestamp": "2026-08-17T10:30:00Z",
  "payload": {
    "speed": 85
  }
}
```

4. Click "Execute"

### Expected Response:
```json
{
  "status": "queued",
  "queue_size": 1,
  "received_at": "2026-08-17T10:30:00.123456Z",
  "event_id": "vehicle-001:2026-08-17T10:30:00+00:00:speed"
}
```

### Check Queue After:
```bash
curl http://localhost:8000/telemetry/queue/size
```
Output: `{"size": 1}`

### Say:
> "Packet is queued immediately. Notice we got a 202 Accepted response - meaning the packet is accepted for processing but not processed yet. The queue shows size=1. This is the key concept - ingestion is decoupled from processing."

---

## DEMO STEP 5: Show Queue Peek (What's Inside)

### Command:
```bash
curl http://localhost:8000/telemetry/queue/peek
```

### Expected Output:
```json
{
  "next_vehicle_id": "vehicle-001",
  "waiting_vehicles": ["vehicle-001"],
  "total_packets": 1
}
```

### What This Shows:
- Next vehicle to be processed is vehicle-001
- 1 packet waiting in queue

### Say:
> "The queue knows what's waiting. vehicle-001 is next to be processed. But it won't process until 5 seconds have passed since the packet's timestamp."

---

## DEMO STEP 6: Wait and Show Offset Processing

### Don't Send Anything for 6 Seconds

After 6 seconds pass, check queue:

```bash
curl http://localhost:8000/telemetry/queue/size
```

### Expected:
- First check (at 5-6s): `{"size": 0}` - packet has been processed
- OR still `{"size": 1}` if not enough time passed

### Check Vehicle State After Processing:
```bash
curl http://localhost:8000/state/vehicle-001
```

### Expected Output:
```json
{
  "vehicle_id": "vehicle-001",
  "state": {"speed": 85},
  "last_updates": {"speed": "2026-08-17T10:30:00+00:00"},
  "field_freshness": {"speed": true},
  "field_ttls": {"default": 60}
}
```

### Check Alerts:
```bash
curl http://localhost:8000/alerts
```

### Expected Output:
```json
{
  "alerts": [
    {
      "id": "speed-limit:vehicle-001:2026-08-17T10:30:05+00:00",
      "rule_id": "speed-limit",
      "vehicle_id": "vehicle-001",
      "triggered_at": "2026-08-17T10:30:05.123456Z",
      "notification_status": "sent",
      ...
    }
  ],
  "stats": {...}
}
```

### Say:
> "After 5 seconds, the processor picked up the packet. It:
> 1. Updated the vehicle state (speed=85)
> 2. Evaluated the rule (85 >= 80 = true)
> 3. Fired an alert
>
> The state endpoint shows the current speed. The alerts endpoint shows the alert that was triggered."

---

## DEMO STEP 7: Show Multi-Vehicle & Alert Cooldown

### In Swagger UI - Send 3 Rapid Packets for vehicle-001

**Packet 1:**
```json
{
  "vehicle_id": "vehicle-001",
  "timestamp": "2026-08-17T10:35:00Z",
  "payload": {"speed": 85}
}
```

**Packet 2 (1 second later):**
```json
{
  "vehicle_id": "vehicle-001",
  "timestamp": "2026-08-17T10:35:01Z",
  "payload": {"speed": 86}
}
```

**Packet 3 (7 seconds later):**
```json
{
  "vehicle_id": "vehicle-001",
  "timestamp": "2026-08-17T10:35:08Z",
  "payload": {"speed": 87}
}
```

### After All Processed, Check Alerts:
```bash
curl http://localhost:8000/alerts?vehicle_id=vehicle-001&limit=10
```

### Expected Output:
```
Alert 1: triggered (speed=85)
Alert 2: suppressed (cooldown active until 10:35:10)
Alert 3: triggered (cooldown expired)
```

### What This Shows:
- First packet fires alert
- Second packet arrives during cooldown - suppressed
- Third packet arrives after cooldown expired - fires again

### Say:
> "We sent 3 packets with speed 85, 86, and 87. But we only got 2 alerts. The second packet was suppressed because we have a cooldown. The rule fired at t=0, then any matches in the next 10 seconds are blocked. After 10 seconds, the rule fires again. This prevents alert spam."

---

## DEMO STEP 8: Show Event Deduplication

### In Swagger UI - Send Same Packet Twice with Same event_id

**Packet 1:**
```json
{
  "vehicle_id": "demo-vehicle",
  "timestamp": "2026-08-17T10:40:00Z",
  "payload": {"speed": 75},
  "event_id": "unique-packet-123"
}
```

Response: `{"status": "queued", ...}`

**Packet 2 (same data, same event_id):**
```json
{
  "vehicle_id": "demo-vehicle",
  "timestamp": "2026-08-17T10:40:00Z",
  "payload": {"speed": 75},
  "event_id": "unique-packet-123"
}
```

Response: `{"status": "duplicate", ...}`

### What This Shows:
- First packet accepted
- Second packet rejected as duplicate

### Say:
> "If a vehicle retries a packet due to network issues, we detect it and don't process it twice. The second one returns 'duplicate' immediately. This is crucial for idempotent operations."

---

## DEMO STEP 9: Run Load Test & Show Performance

### In a New Terminal (Terminal 3):

```bash
cd C:\Vivek_projects\motorq_design
python scripts/generate_telemetry.py
```

### Expected Output:
```
MotorQ Telemetry Load Generator
------------------------------------------
Target: 100 vehicles, 1000 packets per batch

Warming up...
Generating load...
  Batch: 1000 ok, 0 failed, 200 pkt/s
  Batch: 1000 ok, 0 failed, 195 pkt/s
  ...
------------------------------------------
Total: 5000 sent, 0 failed
Rate: 980 packets/second
```

### Immediately After, Check Queue:
```bash
curl http://localhost:8000/telemetry/queue/size
```

### Expected:
```json
{"size": 4500}
```
(Amount varies - packets queued but not all processed yet due to 5-second offset)

### Wait 30 Seconds, Check Again:
```bash
Start-Sleep 30
curl http://localhost:8000/telemetry/queue/size
```

### Expected:
```json
{"size": 100}
```
(Queue draining - processor catching up)

### Wait 30 More Seconds:
```bash
curl http://localhost:8000/telemetry/queue/size
```

### Expected:
```json
{"size": 0}
```
(Queue fully drained)

### Say:
> "We just sent 5000 packets in 5 seconds. The queue absorbed them all (4500+ in queue immediately after). Then over the next minute, the processor drained them. The system handles burst traffic by buffering."

---

## DEMO STEP 10: Show Database Persistence

### Check Database Tables:
```bash
sqlite3 motorq.db ".tables"
```

### Expected:
```
alerts  rules  state_snapshots  telemetry_events  users  vehicles
```

### Check Telemetry Events:
```bash
sqlite3 motorq.db "SELECT COUNT(*) FROM telemetry_events"
```

### Expected:
```
5082
```
(5000 from load test + 82 from earlier demo packets)

### Check Alerts:
```bash
sqlite3 motorq.db "SELECT id, rule_id, vehicle_id, triggered_at FROM alerts LIMIT 5"
```

### Expected:
```
id  | rule_id           | vehicle_id   | triggered_at
-------------------------------------------------------
1   | speed-limit       | vehicle-001  | 2026-08-17T10:30:05
2   | engine-temp-high  | vehicle-002  | 2026-08-17T10:31:00
...
```

### Check State Snapshots:
```bash
sqlite3 motorq.db "SELECT vehicle_id, snapshot_time, current_state FROM state_snapshots LIMIT 3"
```

### Expected:
```
vehicle-001 | 2026-08-17T10:35:05 | {"speed": 85}
vehicle-001 | 2026-08-17T10:36:00 | {"speed": 87}
vehicle-002 | 2026-08-17T10:31:00 | {"engine_temp": 96}
```

### Say:
> "Everything is persisted. telemetry_events has every packet received. alerts has every alert that fired. state_snapshots has periodic backups of vehicle state. This data survives restarts."

---

## DEMO STEP 11: Crash Recovery

### Step 1: Let State Build Up

```bash
# Send a few packets to vehicle-001
curl -X POST http://localhost:8000/telemetry \
  -H "Content-Type: application/json" \
  -d '{"vehicle_id": "vehicle-001", "timestamp": "2026-08-17T10:45:00Z", "payload": {"speed": 88}}'

# Check current state
curl http://localhost:8000/state/vehicle-001
```
Output should show: `"speed": 88`

### Step 2: Stop the Server (Ctrl+C in Terminal 1)

```
INFO: Shutting down...
INFO: Persistence batcher flushed
INFO: Shutdown complete
```

### Step 3: Check Database State Before Restart

```bash
sqlite3 motorq.db "SELECT vehicle_id, current_state FROM state_snapshots ORDER BY snapshot_time DESC LIMIT 3"
```

### Step 4: Restart the Server

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Step 5: Check if State Was Restored

```bash
curl http://localhost:8000/state/vehicle-001
```

### Expected:
```json
{
  "vehicle_id": "vehicle-001",
  "state": {"speed": 88},
  ...
}
```

The state is restored from the database!

### Check Vehicles Were Restored:
```bash
curl http://localhost:8000/vehicles
```

### Expected:
```json
{"vehicle_ids": ["vehicle-001", "vehicle-002"]}
```

### Check Rules Were Restored:
```bash
curl http://localhost:8000/rules
```

### Expected:
Rules are back - same as before restart.

### Say:
> "We stopped the server - all in-memory state is gone. Then we restarted it. The system read from the database and restored:
> - All vehicles (vehicle-001, vehicle-002)
> - All rules (speed-limit, engine-temp-high)
> - State snapshots (vehicle state was recovered)
>
> This is crash recovery. The system picks up where it left off."

---

## DEMO STEP 12: Show Dead Letter Queue (Failure Handling)

This is harder to demonstrate without causing intentional failures, but you can explain:

### What is a Dead Letter?
When processing fails 3 times, the packet goes to the dead letter queue instead of retrying forever.

### Check Current Dead Letters:
```bash
curl http://localhost:8000/health | Select-String dead_letter
```

### Expected:
```json
"dead_letter_count": 0
```

### Explain:
> "If the database goes down or a packet has corrupt data, we retry 3 times. If it still fails, we move it to 'dead letters' - a log of what we couldn't process. This prevents infinite retry loops. Operators can inspect dead letters and manually replay them once the issue is fixed."

---

## DEMO STEP 13: Show Batch Processing (How Packets Merge)

### Send Multiple Packets for Same Vehicle in Rapid Succession

**Packet 1:**
```json
{
  "vehicle_id": "merge-test",
  "timestamp": "2026-08-17T10:50:00Z",
  "payload": {"speed": 80}
}
```

**Packet 2 (1 second later):**
```json
{
  "vehicle_id": "merge-test",
  "timestamp": "2026-08-17T10:50:01Z",
  "payload": {"engine_temp": 90}
}
```

**Packet 3 (2 seconds later):**
```json
{
  "vehicle_id": "merge-test",
  "timestamp": "2026-08-17T10:50:03Z",
  "payload": {"speed": 81}
}
```

### After Processing (wait 6 seconds):

### Check State:
```bash
curl http://localhost:8000/state/merge-test
```

### Expected:
```json
{
  "vehicle_id": "merge-test",
  "state": {"speed": 81, "engine_temp": 90},
  "last_updates": {
    "speed": "2026-08-17T10:50:03Z",
    "engine_temp": "2026-08-17T10:50:01Z"
  }
}
```

### What Happened:
- Packet 1: speed=80
- Packet 2: engine_temp=90 (merged with packet 1)
- Packet 3: speed=81 (merged with packets 1&2, newer speed overwrites)

The 3 packets became 1 merged update with per-field timestamps.

### Say:
> "Instead of processing 3 separate updates, the system merged them into 1. Notice the state has both speed=81 AND engine_temp=90 - both fields from different packets. The speed timestamp is 10:50:03 (latest) while engine_temp is 10:50:01 (from an earlier packet). This is the per-field timestamp feature - late-arriving fields don't overwrite newer values."

---

## QUICK REFERENCE: All Commands in Order

### Startup
```bash
rm motorq.db
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Check System
```bash
curl http://localhost:8000/health
curl http://localhost:8000/vehicles
curl http://localhost:8000/rules
```

### Check State
```bash
curl http://localhost:8000/state/{vehicle_id}
curl http://localhost:8000/alerts
curl http://localhost:8000/alerts/stats
```

### Check Queue
```bash
curl http://localhost:8000/telemetry/queue/size
curl http://localhost:8000/telemetry/queue/peek
```

### Check Database
```bash
sqlite3 motorq.db ".tables"
sqlite3 motorq.db "SELECT COUNT(*) FROM telemetry_events"
sqlite3 motorq.db "SELECT COUNT(*) FROM alerts"
sqlite3 motorq.db "SELECT * FROM state_snapshots LIMIT 5"
```

### Load Test
```bash
python scripts/generate_telemetry.py
```

### Send Test Packet (via curl)
```bash
curl -X POST http://localhost:8000/telemetry \
  -H "Content-Type: application/json" \
  -d '{"vehicle_id": "test", "timestamp": "2026-08-17T10:30:00Z", "payload": {"speed": 85}}'
```

---

## EXPECTED QUESTIONS & ANSWERS

**Q: Why is there a 5 second delay?**
A: Network packets can arrive out of order. If packet A and B are both from 10:00:00 but B arrives first, waiting 5 seconds ensures both are in the queue before processing. This allows merging of related packets.

**Q: What happens if the database goes down?**
A: Packets stay in the in-memory queue. We retry 3 times, then move to dead letters. The system keeps processing from memory until the database recovers.

**Q: How do you handle thousands of vehicles?**
A: Each vehicle has its own lock, so updates are independent and parallel. The current design supports thousands of vehicles on a single node. For horizontal scaling, you'd use Redis Streams instead of SQLite.

**Q: Can we see historical data?**
A: Yes - telemetry_events table has every packet ever received. You can query it like: `sqlite3 motorq.db "SELECT * FROM telemetry_events WHERE vehicle_id='vehicle-001' ORDER BY event_time DESC LIMIT 10"`

**Q: What's the difference between this and just a database?**
A: Database = "what happened" (historical). This system = "what's happening right now" (real-time). It evaluates rules against live state and triggers alerts instantly.

**Q: How is batching implemented?**
A: Instead of writing each packet to the database immediately, we queue writes and flush them every 100 packets or every 1 second. This improves throughput from ~50 writes/sec to ~500 writes/sec.

---

## TROUBLESHOOTING

### Queue not draining?
- Check server logs for errors
- Verify processor is running: `curl http://localhost:8000/health | Select-String processor_running`
- Wait longer - packets need 5+ seconds before processing

### Database locked?
```bash
rm motorq.db
# Restart server
```

### Server won't start?
- Check port 8000 is not in use
- Check for syntax errors in code

### All packets returning 503?
- Queue is full. Check queue size: `curl http://localhost:8000/telemetry/queue/size`
- System is overloaded. Wait for processing to catch up.