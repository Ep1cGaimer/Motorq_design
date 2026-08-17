@echo off
REM MotorQ Telemetry Rule Engine - Demo Script
REM Run this in cmd.exe after starting the server

setlocal EnableExtensions

echo ================================================
echo MotorQ Demo Script
echo ================================================
echo.

REM Set up variables
set "SCRIPT_DIR=%~dp0"
set "PROJECT_DIR=%~dp0.."
set "BASE_URL=http://127.0.0.1:8000"
set "VEHICLE_ID=video-cmd-vehicle"
set "RULE_ID=video-cmd-speed-rule"
set "RULE_FILE=%SCRIPT_DIR%rule.json"

REM Create rule.json file (needed because >= contains > which CMD treats as redirection)
echo Creating rule.json...
(
echo {"vehicle_id":"video-cmd-vehicle","rule_id":"video-cmd-speed-rule","name":"CMD demo speed rule","expression":{">=":[{"var":"speed"},80]},"required_fields":["speed"],"cooldown_seconds":60,"priority":10}
) > "%RULE_FILE%"

echo.
echo ================================================
echo Step 1: Health and Readiness
echo ================================================
echo.
curl.exe -sS "%BASE_URL%/health"
echo.
curl.exe -sS "%BASE_URL%/ready"
echo.

echo ================================================
echo Step 2: Register Vehicle and Rule
echo ================================================
echo.
echo Registering vehicle...
curl.exe -sS -X POST "%BASE_URL%/vehicles" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"field_ttls\":{\"speed\":60},\"window_config\":{}}"
echo.
echo.
echo Registering rule...
curl.exe -sS -X POST "%BASE_URL%/rules" -H "Content-Type: application/json" --data-binary "@%RULE_FILE%"
echo.
echo.
echo Listing vehicles...
curl.exe -sS "%BASE_URL%/vehicles"
echo.
echo.
echo Listing rules...
curl.exe -sS "%BASE_URL%/rules?vehicle_id=%VEHICLE_ID%"
echo.

echo ================================================
echo Step 3: Send Telemetry (with timestamp)
echo ================================================
echo.
echo Generating timestamp...
for /f "delims=" %%T in ('%PROJECT_DIR%\.venv\Scripts\python.exe -c "from datetime import datetime, timezone, timedelta; print((datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat())"') do set "EVENT_TS=%%T"
if not defined EVENT_TS (
    echo ERROR: Could not generate a telemetry timestamp.
    exit /b 1
)

echo Timestamp: %EVENT_TS%
echo.
echo Sending telemetry packet...
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS%\",\"event_id\":\"video-cmd-event-001\",\"payload\":{\"speed\":85}}"
echo.
echo.
echo Checking queue size...
curl.exe -sS "%BASE_URL%/telemetry/queue/size"
echo.
echo.
echo Peeking queue...
curl.exe -sS "%BASE_URL%/telemetry/queue/peek"
echo.

echo ================================================
echo Step 4: Wait for Processing
echo ================================================
echo.
echo Waiting 7 seconds for offset processing...
powershell.exe -NoProfile -Command "Start-Sleep -Seconds 7"

echo.
echo Checking queue metrics...
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
echo.
echo.
echo Getting vehicle state...
curl.exe -sS "%BASE_URL%/state/%VEHICLE_ID%"
echo.
echo.
echo Getting alerts...
curl.exe -sS "%BASE_URL%/alerts?vehicle_id=%VEHICLE_ID%"
echo.

echo ================================================
echo Step 5: Duplicate Suppression Demo
echo ================================================
echo.
echo Generating new timestamp...
for /f "delims=" %%T in ('%PROJECT_DIR%\.venv\Scripts\python.exe -c "from datetime import datetime, timezone, timedelta; print((datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat())"') do set "EVENT_TS2=%%T"
if not defined EVENT_TS2 (
    echo ERROR: Could not generate a telemetry timestamp.
    exit /b 1
)

echo Sending duplicate packet (same event_id: video-cmd-event-001)...
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS2%\",\"event_id\":\"video-cmd-event-001\",\"payload\":{\"speed\":85}}"
echo.
echo.
echo Check alerts - should still be 1...
curl.exe -sS "%BASE_URL%/alerts?vehicle_id=%VEHICLE_ID%"
echo.

echo ================================================
echo Step 6: Field Merging Demo
echo ================================================
echo.
echo Generating ordered timestamps...
for /f "delims=" %%T in ('%PROJECT_DIR%\.venv\Scripts\python.exe -c "from datetime import datetime, timezone, timedelta; print((datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat())"') do set "EVENT_TS3=%%T"
for /f "delims=" %%T in ('%PROJECT_DIR%\.venv\Scripts\python.exe -c "from datetime import datetime, timezone, timedelta; print((datetime.now(timezone.utc) - timedelta(seconds=9)).isoformat())"') do set "EVENT_TS4=%%T"
for /f "delims=" %%T in ('%PROJECT_DIR%\.venv\Scripts\python.exe -c "from datetime import datetime, timezone, timedelta; print((datetime.now(timezone.utc) - timedelta(seconds=8)).isoformat())"') do set "EVENT_TS5=%%T"
if not defined EVENT_TS3 (
    echo ERROR: Could not generate a telemetry timestamp.
    exit /b 1
)
if not defined EVENT_TS4 (
    echo ERROR: Could not generate a telemetry timestamp.
    exit /b 1
)
if not defined EVENT_TS5 (
    echo ERROR: Could not generate telemetry timestamps.
    exit /b 1
)

echo Sending 3 packets to demonstrate field merging...
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS3%\",\"event_id\":\"video-cmd-merge-001\",\"payload\":{\"speed\":80}}"
echo.
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS4%\",\"event_id\":\"video-cmd-merge-002\",\"payload\":{\"engine_temp\":90}}"
echo.
curl.exe -sS -X POST "%BASE_URL%/telemetry" -H "Content-Type: application/json" --data-raw "{\"vehicle_id\":\"%VEHICLE_ID%\",\"timestamp\":\"%EVENT_TS5%\",\"event_id\":\"video-cmd-merge-003\",\"payload\":{\"speed\":81}}"
echo.
echo.
echo Waiting for processing...
powershell.exe -NoProfile -Command "Start-Sleep -Seconds 7"
echo.
echo Getting final state (should have speed:81 and engine_temp:90)...
curl.exe -sS "%BASE_URL%/state/%VEHICLE_ID%"
echo.

echo ================================================
echo Step 7: Final Health Check
echo ================================================
echo.
curl.exe -sS "%BASE_URL%/health"
echo.
curl.exe -sS "%BASE_URL%/telemetry/queue/metrics"
echo.

echo ================================================
echo Demo Complete!
echo ================================================
echo.
echo To run the simulator scenarios, run:
echo   .venv\Scripts\python.exe -m simulator.runner --scenario all --speed 4
echo.
echo To run load test, run:
echo   .venv\Scripts\python.exe scripts\generate_telemetry.py
echo.
echo To check database, run:
echo   sqlite3 motorq.db "SELECT COUNT(*) FROM telemetry_events"
echo   sqlite3 motorq.db "SELECT COUNT(*) FROM alerts"
echo.
if /i not "%MOTORQ_NO_PAUSE%"=="1" pause
