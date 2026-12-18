# Pool ABI v1

A CPython process holds a nonblocking exclusive flock on the mapped inode.
Its GIL and C call serialize producers. Only the Go event loop recycles
slots. Start new worker processes after forking with distinct pool paths.
A new sidecar atomically replaces the pool inode. Old records are ephemeral.

All numbers are unsigned little endian on 64-bit hosts. The 4096-byte header
contains magic HIND0001, u32 slot count N, u32 width W, 16-byte cluster ID
and 16-byte random agent ID. At offsets 64, 128, 192, 256 and 320 are aligned
u64 free read, free write, complete read, complete write and drop counters.
C11 release/acquire operations pair with Go sequentially consistent atomics.
The free ID ring starts at offset 4096 with N u32 entries. The complete ring
follows with 2N descriptors of 64 bytes, then N payload slots of W bytes.

| Offset | Field |
| --- | --- |
| 0 | trace ID, 16 bytes in W3C byte order |
| 16 | kind (1 raw, 2 OTLP, 3 breadcrumb, 4 trigger) |
| 17 | first and last bits (1 and 2) |
| 20 | u32 length, zero consumes no slot |
| 24 | u32 slot index |
| 32 | first fragment only, raw Unix ns, neighbor identity or zero-padded reason |

Trigger payload holds up to 100 related 16-byte IDs. OTLP payload is a
serialized ExportTraceServiceRequest. A producer checks both rings, copies
all fragments, advances the free reader and publishes the complete writer
once. Insufficient space increments drops without publishing partial data.
Only committed records are recoverable. An app crash between the two cursor
stores can strand the reserved IDs until generation replacement. The agent
never recycles a reporter's slots until the reporter returns ownership.

Kind 5 packs raw events from the same active request into a slot. Each
event is u32 payload length, u64 Unix nanoseconds, 8 parent bytes, then
the payload. The producer reserves one complete descriptor per open slot
(counter at offset 384) and releases that reservation at publication.
Flush on rollover, explicit flush, local trigger or request end. Large
events use the fragmented kind 1 path. A crash can lose the final
unpublished slot of each open writer. Keep begin/end paired, preferably
with the Python context manager.

Kind 6 is a serialized OTLP Span emitted by the optional Python HTTP
recorder. The Go exporter supplies the local service and pod resource
and scope. This path avoids constructing a ResourceSpans tree on every
request. The ordinary OTel SpanProcessor continues to use kind 2.
