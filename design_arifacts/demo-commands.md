# Demo Commands - Telemetry Rule Engine

## Pre-Demo Setup

### 1. Start Database (if needed)
```bash
cd C:\Vivek_projects\motorq_design
```

### 2. Start the Server
```bash
cd C:\Vivek_projects\motorq_design
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### 3. Start Simulator (in separate terminal)
```bash
cd C:\Vivek_projects\motorq_design
python -m simulator.runner --speed 10
```

### 4. Open Swagger UI
```
http://localhost:8000/docs
```

---

## During Demo Commands

### Check Queue Status
```bash
curl http://localhost:8000/telemetry/queue/peek
```

### Get Vehicle State
```bash
curl http://localhost:8000/vehicles/sim-b227ec49-test-vehicle-003/state
```

### Get Health Status
```bash
curl http://localhost:8000/health
```

### Query Alerts from Database
```bash
sqlite3 motorq.db "SELECT id, rule_id, vehicle_id, triggered_at FROM alerts LIMIT 10"
```

### Query Telemetry Events from Database
```bash
sqlite3 motorq.db "SELECT id, vehicle_id, event_time, data FROM telemetry_events LIMIT 5"
```

### Query All Tables
```bash
sqlite3 motorq.db ".tables"
sqlite3 motorq.db ".schema alerts"
```

---

## API Endpoints to Show in Swagger UI

### Telemetry Endpoints
```
POST /telemetry                              - Send telemetry data
GET  /telemetry/queue/size                   - Check queue size
GET  /telemetry/queue/peek                   - See next vehicle to process
```

### Vehicle Endpoints
```
POST /vehicles                               - Register a vehicle
GET  /vehicles                               - List all vehicles
GET  /vehicles/{vehicle_id}/state            - Get current state
```

### Rule Endpoints
```
POST /rules                                  - Create a rule
GET  /rules                                  - List all rules
DELETE /rules/{rule_id}                      - Deactivate a rule
```

### System Endpoints
```
GET  /health                                 - Health check
```

---

## Sending Duplicate Packet (Event Deduplication Demo)

Use Swagger UI or curl:

```bash
curl -X POST http://localhost:8000/telemetry \
  -H "Content-Type: application/json" \
  -d '{
    "vehicle_id": "demo-vehicle",
    "timestamp": "2026-08-17T10:30:00Z",
    "payload": {"speed": 85},
    "event_id": "unique-demo-001"
  }'
```

Send the SAME payload with same `event_id` twice. Second should return `"status": "duplicate"`.

---

## Crash Recovery Demo

### Step 1: Run simulator to build state
```bash
python -m simulator.runner --speed 10
```

### Step 2: Stop server
```
Ctrl+C in server terminal
```

### Step 3: Verify state in DB before restart
```bash
sqlite3 motorq.db "SELECT vehicle_id, current_state FROM state_snapshots LIMIT 3"
```

### Step 4: Restart server
```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Step 5: Check state is restored
```bash
curl http://localhost:8000/vehicles/sim-b227ec49-test-vehicle-003/state
```

---

## Simulator Commands

### Basic Run
```bash
python -m simulator.runner
```

### Run with speed multiplier
```bash
python -m simulator.runner --speed 10
```

### Run with custom timeout
```bash
python -m simulator.runner --timeout 60
```

### Run specific scenario
```bash
python -m simulator.runner --scenario basic_telemetry
```

### Show available scenarios
```bash
python -m simulator.runner --help
```

---

## Environment Variables (Optional)

Create `.env` file for custom configuration:

```bash
# Server
MOTORQ_HOST=0.0.0.0
MOTORQ_PORT=8000

# Queue
MOTORQ_MAX_QUEUE_SIZE=100000
MOTORQ_MAX_PROCESSOR_RETRIES=3

# Processing
MOTORQ_PACKET_OFFSET_SECONDS=5.0

# Database
MOTORQ_DATABASE_URL=sqlite+aiosqlite:///./motorq.db

# Security
MOTORQ_API_KEY=your-secret-key-here

# CORS
MOTORQ_CORS_ORIGINS=["http://localhost:3000","https://example.com"]
```

---

## Troubleshooting

### Check if server is running
```bash
curl http://localhost:8000/health
```

### Check if database exists
```bash
ls -la motorq.db
```

### View server logs
```bash
# Server terminal shows logs in real-time
# Look for: "Uvicorn running on http://0.0.0.0:8000"
```

### Reset database (start fresh)
```bash
rm motorq.db
# Restart server - database will be recreated automatically
```

### Check queue size if stuck
```bash
curl http://localhost:8000/telemetry/queue/size
```

---

## Quick Reference Card

| Action | Command |
|--------|---------|
| Start server | `uvicorn app.main:app --reload` |
| Start simulator | `python -m simulator.runner --speed 10` |
| Check health | `curl http://localhost:8000/health` |
| Check queue | `curl http://localhost:8000/telemetry/queue/peek` |
| Get state | `curl http://localhost:8000/vehicles/{id}/state` |
| Query DB | `sqlite3 motorq.db "SELECT * FROM alerts"` |
| Swagger UI | Open http://localhost:8000/docs |