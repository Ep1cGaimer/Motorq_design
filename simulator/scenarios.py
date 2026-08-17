"""
Scenario definitions for telemetry simulator.
Each scenario injects a specific edge case.
Rules are defined in the API, not here.
"""

SCENARIOS = {
    "sparse_fields": {
        "name": "sparse fields with staleness",
        "vehicle": "test-vehicle-001",
        "events": [
            # only speed arrives, no engine_temp
            {"offset": 0, "fields": {"speed": 85}},

            # only engine_temp arrives, no speed
            {"offset": 5, "fields": {"engine_temp": 92}},

            # only speed again
            {"offset": 10, "fields": {"speed": 90}},

            # no fields sent - engine_temp has been missing since t=5
            # by t=15, engine_temp is stale (TTL=60s, last seen t=5)
            {"offset": 15, "fields": {}},

            # after staleness window passes, both fields arrive
            # engine_temp recovers, rule should fire if speed > 80 AND temp > 90
            {"offset": 50, "fields": {"speed": 95, "engine_temp": 95}},
        ]
    },

    "out_of_order": {
        "name": "out of order packets",
        "vehicle": "test-vehicle-002",
        "events": [
            # normal order
            {"offset": 0, "fields": {"speed": 85}},
            {"offset": 5, "fields": {"speed": 82}},

            # arrives at server t=2 but vehicle_time is t=3 (past)
            # should be ordered correctly by server_time
            {
                "offset": 0,
                "server_offset": 2,
                "vehicle_offset": -3,
                "fields": {"speed": 78}
            },

            # normal
            {"offset": 10, "fields": {"speed": 88}},
        ]
    },

    "cooldown": {
        "name": "alert cooldown",
        "vehicle": "test-vehicle-003",
        "events": [
            # rule fires (speed > 80), cooldown starts
            {"offset": 0, "fields": {"speed": 85}},

            # within cooldown, should not fire again
            {"offset": 5, "fields": {"speed": 86}},

            # after cooldown expires, should fire again
            {"offset": 12, "fields": {"speed": 87}},
        ]
    },

    "multi_vehicle": {
        "name": "multiple vehicles",
        "vehicles": ["vehicle-A", "vehicle-B"],
        "events": [
            {"offset": 0, "vehicle": "vehicle-A", "fields": {"speed": 85}},
            {"offset": 0, "vehicle": "vehicle-B", "fields": {"speed": 55}},
            {"offset": 5, "vehicle": "vehicle-A", "fields": {"speed": 82}},
            {"offset": 5, "vehicle": "vehicle-B", "fields": {"speed": 58}},
        ]
    },

    "windowed_rule": {
        "name": "windowed average speed",
        "vehicle": "test-vehicle-004",
        "events": [
            # build up window
            {"offset": 0, "fields": {"speed": 75}},
            {"offset": 5, "fields": {"speed": 78}},
            {"offset": 10, "fields": {"speed": 80}},
            {"offset": 15, "fields": {"speed": 82}},

            # now avg of last 5 points should exceed threshold
            {"offset": 20, "fields": {"speed": 85}},
        ]
    },

    "live_ring_buffer": {
        "name": "live ring buffer demo - watch out of order packet reordering",
        "vehicle": "live-window-vehicle",
        "events": [
            # normal sequence
            {"offset": 0, "fields": {"speed": 60}},
            {"offset": 1, "fields": {"speed": 62}},
            {"offset": 2, "fields": {"speed": 64}},

            # OUT OF ORDER: t=4 arrives but claims t=1 vehicle_time (sent late)
            {
                "offset": 2,
                "vehicle_offset": -3,
                "fields": {"speed": 58}
            },

            # normal continues
            {"offset": 3, "fields": {"speed": 66}},
            {"offset": 4, "fields": {"speed": 68}},

            # OUT OF ORDER: t=5 arrives but claims t=2 vehicle_time
            {
                "offset": 4,
                "vehicle_offset": -3,
                "fields": {"speed": 61}
            },

            {"offset": 5, "fields": {"speed": 70}},
            {"offset": 6, "fields": {"speed": 72}},

            # OUT OF ORDER: arrives very late claiming earlier timestamp
            {
                "offset": 5,
                "vehicle_offset": -5,
                "fields": {"speed": 55}
            },

            {"offset": 7, "fields": {"speed": 74}},
            {"offset": 8, "fields": {"speed": 76}},
            {"offset": 9, "fields": {"speed": 78}},
        ]
    },
}