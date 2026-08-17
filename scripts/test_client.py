"""Simple client to test the telemetry endpoint."""

import httpx
import time
from datetime import datetime, timezone
import random


BASE_URL = "http://localhost:8000"


def send_telemetry(vehicle_id: str, speed: float):
    """Send a single telemetry packet."""
    response = httpx.post(
        f"{BASE_URL}/telemetry",
        json={
            "vehicle_id": vehicle_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": {
                "speed": speed,
                "engine_temp": 85 + random.random() * 10,
                "latitude": 37.7749 + random.uniform(-0.1, 0.1),
                "longitude": -122.4194 + random.uniform(-0.1, 0.1),
            },
        },
    )
    return response


def main():
    """Send some test telemetry."""
    print("MotorQ Telemetry Test Client")
    print("-" * 40)

    # Check health
    response = httpx.get(f"{BASE_URL}/health")
    print(f"Health: {response.json()}")

    # Send a few packets
    print("\nSending telemetry packets...")
    for i in range(5):
        speed = 60 + random.uniform(-10, 20)
        response = send_telemetry(f"vehicle-{random.randint(1, 3)}", speed)
        print(f"  Packet {i + 1}: {response.json()}")

    # Check queue
    response = httpx.get(f"{BASE_URL}/telemetry/queue/size")
    print(f"\nQueue size: {response.json()['size']}")

    # Peek next
    response = httpx.get(f"{BASE_URL}/telemetry/queue/peek")
    print(f"Next packet: {response.json()}")


if __name__ == "__main__":
    main()