"""Small shared builders for valid synthetic evidence in tests."""

import base64
import struct
import zlib


def png_crop_b64(width: int = 32, height: int = 32) -> str:
    """Return a valid PNG crop with opaque pixels and the requested dimensions."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + b"\x30\x60\x90\xff" * width
    pixels = zlib.compress(row * height)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", pixels)
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode("ascii")
