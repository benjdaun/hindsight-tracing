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
