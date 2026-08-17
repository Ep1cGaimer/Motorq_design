    Issues:
1. Packet ordering, implement queue (heap) based.
2. Telemetry data validation, was thinking checksum
3. Multiple vehicle mandling, async operations + multiple process.
4. Implement log based writing, for server failures.
5. Design overall db schema. (should i prefer using NoSQL or SQL, unsure still)
6. Should probably keep the map design cause of the heap that ive used.
7. do i have to also create the thing giving telemetry data or just the rule engine..?
8. what stack should i use? -> ik python + fastapi, but is that good enough here, am i assuming that im using REST..?