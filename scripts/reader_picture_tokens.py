"""Measure what a picture costs in input tokens, with the free token counter (not run by S0).

    ANTHROPIC_API_KEY=... .venv/bin/python scripts/reader_picture_tokens.py [--model M]

For about ten sizes of neutral synthetic pictures (plain shapes and printed placeholder
text, drawn here: no census page, no corpus page, nothing of anyone's), this asks
`messages.count_tokens` what a message with the picture costs, subtracts what the same
message costs without it, and prints for each size

    width x height | counted tokens | width * height / 750 | ceil(w/28) * ceil(h/28)

so the two rules can be compared with what the API says (`models/pricing.py` holds the first,
`pipeline/page_reader.fit_picture` the second). For a size over the limits it also sends the
picture with `transformations: {oversized_image: "error"}` and prints the provider's answer
to that (its status and message: the message names the image's size and the largest that fits,
which `models.anthropic_client.named_picture_size` reads). The counter is free, and a refusal
is not billed. Needs a key in the environment; the main session runs this, not the builder.
"""

from __future__ import annotations

import argparse
import base64
import io
import math
import random

import anthropic
from PIL import Image, ImageDraw, ImageFont

SIZES = [
    (224, 224),
    (700, 500),
    (1000, 1000),
    (1275, 1650),
    (1400, 2000),
    (1700, 2200),
    (2000, 2000),
    (2576, 1400),
    (2576, 1800),
    (1200, 3000),
]
WORDS = [
    "lorem",
    "ipsum",
    "dolor",
    "sit",
    "amet",
    "consectetur",
    "adipiscing",
    "elit",
    "sed",
    "do",
    "eiusmod",
    "tempor",
    "incididunt",
    "ut",
    "labore",
    "et",
    "dolore",
    "magna",
    "aliqua",
]


def picture(width: int, height: int, seed: int) -> bytes:
    """A white picture with a few outlined shapes and rows of placeholder words."""
    rng = random.Random(seed)
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=max(10, width // 60))
    for _ in range(6):
        x0, y0 = rng.randrange(0, width * 3 // 4), rng.randrange(0, height * 3 // 4)
        x1, y1 = x0 + rng.randrange(20, width // 4), y0 + rng.randrange(20, height // 4)
        if rng.random() < 0.5:
            draw.rectangle((x0, y0, x1, y1), outline="black", width=3)
        else:
            draw.ellipse((x0, y0, x1, y1), outline="black", width=3)
    step = max(14, width // 50)
    for row in range(step, height - step, step * 2):
        text = " ".join(rng.choice(WORDS) for _ in range(max(4, width // (step * 4))))
        draw.text((step, row), text, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def block(png: bytes, *, strict: bool = False) -> dict:
    out: dict = {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.standard_b64encode(png).decode("ascii"),
        },
    }
    if strict:
        out["transformations"] = {"oversized_image": "error"}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--model", default="claude-sonnet-5-5")
    args = ap.parse_args()
    client = anthropic.Anthropic(max_retries=0)

    def counted(content: list[dict]) -> int:
        reply = client.messages.count_tokens(
            model=args.model, messages=[{"role": "user", "content": content}]
        )
        return reply.input_tokens

    text = {"type": "text", "text": "The whole page:"}
    base = counted([text])
    print(f"model {args.model}; message without a picture: {base} tokens")
    print(
        f"{'size':>11} | {'counted':>7} | {'w*h/750':>7} | {'cells 28':>8} | oversized_image=error"
    )
    for seed, (w, h) in enumerate(SIZES):
        png = picture(w, h, seed)
        tokens = counted([text, block(png)]) - base
        cells = math.ceil(w / 28) * math.ceil(h / 28)
        strict = "accepted"
        try:
            counted([text, block(png, strict=True)])
        except anthropic.APIStatusError as exc:
            strict = f"{exc.status_code}: {getattr(exc, 'message', '')}"
        print(f"{w:>5}x{h:<5} | {tokens:>7} | {w * h / 750:>7.0f} | {cells:>8} | {strict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
