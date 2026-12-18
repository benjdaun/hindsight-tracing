"""The same dummy application runs in three roles. No agent RPCs here."""

import asyncio
import gc
import os
import time
from contextlib import asynccontextmanager, nullcontext

import aiohttp
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from hindsight import Client, Pool
from hindsight.detectors import TriggerSet
from hindsight.direct import HTTPRecorder
from hindsight.otel import HindsightPropagator, HindsightSampler, HindsightSpanProcessor
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import SpanKind, StatusCode

ROLE = os.environ["SERVICE_NAME"]
NEXT = os.getenv("DOWNSTREAM")
ENABLED = os.getenv("TRACING", "1") == "1"
HEAD = float(os.getenv("HEAD_RATE", "0"))
SLOW_MS = int(os.getenv("SLOW_MS", "150"))
SCENARIOS = {
    "normal",
    "error",
    "slow",
    "manual",
    "after",
    "fanout",
    "queue",
    "head",
    "raw",
    "remember",
}
client = Client(Pool(os.getenv("POOL_PATH", "/run/hindsight/pool")))
propagator = HindsightPropagator(client)
queue = TriggerSet(client, lambda blocked: blocked, "queue", previous=3)
processor = HindsightSpanProcessor(client, slow_ms=SLOW_MS)
direct = (
    HTTPRecorder(client, HEAD, SLOW_MS)
    if ENABLED and os.getenv("RECORDER") == "direct"
    else None
)
if ENABLED and not direct:
    provider = TracerProvider(
        resource=Resource.create({"service.name": ROLE}),
        sampler=HindsightSampler(ParentBased(TraceIdRatioBased(HEAD))),
    )
    provider.add_span_processor(processor)
    trace.set_tracer_provider(provider)
tracer = trace.get_tracer("checkout")


pauses = [
    {"collections": 0, "total_ns": 0, "max_ns": 0, "over_1ms": 0} for _ in range(3)
]
gc_start = 0


def observe_gc(phase, info):
    global gc_start
    if phase == "start":
        gc_start = time.perf_counter_ns()
    else:
        elapsed = time.perf_counter_ns() - gc_start
        row = pauses[info["generation"]]
        row["collections"] += 1
        row["total_ns"] += elapsed
        row["max_ns"] = max(row["max_ns"], elapsed)
        row["over_1ms"] += int(elapsed > 1000000)


@asynccontextmanager
async def lifespan(app):
    if os.getenv("GC_TUNE") == "1":
        gc.collect()
        gc.freeze()
        gc.set_threshold(10000, 10, 10)
    gc.callbacks.append(observe_gc)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
        app.state.http = session
        try:
            yield
        finally:
            gc.callbacks.remove(observe_gc)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


completed = dict.fromkeys(SCENARIOS, 0)


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics():
    return "# TYPE hindsight_requests_total counter\n" + "".join(
        f'hindsight_requests_total{{scenario="{scenario}"}} {count}\n'
        for scenario, count in completed.items()
    )


@app.get("/healthz")
async def health():
    identity = client.pool.identity
    return {
        "role": ROLE,
        "gc": pauses,
        "tracing": ENABLED,
        "recorder": "direct" if direct else "otel",
        "head": HEAD,
        "agent": identity.hex() if identity else None,
        "unavailable": client.pool.unavailable,
        "failures": processor.failures,
    }


async def call(scenario, delay, tid, parent):
    headers = {}
    if direct:
        span = parent.child()
    elif ENABLED:
        span = tracer.start_as_current_span("call dependency", kind=SpanKind.CLIENT)
    else:
        span = nullcontext()
    with span:
        if direct:
            span.inject(headers)
        elif ENABLED:
            propagator.inject(headers)
        url = f"{NEXT}/demo/{scenario}?delay={delay}"
        async with app.state.http.get(url, headers=headers) as response:
            response.raise_for_status()
            result = await response.json()
            if ENABLED:
                propagator.receive(response.headers, tid)
            return result["result"]


async def checkout(scenario, delay, tid, span):
    if ROLE == "gateway":
        if scenario == "manual":
            client.trigger("manual")
        if scenario in ("remember", "queue"):
            queue.sample(tid, scenario == "queue")
        if scenario == "fanout":
            result = await asyncio.gather(
                call("normal", delay, tid, span), call("normal", delay, tid, span)
            )
            client.trigger("fanout")
            return result
    if NEXT:
        result = await call(scenario, delay, tid, span)
        if ROLE == "gateway" and scenario == "after":
            client.trigger("after")
        return result

    # Simulate a remote stock lookup. The load driver sets delay=0 for stress.
    if scenario == "slow":
        await asyncio.sleep((SLOW_MS + 50) / 1000)
    elif delay:
        await asyncio.sleep(delay / 1000)
    if scenario == "error":
        try:
            raise LookupError("stock lookup failed")
        except LookupError as exc:
            if span:
                span.record_exception(exc)
                span.set_status(StatusCode.ERROR, "inventory fallback")
            # Business recovery. Only this span knows about the exception.
            return "fallback"
    if scenario == "raw" and span:
        client.tracepoint(
            b"inventory snapshot",
            span.id if direct else span.get_span_context().span_id.to_bytes(8),
        )
        client.trigger("raw")
    return "available"


@app.get("/demo/{scenario}")
async def demo(scenario: str, request: Request, delay: int = 10):
    if scenario not in SCENARIOS or not 0 <= delay <= 1000:
        raise HTTPException(400, "invalid scenario or delay")
    if not ENABLED:
        result = await checkout(scenario, delay, b"", None)
        return JSONResponse({"trace_id": "0" * 32, "result": result})

    # Never accept internal routing hints from the public demo ingress.
    incoming = None
    if ROLE != "gateway":
        incoming = request.headers
    elif scenario == "head":
        incoming = {"traceparent": f"00-{os.urandom(16).hex()}-0000000000000001-01"}
    if direct:
        server = direct.server(ROLE, incoming, {"demo.scenario": scenario})
    else:
        server = tracer.start_as_current_span(
            ROLE,
            context=propagator.extract(incoming) if incoming else None,
            kind=SpanKind.SERVER,
            attributes={"demo.scenario": scenario},
        )
    with server as span:
        tid = span.trace_id if direct else span.get_span_context().trace_id.to_bytes(16)
        with client.trace(tid):
            result = await checkout(scenario, delay, tid, span)
            completed[scenario] += 1
            headers = {}
            if ROLE != "gateway":
                propagator.inject_hints(headers)
            return JSONResponse(
                {"trace_id": tid.hex(), "result": result}, headers=headers
            )


@app.post("/collect/{trace_id}")
async def collect(trace_id: str):
    if ROLE != "gateway" or not ENABLED:
        raise HTTPException(404)
    try:
        tid = bytes.fromhex(trace_id)
        if len(tid) != 16:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "invalid trace ID") from None
    return {"published": client.trigger("manual", tid)}


@app.post("/micro")
async def micro(count: int = 1024):
    if not 1 <= count <= 100000:
        raise HTTPException(400)
    payload = b"x" * 32
    with client.trace():
        start = time.perf_counter_ns()
        successes = sum(client.tracepoint(payload) for _ in range(count))
        client.flush()
        elapsed = time.perf_counter_ns() - start
    return {"count": count, "successes": successes, "mean_ns": elapsed / count}
