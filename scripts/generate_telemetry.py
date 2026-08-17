"""Generate high-volume telemetry for load testing."""

import httpx
import time
import random
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed


BASE_URL = "http://localhost:8000"
NUM_VEHICLES = 100
BATCH_SIZE = 1000


def send_batch(vehicle_ids: list[str]) -> dict:
    """Send a batch of telemetry packets."""
    start = time.time()
    success = 0
    failed = 0

    client = httpx.Client(timeout=30.0)
    for _ in range(BATCH_SIZE):
        vehicle_id = random.choice(vehicle_ids)
        try:
            response = client.post(
                f"{BASE_URL}/telemetry",
                json={
                    "vehicle_id": vehicle_id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": {
                        "speed": random.uniform(50, 120),
                        "engine_temp": random.uniform(80, 100),
                        "fuel_level": random.uniform(0.2, 0.9),
                    },
                },
            )
            if response.status_code == 202:
                success += 1
            else:
                failed += 1
        except Exception:
            failed += 1

    elapsed = time.time() - start
    return {"success": success, "failed": failed, "elapsed": elapsed}


def main():
    """Generate telemetry load."""
    print("MotorQ Telemetry Load Generator")
    print("-" * 40)
    print(f"Target: {NUM_VEHICLES} vehicles, {BATCH_SIZE} packets per batch")

    vehicle_ids = [f"vehicle-{i:04d}" for i in range(NUM_VEHICLES)]

    # Warm up
    print("\nWarming up...")
    send_batch(vehicle_ids[:10])

    # Generate load
    print("\nGenerating load...")
    start = time.time()

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(send_batch, vehicle_ids) for _ in range(5)]

        total_success = 0
        total_failed = 0
        for future in as_completed(futures):
            result = future.result()
            total_success += result["success"]
            total_failed += result["failed"]
            rate = result["success"] / result["elapsed"]
            print(f"  Batch: {result['success']} ok, {result['failed']} failed, {rate:.0f} pkt/s")

    total_elapsed = time.time() - start
    total_packets = total_success + total_failed

    print("\n" + "-" * 40)
    print(f"Total: {total_success} sent, {total_failed} failed")
    print(f"Rate: {total_packets / total_elapsed:.0f} packets/second")
    print(f"Total time: {total_elapsed:.1f}s")

    # Check final queue state
    response = httpx.get(f"{BASE_URL}/health")
    print(f"\nServer health: {response.json()}")


if __name__ == "__main__":
    main()