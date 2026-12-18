import socket
import struct
import tempfile
from pathlib import Path

import pytest
from hindsight import Client
from hindsight.pool import RAW, Pool


@pytest.fixture
def path():
    with tempfile.TemporaryDirectory(dir="/tmp") as d:
        yield Path(d) / "pool"


def listen(path, identity):
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path) + ".sock")
    server.listen()
    server.settimeout(1)
    path.with_suffix(".id").write_bytes(identity * 32)
    return server


def test_reconnect(path):
    pool = Pool(path)
    assert not pool.publish(bytes(16), RAW, b"missing")
    for generation in (b"a", b"b"):
        with listen(path, generation) as server:
            pool.refresh()
            assert pool.identity == generation * 32
            conn, _ = server.accept()
            with conn:
                assert pool.publish(bytes(16), RAW, b"new")
                assert conn.recv(100).endswith(b"new")
        path.with_suffix(".sock").unlink()


def test_backpressure(path):
    with listen(path, b"x") as server:
        p = Pool(path)
        conn, _ = server.accept()
        with conn:
            assert not p.publish(bytes(16), RAW, b"x" * 65537)
            assert not all(p.publish(bytes(16), RAW, b"x" * 2048) for _ in range(2048))
            assert p.unavailable == 2


def test_packed_writes(path):
    with listen(path, b"x") as server:
        c = Client(Pool(path))
        conn, _ = server.accept()
        with conn, c.trace(b"a" * 16):
            for _ in range(4):
                assert c.tracepoint(b"0123456789", b"p" * 8)
            assert c.trigger("check")
            conn.settimeout(1)
            with conn.makefile("rb") as stream:
                frame = stream.read(173)
                assert struct.unpack_from("<I16sB", frame) == (120, b"a" * 16, 5)
                assert frame[65:83] == b"p" * 8 + b"0123456789"
                assert stream.read(53)[20:26] == b"\x04check"


def test_short_send_discards_stream(path):
    class Short:
        def send(self, frame):
            return len(frame) - 1

    p = Pool(path)
    p._sock = Short()
    p._identity = b"x" * 32
    assert not p.publish(b"a" * 16, RAW, b"payload")
    assert p._sock is None


def test_async_batch_and_trigger_order(path):
    import asyncio

    from hindsight.pool import BREADCRUMB, OTLP, TRIGGER

    async def run():
        p = Pool(path)
        frames = []

        class Sink:
            def send(self, data):
                frames.append(bytes(data))
                return len(data)

        p._sock = Sink()
        p._identity = b"x" * 32
        tid = b"a" * 16
        with p.batch_on_loop():
            assert p.publish(tid, BREADCRUMB, extra=b"y" * 32)
            assert p.publish(tid, OTLP, b"abc")
            assert not frames
            await asyncio.sleep(0)
            assert len(frames) == 1 and len(frames[0]) == 109
            assert p.publish(tid, OTLP, b"x")
            assert p.publish(tid, TRIGGER, extra=b"manual")
            assert len(frames) == 2 and frames[1][74] == TRIGGER
            assert p.publish(tid, OTLP, b"end")
        assert len(frames) == 3 and frames[2].endswith(b"end")

    asyncio.run(run())


def test_variable_width_rollover_and_large_event():
    from hindsight.pool import PACKED, Writer

    records = []

    class Sink:
        def publish(self, tid, kind, data, extra=b""):
            records.append((kind, bytes(data)))
            return True

    writer = Writer(Sink(), b"a" * 16)
    assert writer.append(b"a", b"")
    assert writer.append(b"bc", b"")
    assert writer.append(b"d" * 8172, b"")
    assert writer.append(b"e" * 8193, b"")
    assert writer.flush()
    assert [r[0] for r in records] == [PACKED, PACKED, RAW]
    assert len(records[0][1]) == 43 and records[0][1].endswith(b"bc")
    assert len(records[1][1]) == 8192
    assert records[2][1] == b"e" * 8193
