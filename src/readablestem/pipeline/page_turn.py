"""Scanned pages that lie on their side or upside down are turned upright before they are read.

A page of text saved sideways says so itself (`page_type.sideways_turn`). A scan has no text that
can: a model is shown small pictures of the scanned pages, a few to a request, and says for each
which edge the tops of the letters point to. A page that is not upright gets the /Rotate that makes
it so, in a copy of the PDF that differs in nothing else, and everything after works on that copy:
the reader's picture and boxes, the cut figures, the review's page pictures. The conversion hands
the copy back (`ConversionOutput.turned_pdf`), and the web app stores it in place of the upload, so
that whoever opens the document later sees the page the reader saw.

A page the model is unsure of, or that has no usable answer (a refusal, an outage, a budget that is
used up), stays as it lies, and nobody is told: that is how every scan was read before this step.

Tried on 62 scanned pages, half of them turned on purpose: 61 right, for 0.14 cents a page
(docs/page-reader.md, "Which way up a scan lies").
"""

from __future__ import annotations

import io
import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Final, Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict

from readablestem.config import ConfigError, Settings
from readablestem.core import structure_move
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import ModelCall
from readablestem.models.base import VisionClient, VisionRequest
from readablestem.models.pricing import UnknownModelError
from readablestem.models.prompts import load_prompt
from readablestem.pipeline.pdf_pages import access

log = logging.getLogger(__name__)

STEP: Final = "page_turn"
PROMPT_VERSION = load_prompt(STEP).version
EFFORT = "low"
PAGES_PER_REQUEST = 12
MAX_SIDE_PX = 500
DPI = 100  # a letter page is 1,100 px high at this, shrunk to `MAX_SIDE_PX`
# With the allowance for thinking (`pricing.output_token_limit`), the 4,000 tokens it was tried
# with: 21 pages took 2,600, nearly all of them thinking.
MAX_OUTPUT_TOKENS = 2000

# How far to turn a page clockwise when the tops of its letters point to that edge.
_CORRECTION = {"right": 270, "bottom": 180, "left": 90}


class PictureTop(BaseModel):
    """The edge of one picture that the tops of its letters point to."""

    model_config = ConfigDict(strict=True, extra="forbid")

    picture: int  # its number in the request, from 1
    top: Literal["top", "right", "bottom", "left", "unsure"]


class PageTurnOutput(BaseModel):
    """Structured output of the step (strict: no coercion, no extra keys)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    pages: list[PictureTop]


def upright(
    client: VisionClient,
    settings: Settings,
    pdf_bytes: bytes,
    pages: Sequence[int],
    *,
    concurrency: int,
) -> tuple[bytes | None, list[ModelCall]]:
    """`pdf_bytes` with those of `pages` (0-based) that lie on their side or upside down turned
    upright, or None when every page stays as it is, and the requests made. No page, no request.
    `ConfigError` and `UnknownModelError` propagate, as from every step."""
    asked: list[tuple[list[int], VisionRequest]] = []
    for start in range(0, len(pages), PAGES_PER_REQUEST):
        numbers, pictures = [], []
        for number in pages[start : start + PAGES_PER_REQUEST]:
            try:  # (on this thread: MuPDF is not thread-safe)
                pictures.append(_picture(pdf_bytes, number))
            except Exception as exc:  # the page stays as it is
                log.warning("a page to turn could not be drawn: %s", type(exc).__name__)
            else:
                numbers.append(number)
        if numbers:
            asked.append((numbers, _request(settings, pictures)))
    if not asked:
        return None, []

    def ask(request: VisionRequest) -> tuple[PageTurnOutput | None, ModelCall | None]:
        try:
            return client.run(request, PageTurnOutput)
        except BudgetExceeded:
            return None, None  # nothing was sent
        except (ConfigError, UnknownModelError):
            raise
        except Exception as exc:
            log.warning("page turn failed: %s", type(exc).__name__)
            return None, None

    with ThreadPoolExecutor(max(1, concurrency), thread_name_prefix="pageturn") as pool:
        answers = list(pool.map(ask, [request for _, request in asked]))
    turns: dict[int, int] = {}
    for (numbers, _), (answer, _) in zip(asked, answers, strict=True):
        if answer is not None:
            turns.update(_turns(numbers, answer))
    calls = [call for _, call in answers if call is not None]
    if not turns:
        return None, calls
    try:
        return _turned(pdf_bytes, turns), calls
    except Exception as exc:  # the file cannot be written again: its pages stay as they are
        log.warning("the turned pages could not be written: %s", type(exc).__name__)
        return None, calls


def _picture(pdf_bytes: bytes, page: int) -> bytes:
    def small(image: Image.Image) -> Image.Image:
        image.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX), Image.Resampling.LANCZOS)
        return image

    out = io.BytesIO()
    access.render_page_at(pdf_bytes, page, dpi=DPI, shrink=small).save(out, "PNG")
    return out.getvalue()


def _request(settings: Settings, pictures: list[bytes]) -> VisionRequest:
    prompt = load_prompt(STEP)
    return VisionRequest(
        step=STEP,
        model=settings.model_for(STEP),
        prompt_version=prompt.version,
        instructions=prompt.text,
        images=pictures,
        number_pictures=True,
        max_output_tokens=MAX_OUTPUT_TOKENS,
        effort=EFFORT,
    )


def _turns(numbers: list[int], answer: PageTurnOutput) -> dict[int, int]:
    """How far to turn each page the answer says lies wrong. A picture named twice, with two
    answers, has none."""
    said: dict[int, set[str]] = {}
    for item in answer.pages:
        said.setdefault(item.picture, set()).add(item.top)
    return {
        number: _CORRECTION[top]
        for picture, number in enumerate(numbers, 1)
        if len(tops := said.get(picture, set())) == 1 and (top := min(tops)) in _CORRECTION
    }


def _turned(pdf_bytes: bytes, turns: dict[int, int]) -> bytes:
    """The PDF with each page of `turns` turned clockwise by so much more than it is shown now,
    and nothing else changed."""
    shown = {page: access.page_rotation(pdf_bytes, page) for page in turns}
    access.release(pdf_bytes)  # nothing reads the file as it was again
    doc = structure_move.open_for_pages(pdf_bytes)
    try:
        for page, more in turns.items():
            doc.xref_set_key(doc.page_xref(page), "Rotate", str((shown[page] + more) % 360))
        try:
            written = doc.tobytes(**structure_move.WRITE)
        except Exception:  # an object the file has no place for (`structure_move`)
            written = doc.tobytes(**structure_move.UNPACKED)
    finally:
        doc.close()
    return access.runnable(written)
