import struct

from hindsight.pool import RAW, Pool


def mapping(path, generation):
    data = bytearray(4096 + 2 * (132 + 128))
    struct.pack_into("<8sII32s", data, 0, b"HIND0001", 2, 128, generation * 32)
    struct.pack_into("<Q", data, 128, 2)
    struct.pack_into("<II", data, 4096, 0, 1)
    path.write_bytes(data)


def test_reconnect(tmp_path):
    path = tmp_path / "pool"
    pool = Pool(path)
    assert not pool.publish(bytes(16), RAW, b"missing")
    mapping(path, b"a")
    pool.refresh()
    assert pool.identity == b"a" * 32
    assert pool.publish(bytes(16), RAW, b"x" * 256)
    assert not pool.publish(bytes(16), RAW, b"full")
    replacement = tmp_path / "new"
    mapping(replacement, b"b")
    replacement.replace(path)
    pool.refresh()
    assert pool.identity == b"b" * 32
    assert pool.publish(bytes(16), RAW, b"new")


def test_descriptor_exhaustion(tmp_path):
    path = tmp_path / "pool"
    mapping(path, b"x")
    p = Pool(path)
    assert all(p.publish(bytes(16), 3) for _ in range(4))
    assert not p.publish(bytes(16), 3)


def test_packed_writes_and_control_reservation(tmp_path):
    from hindsight import Client

    path = tmp_path / "pool"
    mapping(path, b"x")
    p = Pool(path)
    m = p.mapping()
    c = Client(p)
    with c.trace(b"a" * 16):
        for _ in range(4):
            assert c.tracepoint(b"0123456789", b"p" * 8)
        assert struct.unpack_from("<Q", m, 256)[0] == 0
        for _ in range(3):
            assert p.publish(b"b" * 16, 3)
        assert not p.publish(b"b" * 16, 3)
    assert struct.unpack_from("<Q", m, 256)[0] == 4
    assert struct.unpack_from("<Q", m, 384)[0] == 0
    offset = 4096 + 8 + 64 * 3
    assert m[offset + 16] == 5 and struct.unpack_from("<I", m, offset + 20)[0] == 120
    start = 4096 + 8 + 64 * 4
    assert m[start + 12 : start + 30] == b"p" * 8 + b"0123456789"
