# Owner response size and final disclosure

Khipu's default owner JSON response retains the route's original value through the final permission check. Successful typed responses serialize once and do not join middleware chunks, reparse JSON, or rebuild an unchanged body. Routing-decision IDs are deduplicated in one bounded traversal. Internally carried graph dependency IDs supplement the projected body; an earlier permission result is never substituted for a final check.

Immediately before sending response headers/body, Khipu asks Oída for current routing disclosure in batches of at most 100 IDs. A denied or unavailable authority produces 423 and no retained private body. Monitoring instead returns its existing conservative operational-status projection when evidence cannot be disclosed. Monitoring's route-level selection can still ask authority before the final check; this phase does not remove that separate evidence-selection responsibility.

Explicit JSON and streaming JSON responses use a fallback: collect into one size-limited bytearray, parse once, enforce final authority, and only then send bytes. Crossing the aggregate limit closes the producer and returns 413 without streaming a private prefix. Malformed JSON is rejected. This fallback still buffers one full admitted response; it is not a general private streaming protocol.

| Successful owner JSON response | Aggregate bytes |
| --- | --- |
| History execution page | 1 MiB |
| Monitoring state | 16 MiB |
| Other owner JSON, including frozen History snapshots | 32 MiB |

Routing traversal admits at most 500,000 nodes, depth 64, and 2,000 unique decision IDs of at most 200 characters. Oversized or malformed dependencies fail closed. These limits bound aggregate work, including repeated objects, without caching grants across requests. No time-of-check mechanism can promise that permission remains unchanged after bytes leave the process; the claim is a fresh check at this response boundary.

Error responses preserve their route's safe error policy. HEAD exposes no body. Binary media/download routes retain their separately implemented source, permission, size and integrity policies; the JSON response mechanism does not exempt them from those route checks. Owner responses continue to carry `Cache-Control: no-store` and the existing browser security headers.
