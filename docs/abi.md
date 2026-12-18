# Local socket protocol

Python and Go share a private directory at `/run/hindsight`. The agent
listens on `pool.sock` (Unix stream) and atomically replaces `pool.id` with
its 16-byte cluster ID and 16-byte random instance ID. Both containers use
UID 10001. Keep the volume private to this pod. There is no authentication
inside this boundary. Deploy client and agent together when changing formats.

Each Python thread opens its own nonblocking stream. Multiple processes
can use the same agent. After fork the child opens its own connection.
Workers check the identity file every 250 ms on use. A reconnect window
can lose records or leave an old breadcrumb. Each send submits one complete
frame. A short send discards the stream so a later record cannot complete
a partial one. A full socket drops the record. Successful send means the
kernel accepted the bytes. There is no application acknowledgement.

All fields use little-endian integers. IDs retain W3C byte order.

| Offset | Field |
| ---: | --- |
| 0 | u32 payload length, maximum 65,536 bytes |
| 4 | 16-byte trace ID |
| 20 | u8 kind |
| 21 | 32 bytes of zero-padded metadata |
| 53 | payload |

| Kind | Metadata | Payload |
| --- | --- | --- |
| 1 raw | u64 Unix ns and 8-byte parent | event bytes |
| 2 OTLP | empty | serialized ExportTraceServiceRequest |
| 3 breadcrumb | neighbor identity | empty |
| 4 trigger | ASCII reason | up to 100 related 16-byte trace IDs |
| 5 packed | empty | repeated u32 length, u64 Unix ns, 8-byte parent, event bytes |
| 6 direct | empty | serialized OTLP Span, enriched in Go |

Asyncio workers can use `with pool.batch_on_loop():` around the lifetime
of their loop. The demo enables this by default (`BATCH=0` disables it).
The worker groups spans and breadcrumbs into writes of up to 16 KiB
until the next event-loop turn. A trigger, raw flush, or context exit
drains earlier frames first. The return value for queued spans and
breadcrumbs means accepted locally. A crash before the callback can
lose queued records. Check the drop counter for failed sends. A short
send conservatively counts all frames in that write as potentially lost.

The raw writer batches up to 2 KiB per request and flushes on rollover,
local trigger, explicit flush or request end. A crash can lose an open batch.
Larger events use kind 1. The full OTel processor publishes each ended span.

Go admits up to 64 streams and queues 256 complete frames. Backpressure
stays in the socket when the queue fills. The agent splits payloads across
private Go slots, reserving space for the whole record before copying.
The event loop owns slot recycling. A reporter borrows immutable slots
until it returns a result. Restarting the agent loses all buffered history.
Check both `hindsight_client_dropped_total` (demo worker) and
`hindsight_dropped_total` (sidecar) when diagnosing missing traces.
