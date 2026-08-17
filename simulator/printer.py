"""Console output formatting for live simulator results."""


class Printer:
    @staticmethod
    def scenario_header(name: str) -> None:
        print(f"\n{'=' * 72}")
        print(f"SCENARIO: {name}")
        print("=" * 72)

    @staticmethod
    def event(time: float, fields: dict, result: dict, vehicle_time: float | None = None) -> None:
        fields_str = ", ".join(f"{key}={value}" for key, value in fields.items()) or "(empty)"
        status = result.get("processing_status", "queued")
        vehicle_time_str = f" (vehicle_t={vehicle_time:.1f}s)" if vehicle_time is not None else ""
        print(f"  t={time:5.1f}s{vehicle_time_str}  {fields_str}  [{status}]")

        for alert in result.get("new_alerts", []):
            print(
                "           -> ALERT FIRED: "
                f"{alert.get('message', alert.get('rule_id', 'unknown rule'))}"
            )

    @staticmethod
    def scenario_result(vehicle_id: str, observation: dict, label: str | None = None) -> None:
        name = f"{label} ({vehicle_id})" if label else vehicle_id
        state = observation.get("state", {})
        alerts = observation.get("alerts", [])
        print(f"\n  Backend result for {name}:")
        print(f"    state:  {state}")
        print(f"    alerts: {len(alerts)} total for vehicle")
        for alert in alerts:
            print(
                "      - "
                f"{alert.get('rule_id')} | {alert.get('message')} | "
                f"triggered_at={alert.get('triggered_at')}"
            )

    @staticmethod
    def scenario_end() -> None:
        print(f"\n{'=' * 72}\n")
