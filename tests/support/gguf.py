"""A tiny model file (GGUF), for tests of "Your own model"."""

from __future__ import annotations

import struct


def _string(value: str) -> bytes:
    data = value.encode()
    return struct.pack("<Q", len(data)) + data


def gguf(architecture: str = "qwen35", name: str | None = "Tiny Model", body: bytes = b"") -> bytes:
    """A minimal GGUF v3 header with string metadata, then ``body``."""
    kvs = [("general.architecture", architecture)]
    if name is not None:
        kvs.append(("general.name", name))
    out = b"GGUF" + struct.pack("<IQQ", 3, 0, len(kvs))
    for key, value in kvs:
        out += _string(key) + struct.pack("<I", 8) + _string(value)
    return out + body
