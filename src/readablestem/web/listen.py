"""Listen in the app: the transcript of a converted document (`pipeline.listening`), kept in
memory per job result version and never put in the downloaded or exported files, and what "Hear
this" speaks for one decision."""

from __future__ import annotations

import pickle
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from readablestem.core.types import Element, Fix, Kind
from readablestem.pipeline import listening
from readablestem.pipeline.image_page import READER_READING_CODE
from readablestem.pipeline.listening import (
    KIND_LABELS,
    MAX_TABLE_ROWS,
    Item,
    speakable,
    spoken_words,
)
from readablestem.web.mathml import try_sanitize_mathml
from readablestem.web.page_images import RenderCache

# The last transcripts made, so that opening the page again builds nothing (over a second for a
# long document, which a whole class may open). One is 0.1 to 2 MB. Each leaves the memory `KEEP_S`
# after it was made, and at once when its document is deleted in this process (`forget_job`,
# called by `ops.retention.delete_jobs`).
CACHE_BYTES = 16 * 1024 * 1024
KEEP_S = 10 * 60
CACHE = RenderCache(CACHE_BYTES, keep_s=KEEP_S)


def build_transcript(
    html: str,
    speeches: Mapping[str, str] | None = None,
    *,
    max_rows: int = MAX_TABLE_ROWS,
    picture_url: Callable[[str, str], str] | None = None,
) -> list[Item]:
    """`listening.build_transcript`, with its equations drawn through the app's allowlist."""
    return listening.build_transcript(
        html,
        speeches,
        max_rows=max_rows,
        picture_url=picture_url,
        draw_math=lambda mathml: str(try_sanitize_mathml(mathml) or ""),
    )


# ----------------------------------------------------------------------------- the cache


def forget_job(job_ids: Iterable[str]) -> None:
    """Drop the transcripts of these jobs (they were deleted or expired)."""
    CACHE.forget_job(job_ids)


def transcript_for(
    job_id: str,
    version: int,
    html: str,
    speeches: Callable[[], Mapping[str, str]] | Mapping[str, str] | None = None,
    picture_url: Callable[[str, str], str] | None = None,
) -> list[Item]:
    """`build_transcript`, kept per (job, result version, the file's digest). The digest
    guards a file that changed without a version bump. `speeches` may be a function, called
    only when there is nothing kept (reading a stored result is not free)."""
    import hashlib

    made_from = (version, hashlib.sha256(html.encode("utf-8")).hexdigest()[:16])
    kept = CACHE.get(job_id, made_from, "transcript")
    if kept is not None:
        return pickle.loads(kept)  # bytes this process made, below
    said = speeches if isinstance(speeches, Mapping) or speeches is None else speeches()
    items = build_transcript(html, said, picture_url=picture_url)
    CACHE.put(job_id, made_from, "transcript", pickle.dumps(items))
    return items


def stored_speeches(result: object) -> dict[str, str]:
    """Element id -> the equation's stored spoken reading, from a `DocumentResult`'s fixes
    (the strings the review screen shows as "Read aloud roughly as")."""
    from readablestem.pipeline.speech import refresh_readings

    refresh_readings(result)  # a reading older rules wrote is made again from its MathML
    fixes = getattr(result, "fixes", None) or []
    return {
        f.element_id: f.equation.speech
        for f in fixes
        if getattr(f, "equation", None) is not None and f.equation.speech
    }


# ------------------------------------------------------------------- "Hear this" on a decision


@dataclass(frozen=True)
class Hear:
    """What the review screen's "Hear this" button speaks for one decision: the proposal
    (`a`, with a short lead-in) and, for an equation, how the PDF's own text layer reads
    (`b`), the before and after of the landing page."""

    a: str
    a_lead: str = ""
    b: str = ""
    b_lead: str = ""


def text_layer_unknown(element: Element | None, fix: Fix) -> bool:
    """An equation the page reader read on a page that has a text layer, stored without the
    words the PDF has for it: it stands in a paragraph of words, or was made before they were
    kept. "Nothing" would be a false statement about the PDF."""
    return not (element is not None and (element.text or "").strip()) and any(
        c.code == READER_READING_CODE for c in fix.checks
    )


def hear_for(
    kind: str,
    *,
    speech: str | None = None,
    alt: str | None = None,
    decorative: bool = False,
    heading_level: int | None = None,
    heading_text: str | None = None,
    text_layer: str = "",
    mathml: str | None = None,
    source: str = "PDF",
    text_unknown: bool = False,
) -> Hear | None:
    """The spoken forms of a decision's proposal, or None when it has none worth playing
    (a table, a paragraph, an equation with no reading). The equation's reading is the
    one "Read aloud roughly as" shows (`speakable`); the PDF's is `speech_diff
    .read_text_layer`, the same speech rules applied to the text layer. `source` is what
    the document was made from, in the words about it (`checked_words.source_noun`). `text_unknown`:
    no text layer was kept for the equation, which is not the same as the file having none
    (`text_layer_unknown`): only the proposal is read."""
    if kind == "equation":
        said = speakable(speech)
        if not said and mathml:
            # No stored reading (or one that is LaTeX): speak the MathML, as the transcript does.
            from readablestem.pipeline.speech import SpeechError, mathml_to_speech

            try:
                said = speakable(mathml_to_speech(mathml))
            except (SpeechError, ValueError):
                said = ""
        if not said:
            return None
        from readablestem.web.speech_diff import read_text_layer

        pdf = speakable(read_text_layer(text_layer)) if text_layer else ""
        if not pdf and (text_layer or text_unknown):
            return Hear(said, "Converted page")  # nothing true to say of the PDF's own text
        return Hear(said, "Converted page", pdf or "nothing", f"{source} text")
    if kind == "figure":
        if decorative:
            return Hear("Marked decorative, so a screen reader skips it.")
        text = spoken_words(alt or "")
        return Hear(text, "Alt text") if text else None
    if kind == "heading" and heading_level and spoken_words(heading_text or ""):
        return Hear(
            f"{KIND_LABELS[Kind.HEADING]} level {heading_level}: {spoken_words(heading_text or '')}"
        )
    return None
