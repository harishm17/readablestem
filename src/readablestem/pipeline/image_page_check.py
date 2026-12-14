"""Image pages: the picture of a region of a page picture (`cut`).

A block's box, grown by a margin and padded to a minimum height, cut out of the picture the
page was read from: the crop the omission recovery reads again (`image_page.recover_omissions`).
(The second reading of lines that hold maths, which this module once held, was measured not to
improve accuracy and was removed in wave 18: docs/eval-handwriting.md.)
"""

from __future__ import annotations

import io
import logging

log = logging.getLogger(__name__)

# A cut-out is the block's box grown by this many pixels on each side (the ink trimming of
# `image_page.Ink.region` has already happened), and never smaller than this many pixels tall.
CROP_MARGIN_PX = 14
MIN_CROP_HEIGHT_PX = 48


def cut(png: bytes, box: tuple[int, int, int, int], margin: int = CROP_MARGIN_PX) -> bytes | None:
    """The picture of `box` (pixels of the page picture `png`) with a margin of `margin`
    pixels, as PNG; None when it cannot be made."""
    from PIL import Image

    from readablestem.core.images import open_within_budget

    try:
        with open_within_budget(png) as image:
            image = image.convert("RGB")
            x0, y0, x1, y1 = box
            region = (
                max(0, x0 - margin),
                max(0, y0 - margin),
                min(image.width, x1 + margin),
                min(image.height, y1 + margin),
            )
            if region[2] - region[0] < 2 or region[3] - region[1] < 2:
                return None
            piece = image.crop(region)
            if piece.height < MIN_CROP_HEIGHT_PX:  # a very thin line: pad it with paper
                padded = Image.new("RGB", (piece.width, MIN_CROP_HEIGHT_PX), (255, 255, 255))
                padded.paste(piece, (0, (MIN_CROP_HEIGHT_PX - piece.height) // 2))
                piece = padded
            out = io.BytesIO()
            piece.save(out, format="PNG")
            return out.getvalue()
    except Exception as exc:  # a picture that cannot be cut only costs the check
        log.warning("image page crop failed: %s", type(exc).__name__)
        return None
