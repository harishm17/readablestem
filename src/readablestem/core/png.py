"""PNG files of drawn pictures, for people and for the store.

MuPDF's writer takes 0.2 to 0.8 s for the picture of a noisy page (a photo, a scan with grain):
it looks long for repeats that such a picture does not have. Each row less the row above it,
packed at zlib's quickest level, holds the same pixels in about as many bytes, 2 to 8 times
sooner. A clean page (type, line art) keeps MuPDF's file, which is small and takes under 0.1 s.

The pictures of the page reader's own questions are not written here."""

from __future__ import annotations

import struct
import zlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pymupdf

LARGE_PIXELS = 1_000_000  # under this MuPDF's file is ready soon enough whatever it shows
NOISY = 0.1  # the share of its size a sample of the rows keeps when packed: type keeps less
_SAMPLE = 16  # one row in so many


def png_of(pixmap: pymupdf.Pixmap) -> bytes:
    """`pixmap.tobytes("png")`: the same pixels and resolution, sooner for a noisy picture."""
    plain = pixmap.n == 3 and not pixmap.alpha and pixmap.stride == pixmap.width * 3
    if plain and pixmap.width * pixmap.height >= LARGE_PIXELS and _noisy(pixmap):
        return _quick(pixmap)
    return pixmap.tobytes("png")


def _noisy(pixmap: pymupdf.Pixmap) -> bool:
    samples, stride = pixmap.samples_mv, pixmap.stride
    rows = range(0, pixmap.height, _SAMPLE)
    sample = b"".join(samples[y * stride : (y + 1) * stride] for y in rows)
    return len(zlib.compress(sample, 1)) >= NOISY * len(sample)


def _quick(pixmap: pymupdf.Pixmap) -> bytes:
    import numpy as np

    height, stride = pixmap.height, pixmap.stride
    pixels = np.frombuffer(pixmap.samples_mv, np.uint8).reshape(height, stride)
    rows = np.empty((height, stride + 1), np.uint8)
    rows[:, 0] = 2  # the filter "Up": each byte less the one above it
    rows[0, 1:] = pixels[0]
    np.subtract(pixels[1:], pixels[:-1], out=rows[1:, 1:])
    header = struct.pack(">IIBBBBB", pixmap.width, height, 8, 2, 0, 0, 0)
    # pixels a metre, as MuPDF states it
    across, down = (int(dpi / 0.0254 + 0.5) for dpi in (pixmap.xres, pixmap.yres))
    density = struct.pack(">IIB", across, down, 1)
    chunks = (
        (b"IHDR", header),
        (b"pHYs", density),
        (b"IDAT", zlib.compress(rows, 1)),
        (b"IEND", b""),
    )
    return b"\x89PNG\r\n\x1a\n" + b"".join(_chunk(kind, body) for kind, body in chunks)


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
