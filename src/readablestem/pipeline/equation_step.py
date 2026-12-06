"""Equation step: crop image -> LaTeX -> validated MathML -> speech.

Routing: simple inline candidates (inline, text layer <= 25 characters) start on the
cheap model; display equations and anything the cheap model is unsure about (confidence
< settings.auto_accept_confidence, a failed error-level check, or any failed text-layer
check) escalate to the main model. The first attempt goes through
`models.router.call_with_fallback`, so an outage on one model falls back to the other.
The escalation is one main-model call with no fallback: the main model's fallback is the
cheap model, which has already answered this exact request, so falling back would pay
for the same answer twice. If the escalation fails, the cheap answer stands. Every
attempt's `ModelCall` ends up on the fix.

Nothing the model says is trusted as-is. Its LaTeX goes through `validate.check_latex`,
`validate.safe_latex_to_mathml` and `validate.check_mathml`, and is then cross-checked
against the PDF text layer: the letters, digits and Greek letters in the text layer
(when the PDF has one) and in the transcription should be the same. Any difference (one
wrong digit, a misread Greek letter, a dropped variable) is a failed warning check that
needs a decision; a strong mismatch, the cheapest signal of a hallucinated
transcription, also lowers the confidence. The text layer is deliberately not sent to
the model, so the cross-check stays independent. Letter styles are compared too
(`text_layer_style`): a bold vector read as a plain scalar (or a letter known to be
plain read as a bold vector), or a double-struck, script or fraktur letter read as a
plain one, is meaning-level and is treated like a symbol mismatch; any other style
difference (the bold subscript of a bold symbol, a bold digit, a double-struck R from
a font layout does not know) is cosmetic, an optional note only. Signs and relations are
compared as well (`signs.compare_signs`, check `equation.text_layer_signs`): a minus
that was dropped or added, ± read as +, ≤ read as <, = read as ≈, a dot product read
as a cross product. That is meaning-level too, and asked only when the
letters and digits mostly agree with the text layer (so it can be trusted). When the
letters and digits agree exactly, two more checks run (`text_layer_number_case_checks`):
the digits must make the same numbers (36 is not 63, 9.81 is not 98.1) and the capitals
must be the same capitals (W/g is not w/g); either is meaning-level too. A chemistry
reading's species and arrows are compared as well (`chem_check`, check
`equation.text_layer_species`): a subscript read as a coefficient, a flipped charge sign,
a changed state or arrow, a neighbour word in a formula, a reaction cut short; meaning-level
too. Any failed text-layer check on a cheap-model answer, a cosmetic one included,
escalates to the main model.

With `EQUATION_GLYPH_CHECKS` the glyphs under the box and beside it are kept with the element
(`Element.glyphs`) and two things are added. A reading that goes on past the box (the line
context's) is compared with the glyphs it covers, not the box's text (`reading_layer`,
`text_layer_compare.extend_text_layer`): every check below uses that layer. And the style of each
letter in the reading's LaTeX is compared with its glyph's font (`glyph_style_check`: italic
against upright, bold against bold italic, script, double-struck): the meaning-level
`glyph_style_mismatch`. Without the setting nothing here changes.

Course notation (`pipeline.notation_memory`, with `FEATURE_NOTATION_MEMORY` on and the
job's course list in the run's options): the list goes to the model as a fenced block
of the untrusted context, under a prompt version of its own (`NOTATION_PROMPT_NAME`;
without entries nothing changes); a letter the course writes bold, in a PDF whose text
layer shows no bold at all, read as a plain variable is the meaning-level
`style_mismatch`; speech reads such a letter by its meaning ("vector d"); and a bold
letter layout found in running text gets its fix without a model call.

Accents are checked last (`accent_check`, check `equation.text_layer_accents`, code
`accent_mismatch`), after the second-reading decision and on every acceptance path, so a failed
one asks no model for anything: the letter comparison leaves a hat or tilde out, and a model
reading that drops or adds a hat or tilde, or puts a tilde for a hat or a check for a breve
is accepted unseen otherwise. The PDF's accents are the modifier characters in the text and in
the glyphs under the box. Primes, script l, bars, vector arrows, dots, acute and grave accents
are not compared (`COMPARED_ACCENTS` says why). Meaning-level, so the fix needs a decision.

A picture of an equation (`equation_images`, `Element.reasons`) has no text layer, so
nothing can confirm the reading: it gets the note `equation.no_text_layer`, which asks nobody
(`core.triage.REASONS`). The model may still answer that the picture is not an equation (rule 2);
the main model's verdict then sends the box to the figure step. Because the note asks nobody,
and the text-layer comparison checks symbols, not structure, a reading that only the cheap model
made (no page pass or witness reading to agree with it) is read by the main model before the
tier is decided (`_owes_main_reading`), and is accepted only on the main model's reading or
confirmation; when that cannot be made the answer stands with the check `fallback_not_reread`,
which asks.

What asks a person is the closed list `core.triage.REASONS`, through `triage.asks_check`: the
model's own confidence is not on it. A valid reading from the main model that fails no check on
the list is accepted, whatever it said about itself; a cheap answer is read again by the main
model when it is under the line, and when that second reading cannot be made the answer stands
with the check `fallback_not_reread`, which asks.

Status rules, in order:
1. no parsed output from any attempt -> FAILED, reason "model_<outcome>";
2. the model says it is not an equation -> ABSTAINED "not_equation" (a cheap model's answer is
   read again by the main one; the main model's verdict is no decision, `pipeline.not_equation`
   puts the box back as words or gives it to the figure step; one the main model could not
   confirm has the check `not_equation_unconfirmed`, which asks);
3. an empty transcription below the abstain threshold -> ABSTAINED "low_confidence"
   (the model abstained, as the prompt asks, rather than producing invalid LaTeX);
4. LaTeX that fails an error-level check after escalation -> FAILED "invalid_latex";
5. a failed check that asks (`triage.asks_check`) -> NEEDS_REVIEW (review "required");
6. otherwise ACCEPTED, review "none", or "optional" with the notes that failed.
Rules 1-4 are review "required" as well. Only ACCEPTED and NEEDS_REVIEW fixes carry a
proposal (`Fix.equation`). BudgetExceeded propagates: the orchestrator decides what
happens to the rest of the document.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import defusedxml.ElementTree as DET
from pydantic import BaseModel, ConfigDict, Field

from readablestem.config import Settings
from readablestem.core import triage
from readablestem.core.mathchars import (
    ACCENT_CHARS,
    OVER_ACCENT,
    STYLE_GROUPS,
    base_char,
    char_variant,
)
from readablestem.core.types import (
    DRAWN_TYPED,
    Check,
    Element,
    EquationFix,
    Fix,
    Kind,
    ModelCall,
    Status,
)
from readablestem.models import router
from readablestem.models.base import FENCE_LIMIT, T, VisionClient, VisionRequest
from readablestem.models.prompts import load_prompt
from readablestem.pipeline import (
    equation_images,
    file_account,
    glyph_reconcile,
    layout,
    not_equation,
    notation_memory,
    page_math,
    witness_reconcile,
)
from readablestem.pipeline.chem import expand_ce as chem_expand_ce
from readablestem.pipeline.chem_check import compare_species
from readablestem.pipeline.drawn_marks import MarkDiff, compare_marks, single_operator
from readablestem.pipeline.layout import outline_table
from readablestem.pipeline.signs import bars_as_minus, compare_signs
from readablestem.pipeline.speech import SPEECH_VERSION, SpeechError, mathml_to_speech
from readablestem.pipeline.text_layer_compare import (
    Glyph,
    compare_case,
    compare_letter_styles,
    extend_text_layer,
    fold_reading,
    mathml_bag,
    numbers_differ,
    trim_text_layer,
)
from readablestem.pipeline.validate import (
    LatexConversionError,
    check_latex,
    check_mathml,
    escape_percent_signs,
    has_errors,
    safe_latex_to_mathml,
)

PROMPT_NAME = "equation"
# "<name>-<sha8 of the prompt text>": changes whenever the prompt file changes.
PROMPT_VERSION = load_prompt(PROMPT_NAME).version
# The same instructions plus how to read the course notation block; sent only when the
# conversion has course notation, so runs without it keep PROMPT_VERSION.
NOTATION_PROMPT_NAME = "equation_notation"
NOTATION_PROMPT_VERSION = load_prompt(NOTATION_PROMPT_NAME).version
# Appended to either prompt when an inline equation comes with its line, span boxed
# (`Settings.equation_line_context`, `layout.crop_line`); the version names both parts.
LINE_PROMPT_NAME = "equation_line"
# Appended to either prompt, before the line part, when the request carries the file's account of
# the box (`Settings.equation_file_facts`, `pipeline.file_account`); the version names it too.
FILE_PROMPT_NAME = "equation_file"

# A cheap answer with passing checks and a confidence from here to the accept bar is not
# asked again (`_needs_escalation`).
SKIP_ESCALATION_FROM = 0.80
# ... and is then accepted as it stands (review "optional", with the note `single_reading`):
# on the development set (Claude, 2026-10-14) 8 of 8 second readings in the band gave the same
# MathML, and a decision costs a person more than the call it replaces.
# The page math pass's second reading (ADR 0006; `Element.page_latex`). Agreement of the crop's
# reading with it lifts a usable answer whose checks all pass to this confidence, so a cheap
# answer that two independent readings share is not asked of the main model again; a
# disagreement is asked of the main model once (as an unsure answer is) and, when the main
# model's reading matches neither the crop's first reading nor the page's, is a required
# decision. A main-model reading that the page pass contradicts has no one left to ask: it is
# a required decision too when `FLAG_MAIN_DISAGREES` (the dev-set measurement decides).
PAGE_AGREE_CONFIDENCE = 0.9
PAGE_READING = "equation.page_reading"
PAGE_READING_OVERRULED = "equation.page_reading_overruled"
PAGE_READING_CODE = "page_reading_mismatch"
FLAG_MAIN_DISAGREES = True
# The page witness's reading (`pipeline.witness_reconcile`, `FEATURE_PAGE_WITNESS`). Agreement
# of a usable cheap answer with it (equal after notation folding, extents within one glyph)
# spares the main model's second reading when no check but a note failed; the review rules are
# not changed. A disagreement, a witness extent that is not the element's, and a formula only
# the witness found are required decisions that show both readings.
WITNESS_READING = "equation.witness_reading"
WITNESS_MISMATCH_CODE = "witness_mismatch"
WITNESS_EXTENT = "equation.witness_extent"
WITNESS_EXTENT_CODE = "witness_extent_differs"
WITNESS_ADDED = "equation.witness_added"
WITNESS_ADDED_CODE = "witness_added"
SHORT_INLINE_CHARS = 25  # inline candidates up to this many text-layer chars start cheap
MAX_OUTPUT_TOKENS = 2048  # LaTeX up to 2000 chars plus reasoning tokens
# A model that thinks within its own allowance (claude: `pricing.Price.thinking_tokens`)
# needs the answer's room only: 2000 characters of LaTeX are about 700 tokens.
ANSWER_ONLY_MAX_OUTPUT_TOKENS = 1024


def output_limit(model: str) -> int:
    """The `max_output_tokens` to ask `model` for."""
    from readablestem.models.pricing import price_for

    return ANSWER_ONLY_MAX_OUTPUT_TOKENS if price_for(model).thinking_tokens else MAX_OUTPUT_TOKENS


# Text-layer cross-check: only with enough symbols to compare, and a "strong mismatch"
# is a Dice similarity of the two symbol bags below this.
TEXT_LAYER_MIN_SYMBOLS = 3
TEXT_LAYER_MISMATCH_BELOW = 0.5

Display = Literal["block", "inline"]


class EquationOutput(BaseModel):
    """Structured output the model must return (strict: no coercion, no extra keys)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    is_equation: bool = Field(
        description="True if the image shows mathematics; false for prose, pictures or nothing."
    )
    latex: str = Field(
        description="Math-mode LaTeX for exactly what the image shows; empty if not an equation."
    )
    confidence: float = Field(
        ge=0, le=1, description="Probability that the LaTeX matches the image symbol for symbol."
    )


class EquationFromFileOutput(EquationOutput):
    """`EquationOutput` plus the report of a request that carried the file's characters
    (prompt `equation_file.md`): where the picture and the characters differ, the reply says so
    instead of settling it silently. Not asked for when the request has no characters."""

    characters_differ: bool = Field(
        description="True when the picture shows a letter, digit, symbol or style that the "
        "file's characters do not, or the characters have one the picture does not."
    )
    difference: str = Field(
        description="At most 200 characters: what differs, naming the symbols. Empty when "
        "characters_differ is false."
    )


# ----------------------------------------------------------------- model calls


def _call(
    client: VisionClient, request: VisionRequest, schema: type[T], settings: Settings
) -> tuple[T | None, list[ModelCall]]:
    """One routed call (model, then its fallback). Looked up on the module at call time
    so tests can substitute the router."""
    return router.call_with_fallback(client, request, schema, settings=settings)


def _call_once(
    client: VisionClient, request: VisionRequest, schema: type[T]
) -> tuple[T | None, list[ModelCall]]:
    """One call to request.model with no fallback (the escalation). The client still
    reserves spend first and raises BudgetExceeded when refused."""
    parsed, call = client.run(request, schema)
    return parsed, [call]


def _first_model(element: Element, settings: Settings) -> str:
    text = (element.text or "").strip()
    if element.display == "inline" and len(text) <= SHORT_INLINE_CHARS:
        return settings.cheap_model
    if settings.equation_display_first_cheap:
        return settings.cheap_model
    return settings.main_model


# ------------------------------------------------------------------ evaluation


_WRAPPERS = [
    re.compile(r"^\$\$(.*)\$\$$", re.S),
    re.compile(r"^\$(.*)\$$", re.S),
    re.compile(r"^\\\[(.*)\\\]$", re.S),
    re.compile(r"^\\\((.*)\\\)$", re.S),
    re.compile(
        r"^\\begin\{(?:equation\*?|displaymath)\}(.*)\\end\{(?:equation\*?|displaymath)\}$", re.S
    ),
]
_DISPLAYSTYLE = re.compile(r"\\(?:displaystyle|textstyle)(?![A-Za-z])")


# A script with nothing before it: at the start, or after a sign or an opening bracket. LaTeX
# hangs it on the previous symbol, so the numbers of a nuclide after a plus ("+ ^{4}_{2}He")
# become the plus's own; an empty group gives it an empty base (the nuclide's prefix scripts).
_BARE_SCRIPT = re.compile(r"(?:^|(?<=[+\-=(\[,<>]))(\s*)(?=[\^_])")


def expand_ce(latex: str) -> str:
    r"""`latex` with each `\ce{...}` (mhchem, which the prompt asks the model to use for
    chemical species) written out as plain LaTeX (`pipeline.chem`). A `\ce` outside the
    converted subset is left as it is, so the LaTeX check refuses it (`unsupported_ce`) and
    the equation goes to the main model or to a person: nothing is guessed. Not part of
    `clean_latex`, which the proof also applies to the chatbot arms' LaTeX as recorded. The
    bare `\middle|` the model writes for the phase boundary of a cell is made a bar here too
    (`chem.tidy_cell_notation`), for the same reason."""
    return chem_expand_ce(latex)


def read_latex(latex: str) -> str:
    r"""The LaTeX of a reading as every path stores it: `\ce` written out (`expand_ce`), then
    `clean_latex`. The equation step, the table step, the image-page reader and its check,
    the review screen's edit box and the table HTML all go through this one function, so a
    `\ce` is accepted or refused the same way everywhere."""
    return clean_latex(expand_ce(latex))


def clean_latex(latex: str) -> str:
    r"""Remove wrappers the prompt forbids but models still add ($...$, \[...\],
    equation environments, \displaystyle), escape bare `%` signs, and give a script that
    has nothing before it an empty base (`^{14}_{6}C` -> `{}^{14}_{6}C`, `+ ^{4}_{2}He` ->
    `+ {}^{4}_{2}He`). Never changes the mathematics: a bare `%` in one transcribed equation
    is a percent sign, but the converter would treat it as a comment and silently drop the
    rest of the line; a script with no base belongs to no symbol, and the converter would
    give it to the sign before it."""
    text = latex.strip()
    for pattern in _WRAPPERS:
        match = pattern.match(text)
        if match:
            text = match.group(1).strip()
    text = _DISPLAYSTYLE.sub("", text)
    text = text.removesuffix("\\\\").strip()
    text = _BARE_SCRIPT.sub(lambda m: m.group(1) + "{}", text)
    return escape_percent_signs(text)


_OPEN_PAREN = r"(?:\\left\s*\(|\()"
_CLOSE_PAREN = r"(?:\\right\s*\)|\))"
_WRAPPED = re.compile(rf"^{_OPEN_PAREN}(.*?){_CLOSE_PAREN}$", re.S)
_SPACING = r"(?:\\[,;:! ]|\s|~)*"
_LEADING_OPEN = re.compile(rf"^{_OPEN_PAREN}{_SPACING}")
_TRAILING_OPEN = re.compile(rf"{_SPACING}{_OPEN_PAREN}{_SPACING}$")
_LEADING_CLOSE = re.compile(rf"^{_CLOSE_PAREN}{_SPACING}")
_TRAILING_CLOSE = re.compile(rf"{_SPACING}{_CLOSE_PAREN}$")


def _top_level_comma(text: str) -> bool:
    depth = 0
    for c in text:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            return True
    return False


def _encloses(inner: str) -> bool:
    """Do the brackets of `inner` pair up without going below zero (one pair encloses it)?"""
    depth = 0
    for c in inner:
        depth += c in "([{"
        depth -= c in ")]}"
        if depth < 0:
            return False
    return depth == 0


def drop_neighbour_brackets(latex: str, text_layer: str | None) -> str:
    r"""`latex` without a parenthesis the run's text layer does not have.

    An inline run's crop is padded by 2 pt, which takes in half of the parenthesis next to the
    formula ("(x = 0.9)" in a sentence), and the reading then writes `(x = 0.9)`, `x = 0.9\ (`
    or `x_1)`. The text layer of the run says what the run holds (for a picture drawn as
    outlines, whose decode is complete, layout has already moved the sentence's bracket into the
    paragraph's text, `outlines.edge_marks`, and the padding may still show a sliver of the
    next), so a parenthesis at an edge of the reading that has no counterpart there is the
    sentence's. A pair that encloses the whole
    reading goes when the text layer has neither; one with a comma at its top level is a tuple
    and stays; an unmatched one at an edge goes when the text layer has fewer than the reading."""
    if not text_layer:
        return latex
    out = latex.strip()
    opens_in_text, closes_in_text = text_layer.count("("), text_layer.count(")")
    if not opens_in_text and not closes_in_text:
        wrapped = _WRAPPED.match(out)
        if wrapped and not _top_level_comma(wrapped.group(1)):
            inner = wrapped.group(1).strip()
            if inner and _encloses(inner.replace("\\left", "").replace("\\right", "")):
                return inner
    for _ in range(2):
        opens = len(re.findall(_OPEN_PAREN, out))
        closes = len(re.findall(_CLOSE_PAREN, out))
        if opens > closes and opens > opens_in_text:
            trimmed = _TRAILING_OPEN.sub("", out, count=1)
            if trimmed == out:
                trimmed = _LEADING_OPEN.sub("", out, count=1)
        elif closes > opens and closes > closes_in_text:
            trimmed = _TRAILING_CLOSE.sub("", out, count=1)
            if trimmed == out:
                trimmed = _LEADING_CLOSE.sub("", out, count=1)
        else:
            break
        if trimmed == out or not trimmed.strip():
            break
        out = trimmed
    return out


_GAP = r"(?:\\[,;:! ]|\s|~)*"
_DASHES = "-\u2212\u2013\u2010\u2011"
_TEXT_DASH = r"\\text\{\s*[-\u2013\u2212]+\s*\}"
_TRAILING_DASH = re.compile(rf"{_GAP}(?:{_TEXT_DASH}|-)\s*$")
_LEADING_DASH = re.compile(rf"^\s*{_TEXT_DASH}{_GAP}")
_TRAILING_CDOT = re.compile(rf"{_GAP}\\cdot\s*$")


def drop_neighbour_marks(latex: str, text_layer: str | None) -> str:
    r"""`latex` without a hyphen or a centred dot at an edge that the run's text layer lacks.

    The padded crop of "(k-1)-regular" shows the start of the hyphen (a typed one; the hyphen a
    picture draws is the paragraph's text, `outlines.edge_marks`), and the reading is
    `(k-1)\text{-}`. It has one dash more than the text layer of the run, `(k -1)`, so the one
    at the edge is the sentence's. A bare sign at the start of a reading stays (it may be the
    formula's own); a dash the text layer has stays."""
    if not text_layer:
        return latex
    out = latex.strip()
    for pattern, marks, count in (
        (_TRAILING_DASH, _DASHES, lambda t: t.count("-")),
        (_LEADING_DASH, _DASHES, lambda t: t.count("-")),
        (_TRAILING_CDOT, "\u00b7\u22c5\u2219", lambda t: t.count("\\cdot")),
    ):
        in_text = sum(text_layer.count(c) for c in marks)
        while count(out) > in_text and (match := pattern.search(out)):
            trimmed = out[: match.start()] + out[match.end() :]
            if not trimmed.strip():
                break
            out = trimmed.strip()
    return out


_MATHBF_LETTER = re.compile(r"\\mathbf\s*\{\s*([A-Za-z])\s*\}")


def restyle_bold_italic(latex: str, text_layer: str | None, glyphs: Sequence[Glyph] = ()) -> str:
    r"""`\mathbf{x}` written `\boldsymbol{x}` for a letter the PDF draws in a bold italic font.

    A crop shows a bold vector as bold; whether it is upright (`\mathbf`, CMBX) or italic
    (`\boldsymbol`, `\bm`, CMMIB) is small, and every reading says `\mathbf`. The layout
    step writes the text layer's bold-italic letters as bold-italic code points, so the
    letter's face is known. A letter drawn in both faces is left as the model wrote it.
    `glyphs` (`Element.glyphs`, with `EQUATION_GLYPH_CHECKS`) say the face of every letter,
    including those of a font whose name the text layer does not call bold italic
    (`LMMathItalic10-Bold`: bold and italic flags), and are used instead of the text."""
    if not text_layer or "\\mathbf" not in latex:
        return latex
    faces: dict[str, set[str]] = {}
    for ch, style in glyphs:
        if style in ("bold", "bold-italic"):
            faces.setdefault(base_char(ch), set()).add(style)
    for ch in text_layer if not faces else "":
        variant = char_variant(ch)
        if variant in ("bold", "bold-italic"):
            faces.setdefault(base_char(ch), set()).add(variant)

    def swap(match: re.Match[str]) -> str:
        letter = match.group(1)
        return (
            f"\\boldsymbol{{{letter}}}" if faces.get(letter) == {"bold-italic"} else match.group(0)
        )

    return _MATHBF_LETTER.sub(swap, latex)


# Spacing a model may leave before a sentence mark: blanks, ~, \, \; \: \! \  and quads.
_TRAILING_SPACING = re.compile(r"(?:\s|~|\\[,;:! ]|\\q?quad(?![A-Za-z]))+$")


# `\left` or `\right` (not `\leftarrow`, `\rightarrow`...) right before a ".".
_NULL_DELIMITER = re.compile(r"\\(?:left|right)(?![A-Za-z])\s*$")


def _without_last_mark(text: str) -> str | None:
    r"""`text` without the sentence mark that ends it and the spacing in front of it, or None
    when none can go: it ends in another character, in a command (`\,` is a space, `\right.` a
    delimiter), or would be left empty."""
    if not text or text[-1] not in ",.;:?":
        return None
    backslashes = len(text[:-1]) - len(text[:-1].rstrip("\\"))
    if backslashes % 2:
        return None  # "\," is a thin space, not a comma
    if text[-1] == "." and _NULL_DELIMITER.search(text[:-1]):
        return None  # "\right." is a delimiter, not a full stop
    stripped = _TRAILING_SPACING.sub("", text[:-1])
    return stripped if stripped.strip() else None


def trailing_marks(layer: TextLayer) -> str:
    """The sentence marks (, . ; : ?) a complete outline decode draws at the end of its
    evidence, in order; "" for evidence that is not a decode's (typed characters, an incomplete
    decode: the marks layout left in the picture are not known there). These are in the
    element: layout moved the marks it could into the paragraph (`outlines.edge_marks`), so a
    mark that is still drawn at the end is one it could not move (a typed glyph lies beyond it,
    the run wraps) and is the reading's to keep."""
    if not layer.decoded or not layer.text:
        return ""
    text = layer.text.rstrip()
    return text[len(text.rstrip(",.;:?")) :]


def strip_trailing_punctuation(latex: str, drawn: str = "") -> str:
    r"""Drop sentence punctuation (, . ; : ?) from the end of an inline transcription, except
    the marks the element's own evidence draws there (`drawn`, from `trailing_marks`).

    The paragraph text keeps the mark that follows an inline equation's marker (layout makes
    that so: for typed maths `blocks._clear_of_punctuation` keeps it out of the box, for a
    picture drawn as outlines with a complete decode `outlines.edge_marks` moves it into the
    paragraph's text), so if the model also transcribes it (the crop showed part of it) the
    output reads "d0, ,". When the decode is complete and its evidence still ends with a mark,
    layout did not move it (a typed glyph lies beyond it, or the run wraps): neither the
    paragraph nor the reading would have it, and the reader would lose it, so the reading
    keeps as many marks at its end as the evidence draws. An incomplete decode, or typed
    characters, give no such evidence: the mark is stripped, as before. Spacing left in front
    of a stripped mark goes with it. A mark after a backslash is
    a command (\, \; \: are spaces) and stays; so does LaTeX that would be left empty.
    "!" stays: after maths it is a factorial. The "." of `\right.` and `\left.` is the
    invisible delimiter that closes (or opens) a brace and is not punctuation either.
    Display equations keep their punctuation: it is part of the line the reader sees.
    """
    text = latex.rstrip()
    steps: list[str] = []  # the reading with one more mark off, as far as marks can go
    while (fewer := _without_last_mark(steps[-1] if steps else text)) is not None:
        steps.append(fewer)
    gone = len(steps) - len(drawn)  # the evidence draws the last `len(drawn)` of them
    return steps[gone - 1] if gone > 0 else text


# Typesetting artefacts that are not symbols: the dotless i and j a LaTeX accent sits on
# (\hat{\imath} is the unit vector i-hat) are i and j. And TeX's capital Delta: the Adobe
# Glyph List maps the glyph name "Delta" to U+2206 INCREMENT, so every pdfTeX \Delta is
# U+2206 in the text layer, which NFKC keeps and which is not a letter (Omega and mu come
# out as U+2126 and U+00B5, which NFKC already turns into the Greek letters).
_DOTLESS = str.maketrans({"\u0131": "i", "\u0237": "j", "\u2206": "\u0394"})


def _symbol_bag(text: str) -> Counter[str]:
    """Letters, digits and Greek letters, case-folded; math italic glyphs map to ASCII.

    Modifier letters (Unicode category Lm, such as the U+02C6 circumflex a LaTeX hat
    accent leaves in a text layer) are accents, not symbols, so they are dropped."""
    folded = unicodedata.normalize("NFKC", text).translate(_DOTLESS).casefold()
    return Counter(ch for ch in folded if ch.isalnum() and unicodedata.category(ch) != "Lm")


def _mathml_symbols(mathml: str) -> Counter[str]:
    root = DET.fromstring(mathml, forbid_dtd=True)
    return _symbol_bag(" ".join(root.itertext()))


# A meaning-level difference from the text layer (a bold d, a vector, read as a plain d,
# a scalar; a sign or relation that differs: `signs.compare_signs`) scales confidence by
# this factor, once however many there are: enough to escalate a cheap-model answer and
# to keep the fix for a person's decision, without pushing a 0.95 answer below the
# abstain bar (two factors would, and the proposal would be lost). A cosmetic difference
# changes nothing.
MEANING_MISMATCH_FACTOR = 0.6
# A reading aid for the review screen that could not be made (the MathML in the output is
# unaffected) is a note (`core.triage.REASONS` holds the closed list of what asks).
SPEECH_CODES = frozenset({"speech_failed", "speech_empty"})
# The cheap answer was not read a second time (see `SKIP_ESCALATION_FROM`): a note only.
SINGLE_READING_CODE = "single_reading"
# A main-model request that the router's fallback (the cheap model) answered. The answer is
# held to what a cheap answer is held to, but the second reading a cheap answer may be owed
# cannot be made (the main model has just failed): when none was owed the fix says so in a
# note, when one was owed (`_needs_escalation`) it is a decision.
FALLBACK_NOTE_CODE = "fallback_answer"
FALLBACK_DECISION_CODE = "fallback_not_reread"
# A picture of an equation: no text layer to check the reading against, so a person decides.
NO_TEXT_LAYER_CODE = "no_text_layer"
# A reading that was held against nothing: the region has no characters, none of them can be
# used (operators and marks only, or characters the font does not map), or the letter was
# written from the file's own bold character with no reading at all. Written as a passed
# check with the cause as its code, so the record says it and no card is made: these were
# 0.6% of accepted equations when counted, too few and too rarely fixable to ask a person.
NOT_COMPARED = "equation.not_compared"
# The check of the reading's letters and digits against the text layer.
TEXT_LAYER_CHECK = "equation.text_layer"
BOLD_LETTER_CAUSE = "bold_letter"
# Layout found a fraction bar against the equation's region with the bar's other side
# holding glyphs of something else (`layout.REASON_HALF_FRACTION`): the crop shows half of
# a fraction, so whatever is read from it cannot be trusted. Never accepted without a
# decision (the listed reason `half_fraction`).
HALF_FRACTION_CODE = "half_fraction"
# Both models left out the same run at one end of the box (`text_layer_compare.trim_text_layer`):
# the line prompt tells them to, when the box took in more than the formula. The reading is then
# compared with the rest of the box and keeps the models' confidence, but the file does not say
# where the formula ends, so it stays a decision, with this as its reason.
BOX_ENDS_CHECK = "equation.box_ends"
BOX_ENDS_CODE = "box_ends"
_MATHML_TOKENS = {"mi", "mn", "mo", "mtext", "ms"}
# Children after the first are scripts (sub/superscripts, limits, a root's index).
_SCRIPTED = {"msub", "msup", "msubsup", "munder", "mover", "munderover", "mmultiscripts", "mroot"}
PLAIN = "plain"
BOLD = "bold"
# Styles that make a different symbol of a letter (double-struck R, the reals; script L,
# a Lagrangian; fraktur g, a Lie algebra), unlike sans-serif or monospace: losing one
# changes what is read.
LETTER_STYLES = frozenset({"double-struck", "script", "fraktur"})

StyleVerdict = Literal["match", "meaning", "cosmetic"]
# A style difference on a letter the course's notation memory has settled (what the instructor
# stated: "bold d is a vector"). Unlike a plain `style_mismatch` (a heuristic about a font, a
# note) it is held against something the file's owner said, so it asks.
COURSE_NOTATION_CODE = "course_notation_mismatch"
STYLE_CHECK = "equation.text_layer_style"


@dataclass
class _LetterStyles:
    """How one letter (or digit) is styled on one side, occurrence by occurrence."""

    bold: int = 0  # occurrences in a bold style
    plain: int = 0  # occurrences in no bold style
    other: set[str] = field(default_factory=set)  # non-bold style groups (double-struck...)
    styled: Counter[str] = field(default_factory=Counter)  # occurrences per `other` group
    known_plain: bool = False  # PDF only: a plain occurrence is known to be plain


@dataclass
class _MathLetters:
    """A letter's occurrences in the transcription: as a variable (a one-letter token
    that is not part of a bold symbol's label) or anywhere else (words like "avg", and
    the sub/superscripts of a bold base: the f of a bold d_f)."""

    var_bold: int = 0
    var_plain: int = 0
    other_bold: int = 0
    other_plain: int = 0
    styles: set[str] = field(default_factory=set)  # non-bold style groups
    styled: Counter[str] = field(default_factory=Counter)  # occurrences per `styles` group


def _group(variant: str | None) -> str:
    return STYLE_GROUPS.get(variant or "", PLAIN)


def _layer_letters(text_layer: str, regular: str) -> dict[str, _LetterStyles]:
    out: dict[str, _LetterStyles] = {}
    for ch in text_layer:
        if not ch.isalnum():
            continue
        variant = char_variant(ch)
        base = base_char(ch)
        entry = out.setdefault(base, _LetterStyles())
        group = _group(variant)
        if group == BOLD:
            entry.bold += 1
            continue
        entry.plain += 1
        if group != PLAIN:
            entry.other.add(group)
            entry.styled[group] += 1
        # Explicitly plain: a math italic code point (Chromium and Word write them), or a
        # glyph layout found in a regular font with a bold face (`Element.regular_letters`).
        if variant == "italic" or base in regular:
            entry.known_plain = True
    return out


def _has_bold(elem: Any, inherited: str | None) -> bool:
    """Does this MathML subtree show a bold letter or digit?"""
    variant = elem.get("mathvariant") or inherited
    if elem.tag.rsplit("}", 1)[-1] in _MATHML_TOKENS:
        chars = (ch for ch in elem.text or "" if ch.isalnum())
        return any(_group(char_variant(ch) or variant) == BOLD for ch in chars)
    return any(_has_bold(child, variant) for child in elem)


def _mathml_letters(mathml: str) -> dict[str, _MathLetters]:
    """Letters of a MathML tree with their styles (mathvariant inherited, as MathML
    specifies, or carried by the code point) and whether each occurrence is a variable.

    The scripts of a bold base (bold d_f, v_avg, d_0) are its label: a bold or plain f
    there is the same symbol. The scripts of any other base hold variables of their own:
    the bold k and r of e^{i k.r}, the bold x of lim_{x -> 0}, a sum over a bold k are
    vectors."""
    out: dict[str, _MathLetters] = {}

    def walk(elem: Any, inherited: str | None, label: bool) -> None:
        variant = elem.get("mathvariant") or inherited
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag in _MATHML_TOKENS:
            chars = [ch for ch in elem.text or "" if ch.isalnum()]
            variable = not label and len(chars) == 1
            for ch in chars:
                entry = out.setdefault(base_char(ch), _MathLetters())
                group = _group(char_variant(ch) or variant)
                if group != BOLD and group != PLAIN:
                    entry.styles.add(group)
                    entry.styled[group] += 1
                if group == BOLD:
                    if variable:
                        entry.var_bold += 1
                    else:
                        entry.other_bold += 1
                elif variable:
                    entry.var_plain += 1
                else:
                    entry.other_plain += 1
            return
        children = list(elem)
        bold_base = tag in _SCRIPTED and bool(children) and _has_bold(children[0], variant)
        for index, child in enumerate(children):
            walk(child, variant, label or (bold_base and index > 0))

    walk(DET.fromstring(mathml, forbid_dtd=True), None, False)
    return out


def _letter_verdict(pdf: _LetterStyles, got: _MathLetters, letter: str) -> StyleVerdict:
    """Meaning-level for
    - a variable (a one-letter token that is not a bold symbol's label, `_mathml_letters`)
      whose weight differs: a bold letter of the PDF read as a plain variable (a vector
      read as a scalar), or a letter the PDF shows plain in a known regular font read as
      a bold variable;
    - a double-struck, script or fraktur letter of the PDF (its own code point says so,
      as Chromium and Word write them) read without that style: the reals read as a
      variable R, a Lagrangian as L.
    Everything else that differs is cosmetic: digits, the labels of a bold symbol, words,
    and styles the text layer cannot show (double-struck R from MSBM is a plain "R"
    there, so `\\mathbb{R}` for it adds a style rather than losing one)."""
    if (pdf.other & LETTER_STYLES) - got.styles:
        return "meaning"
    differs = pdf.other != got.styles or pdf.styled != got.styled
    # Counted per occurrence too, for a letter the PDF shows both ways (the reals and a
    # variable R in one equation): one more plain R and one fewer reals is a lost style,
    # one more reals and one fewer plain R a variable read as the reals.
    pdf_plain = pdf.plain - pdf.styled.total()
    got_plain = got.var_plain + got.other_plain - got.styled.total()
    for style in LETTER_STYLES:
        if pdf.styled[style] > got.styled[style] and got_plain > pdf_plain:
            return "meaning"
        if got.styled[style] > pdf.styled[style] and pdf_plain > got_plain and pdf.known_plain:
            return "meaning"
    if letter.isalpha():
        lost = pdf.bold - (got.var_bold + got.other_bold)  # bold occurrences not bold now
        if lost > 0:
            # Plain PDF occurrences fill scripts and words first, so a plain variable left
            # over must be a bold one that lost its weight (when unsure, ask).
            spare_variables = got.var_plain - max(0, pdf.plain - got.other_plain)
            if spare_variables > 0:
                return "meaning"
            differs = True
        gained = got.var_bold > pdf.bold  # more bold variables than bold PDF letters
        unmatched_plain = pdf.plain > got.var_plain + got.other_plain  # a plain one went
        if got.var_bold and (not pdf.bold or (gained and unmatched_plain)):
            # A letter the PDF shows plain became a bold variable (a scalar, or a vector's
            # component u_i, read as a vector). Only meaning-level when the PDF is known
            # to show bold where there is bold; a text layer may also just miss glyphs.
            if pdf.known_plain:
                return "meaning"
            differs = True
        if got.other_bold > max(0, pdf.bold - got.var_bold):
            differs = True  # a bold script the PDF does not show bold
    elif bool(pdf.bold) != bool(got.var_bold + got.other_bold):
        differs = True  # a digit bold on one side only
    return "cosmetic" if differs else "match"


def text_layer_style(
    text_layer: str | None,
    mathml: str,
    *,
    regular_letters: str | None = None,
    course_bold: frozenset[str] = frozenset(),
) -> StyleVerdict | None:
    """Compare the letter styles of the PDF text layer and the transcription.

    None when the text layer says nothing about style: no styled letter and no letter
    known to be plain (most PDFs without bold maths; a font that does not mark bold).
    Otherwise "match", "meaning" (a weight difference on a variable, or a double-struck,
    script or fraktur letter lost, which changes what a student reads: see
    `_letter_verdict`) or "cosmetic" (any other difference). Only the letters both sides
    contain are compared: the text layer may miss or reorder glyphs.

    `course_bold`: letters the course notation writes bold
    (`notation_memory.course_bold_letters`). When the text layer shows no bold at all,
    such a letter it does not show to be plain, read as a plain variable and bold
    nowhere, is "meaning" too: the course says the letter is bold and nothing in the PDF
    says this one is not (`_course_bold_unseen`). Without course letters nothing changes.
    """
    letters = _style_by_letter(text_layer, mathml, regular_letters, course_bold)
    if letters is None:
        return None
    verdicts = set(letters.values())
    if "meaning" in verdicts:
        return "meaning"
    return "cosmetic" if "cosmetic" in verdicts else "match"


def _style_by_letter(
    text_layer: str | None,
    mathml: str,
    regular_letters: str | None,
    course_bold: frozenset[str],
) -> dict[str, StyleVerdict] | None:
    """The style verdict of each letter both sides have (and of each course letter the text layer
    cannot show bold, read plain); None when the text layer says nothing about style."""
    if not text_layer:
        return None
    pdf = _layer_letters(text_layer, regular_letters or "")
    informative = any(s.bold or s.other or s.known_plain for s in pdf.values())
    expected = _course_bold_unseen(pdf, course_bold)
    if not informative and not expected:
        return None
    got = _mathml_letters(mathml)
    verdicts: dict[str, StyleVerdict] = {}
    if informative:
        verdicts = {ch: _letter_verdict(pdf[ch], got[ch], ch) for ch in pdf.keys() & got.keys()}
    for letter in expected & got.keys():
        found = got[letter]
        if found.var_plain and not (found.var_bold or found.other_bold):
            verdicts[letter] = "meaning"
    return verdicts


def text_layer_style_check(
    text_layer: str | None,
    mathml: str,
    *,
    regular_letters: str | None = None,
    course_bold: frozenset[str] = frozenset(),
) -> Check | None:
    """The check `equation.text_layer_style` of a reading, the one place its code is chosen (the
    step and a reviewer's typed edit, `web.edit_check`, both call it). None when the text layer
    says nothing about style. Passed on a match. A cosmetic difference is `style_cosmetic` and a
    meaning-level one `style_mismatch`, both notes (`core.triage.REASONS`: a heuristic about a
    font); a meaning-level difference on a letter the course's notation memory has settled is
    `COURSE_NOTATION_CODE`, which asks."""
    letters = _style_by_letter(text_layer, mathml, regular_letters, course_bold)
    if letters is None:
        return None
    code = None
    if "meaning" in letters.values():
        settled = any(v == "meaning" and ch in course_bold for ch, v in letters.items())
        code = COURSE_NOTATION_CODE if settled else "style_mismatch"
    elif "cosmetic" in letters.values():
        code = "style_cosmetic"
    return Check(name=STYLE_CHECK, passed=code is None, severity="warning", code=code)


def _course_bold_unseen(pdf: dict[str, _LetterStyles], course_bold: frozenset[str]) -> set[str]:
    """Letters the course writes bold whose weight this text layer cannot show: it shows
    no bold anywhere (a font that does not mark bold), and the letter is not known plain
    (a regular font with a bold face, a math italic code point)."""
    if not course_bold or any(s.bold for s in pdf.values()):
        return set()
    return {ch for ch in course_bold if ch in pdf and not pdf[ch].known_plain}


def text_layer_style_mismatch(text_layer: str | None, mathml: str) -> bool | None:
    """Any style difference at all, meaning-level or cosmetic (None: no style info)."""
    verdict = text_layer_style(text_layer, mathml)
    return None if verdict is None else verdict != "match"


def text_layer_similarity(text_layer: str | None, mathml: str) -> float | None:
    """Dice similarity of the symbol bags of the PDF text layer and the MathML.

    None when there is no text layer, or too few symbols in it to judge.
    """
    if not text_layer:
        return None
    expected = _symbol_bag(text_layer)
    if sum(expected.values()) < TEXT_LAYER_MIN_SYMBOLS:
        return None
    got = _mathml_symbols(mathml)
    total = sum(expected.values()) + sum(got.values())
    return 2 * sum((expected & got).values()) / total if total else None


def symbol_dice(text: str, mathml: str) -> float:
    """Dice similarity of the symbol bags of a text and a MathML, with no minimum of symbols
    (`text_layer_similarity` declines to judge a text of fewer than three): 1.0 when neither
    has a letter, digit or Greek letter. For comparing two readings of the same stretch."""
    expected = _symbol_bag(text)
    got = _mathml_symbols(mathml)
    total = sum(expected.values()) + sum(got.values())
    return 2 * sum((expected & got).values()) / total if total else 1.0


def text_layer_symbols_differ(text_layer: str | None, mathml: str) -> bool | None:
    """Do the letters, digits and Greek letters of the PDF text layer and the MathML
    differ at all (as multisets: one wrong digit, one misread Greek letter, a dropped
    variable)? None when there is no text layer or it has no such symbol.

    Stricter than `text_layer_similarity`. On 181 real model answers with a text layer
    (the gold sample, the document eval and two converted documents, 2026-10-08) the
    bags differed for none once accents (modifier letters) were dropped, so a difference
    is rare and worth a decision.
    """
    if not text_layer:
        return None
    expected = _symbol_bag(text_layer)
    if not expected:
        return None
    return expected != _mathml_symbols(mathml)


def not_compared(text_layer: str | None) -> Check:
    """The check written when `text_layer_symbols_differ` has nothing to compare, with why:
    `no_characters`, `unmapped_characters` (private-use, unassigned or replacement
    characters: a font the file gives no mapping for) or `no_usable_characters` (operators,
    punctuation or marks only)."""
    text = (text_layer or "").strip()
    if not text:
        cause = "no_characters"
    elif any(unicodedata.category(c) in ("Co", "Cn", "Cs", "Cc") or c == "�" for c in text):
        cause = "unmapped_characters"
    else:
        cause = "no_usable_characters"
    return Check(name=NOT_COMPARED, passed=True, severity="warning", code=cause)


def text_layer_number_case_checks(text_layer: str | None, mathml: str) -> list[Check]:
    """The two checks the symbol bag cannot make, for a pair whose bags already agree (the
    caller asks `text_layer_symbols_differ` first and passes only a `False`):

    - `equation.text_layer_numbers` / `number_mismatch`: the digits are the same but not
      the numbers (36 for 63, 9.81 for 98.1, 10^23 for 10^32). `text_layer_compare`.
    - `equation.text_layer_case` / `case_mismatch`: the letters are the same but a capital
      is small or the other way round (W/g for w/g, S for s).

    Each is a failed warning with a meaning-level code, like `symbol_mismatch`. A check
    that cannot be made (no number in the text layer, a search past its bound) is left
    out, not passed."""
    checks: list[Check] = []
    numbers = numbers_differ(text_layer, mathml)
    if numbers is not None:
        checks.append(
            Check(
                name="equation.text_layer_numbers",
                passed=not numbers.differ,
                severity="warning",
                code="number_mismatch" if numbers.differ else None,
            )
        )
    if text_layer:
        wrong_case = bool(compare_case(text_layer, mathml))
        checks.append(
            Check(
                name="equation.text_layer_case",
                passed=not wrong_case,
                severity="warning",
                code="case_mismatch" if wrong_case else None,
            )
        )
    return checks


# The accents of a reading against the accents the PDF shows (`accent_differences`). The letter
# bag leaves accents out (they are modifier letters), so a hat or tilde the reading dropped, added
# or changed is no difference to it.
ACCENT_CHECK = "equation.text_layer_accents"
ACCENT_CODE = "accent_mismatch"
# What is compared, by kind and way, is what the measured flags backed up (development parts and
# public corpus files together): the PDF shows a hat or tilde the reading dropped (`DROPPED`), the
# reading has a hat or tilde the PDF does not (`ADDED`), or one kind stands in the place of
# another (`SWAPPED`: tilde for hat, check for breve). A hat and a tilde are one case (the same
# glyphs of the same fonts, read the same way), so the dropped tilde, with one measured flag, a
# real one, stays with the dropped hat's two. Every other kind and way left the check: primes
# (the box does not hold a line's primes), a script l, bars and vector arrows (drawn, not
# characters), dots, acute and grave accents (too few flags, or none).
DROPPED, ADDED, SWAPPED = "dropped", "added", "swapped"
COMPARED_ACCENTS: dict[str, frozenset[str]] = {
    "hat": frozenset({DROPPED, ADDED, SWAPPED}),
    "tilde": frozenset({DROPPED, ADDED, SWAPPED}),
    "breve": frozenset({SWAPPED}),
    "check": frozenset({SWAPPED}),
}


@dataclass(frozen=True)
class AccentDifference:
    kind: str  # "hat", "tilde", "breve", "check"
    pdf: int  # how many of this kind the PDF shows
    reading: int  # how many the reading has


def _accent_counts(text: str) -> Counter[str]:
    return Counter(
        ACCENT_CHARS[ch] for ch in unicodedata.normalize("NFD", text) if ch in ACCENT_CHARS
    )


def _mathml_accents(mathml: str) -> Counter[str]:
    """The accents of a MathML: an over-script accent character on a base that is no operator
    (`\\overset{\\sim}{=}` is no accent), and the accents the letters of its text and
    identifiers carry in themselves ("même", "años" in a `\\text{}`), which the PDF's side counts
    too."""
    root = DET.fromstring(mathml, forbid_dtd=True)
    counts: Counter[str] = Counter()
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] in ("mtext", "mi"):
            counts.update(_accent_counts(node.text or ""))
        if node.tag.rsplit("}", 1)[-1] in ("mover", "munderover") and len(node) >= 2:
            over = single_operator(node[-1])
            kind = OVER_ACCENT.get("".join(over.itertext()).strip()) if over is not None else None
            if kind is not None and single_operator(node[0]) is None:
                counts[kind] += 1
    return counts


def accent_differences(element: Element, mathml: str) -> list[AccentDifference]:
    """Where the accents the PDF shows for this equation and the reading's differ, for the kinds
    and ways of `COMPARED_ACCENTS`. Every kind of accent is counted (a hat, tilde, bar, vector
    arrow, dot, double dot, breve, check, acute, grave), so a kind in the place of another is
    seen whichever the other is; only the compared ones are reported.

    What the PDF shows, of each kind, is the larger of the text's count and the glyphs' count
    under the box (`reading_layer`): a wide hat or tilde of a TeX font reaches the text layer as
    a glyph name that layout turns into the accent character, which the text builder does not
    always keep. Empty when the PDF has no text for the equation."""
    layer = reading_layer(element, mathml)
    if not layer.text:
        return []
    shown = _accent_counts(layer.text)
    glyphs = _accent_counts("".join(char for char, _ in layer.glyphs))
    pdf = {kind: max(shown[kind], glyphs[kind]) for kind in {*shown, *glyphs}}
    reading = _mathml_accents(mathml)
    kinds = sorted({*pdf, *reading})
    lost = [kind for kind in kinds if pdf.get(kind, 0) > reading[kind]]
    gained = [kind for kind in kinds if reading[kind] > pdf.get(kind, 0)]
    out = []
    for kind in lost + gained:
        way = (SWAPPED if gained else DROPPED) if kind in lost else (SWAPPED if lost else ADDED)
        if way in COMPARED_ACCENTS.get(kind, ()):
            out.append(AccentDifference(kind, pdf.get(kind, 0), reading[kind]))
    return out


def accent_check(element: Element, mathml: str) -> Check | None:
    """The failed warning `equation.text_layer_accents` when `accent_differences` finds any;
    None otherwise (a passed check is not written: most equations have no accent)."""
    if not accent_differences(element, mathml):
        return None
    return Check(name=ACCENT_CHECK, passed=False, severity="warning", code=ACCENT_CODE)


# The marks a decoded formula draws against the reading's (`drawn_marks`): brackets, primes,
# products, punctuation and every other character that is no letter, digit or sign the checks
# above compare. Made only against the exact evidence of a complete outline decode.
MARKS_CHECK = "equation.drawn_marks"
MARKS_CODE = "mark_mismatch"


def mark_difference(layer: TextLayer, mathml: str) -> MarkDiff | None:
    """The marks the formula draws and the reading lacks, and the reverse, when the layer is
    a complete decode's evidence the reading was compared with whole: not a layer of typed
    characters, not one a reading reached past the span of (`extended`) or was trimmed to.
    `mathml` is the reading as the character checks compare it (`TextLayer.reading`). None
    when there is nothing to compare; a `MarkDiff` that does not `differ` when the marks agree."""
    if not layer.decoded or layer.extended or not layer.text:
        return None
    return compare_marks(layer.text, mathml)


def marks_check(layer: TextLayer, mathml: str) -> Check | None:
    """`equation.drawn_marks`, passed or failed with `mark_mismatch` (meaning-level), or None
    when `mark_difference` has nothing to compare."""
    diff = mark_difference(layer, mathml)
    if diff is None:
        return None
    return Check(
        name=MARKS_CHECK,
        passed=not diff.differ,
        severity="warning",
        code=MARKS_CODE if diff.differ else None,
    )


@dataclass
class _Candidate:
    """One model attempt (with its fallback) and what the validators made of it."""

    output: EquationOutput | None
    calls: list[ModelCall]
    latex: str = ""
    mathml: str | None = None
    speech: str = ""
    checks: list[Check] = field(default_factory=list)
    confidence: float | None = None
    # `EQUATION_GLYPH_RECONCILE`: the corrections made from the PDF's glyphs (codes of
    # `glyph_reconcile.CODES`), the reading before the first, and the equation number a display
    # had read into its LaTeX (`glyph_reconcile.edge_label`).
    corrections: list[str] = field(default_factory=list)
    model_latex: str | None = None
    label: str | None = None
    # The restyles that changed the reading (`EquationFix.restyled`) and what the reader said
    # differs between the picture and the file's characters (`EquationFix.file_difference`).
    restyled: list[str] = field(default_factory=list)
    file_difference: str | None = None

    @property
    def valid(self) -> bool:
        """LaTeX converted to MathML and no error-level check failed."""
        return self.mathml is not None and not has_errors(self.checks)

    @property
    def usable(self) -> bool:
        return self.output is not None and (not self.output.is_equation or self.valid)


def _convert(latex: str, display: Display) -> tuple[str | None, list[Check]]:
    checks = check_latex(latex)
    if has_errors(checks):
        return None, checks
    try:
        mathml = safe_latex_to_mathml(latex, display)
    except LatexConversionError:
        return None, [*checks, Check(name="latex.converts", passed=False, code="conversion_failed")]
    mathml_checks = check_mathml(mathml)
    checks = [*checks, Check(name="latex.converts", passed=True), *mathml_checks]
    return (None if has_errors(mathml_checks) else mathml), checks


def _speech(mathml: str, spoken: dict[str, str] | None = None) -> tuple[str, Check]:
    try:
        # Without course readings, the one-argument call as before.
        speech = mathml_to_speech(mathml, readings=spoken) if spoken else mathml_to_speech(mathml)
    except SpeechError:
        return "", Check(
            name="speech.generated", passed=False, severity="warning", code="speech_failed"
        )
    code = None if speech else "speech_empty"
    return speech, Check(
        name="speech.generated", passed=code is None, severity="warning", code=code
    )


# A letter's style in the reading differs from the glyphs it covers (italic against upright,
# bold against bold italic, plain against script or double-struck): meaning-level.
GLYPH_STYLE_CODE = "glyph_style_mismatch"
GLYPH_STYLE_CHECK = "equation.glyph_style"


@dataclass(frozen=True)
class TextLayer:
    """The text layer a reading is compared with: the span's text, or the text of the glyphs the
    reading covers when it reaches past the span (`extended`), and the style of each glyph."""

    text: str | None
    glyphs: tuple[Glyph, ...] = ()
    extended: bool = False
    # An outline decode's layer (`GlyphContext.drawn`): the text is the characters the formula
    # is drawn with, typed and decoded, and `fold` pairs a member of each decoded class with the
    # class's character, for the reading (`reading`).
    decoded: bool = False
    fold: tuple[tuple[str, str], ...] = ()

    def reading(self, mathml: str) -> str:
        """The reading as the checks of characters compare it with this layer: each character of
        a decoded class that the PDF draws turned into the class's own, so a drawn bar and a
        reading's divides sign are one. A layer of typed characters leaves the reading as it is."""
        return fold_reading(mathml, self.fold)


def is_decoded(element: Element) -> bool:
    """The element's characters are drawn: its picture is outlines and the decode of them is
    complete (`Element.outline`), and its glyph read (`Element.glyphs`) has them in its span."""
    return (
        element.outline is not None
        and element.outline.complete
        and element.glyphs is not None
        and bool(element.glyphs.drawn)
    )


def evidence(element: Element) -> TextLayer:
    """The characters the PDF gives for this formula, before any reading reaches past them: the
    one source of that evidence. For an element without a complete outline decode it is
    `Element.text` with the span's glyphs, exactly as ever. For one with it, the text is the
    span's characters, typed and decoded, in the order of the page's content stream (`drawn`
    says which are which), and `fold` has the members of each decoded class for the reading
    (a class the PDF also types a member of is left out). The marks at an inline picture's
    edges that are the sentence's (a comma, an unpaired bracket, the hyphen of "x-axis") are
    not in the element: layout put them in the paragraph's text (`layout.outlines.edge_marks`)."""
    context = element.glyphs
    if context is None:
        return TextLayer(element.text)
    span = context.span_glyphs
    if not is_decoded(element):
        return TextLayer(element.text, span)
    pairs = list(zip(span, context.drawn, strict=False))
    typed = {c for (c, _), code in pairs if code == DRAWN_TYPED}
    fold = outline_table.class_fold(set(context.drawn_classes), typed)
    text = bars_as_minus("".join(c for (c, _), _ in pairs))
    return TextLayer(text, span, decoded=True, fold=fold)


def reading_layer(element: Element, mathml: str, base: TextLayer | None = None) -> TextLayer:
    """The text layer to compare `mathml` with: the evidence (`evidence`; `base`, when the caller
    has it already, as the step has after taking an equation number off it), except that an
    inline reading that goes on past the span, as a reading of the line does
    (`equation_line.md`: `T = 2\\pi` boxed, `\\sqrt{m/k}` after it), is compared with the glyphs
    it covers (`extend_text_layer`). Every text-layer check of one reading goes through this,
    the step's, a reviewer's edit (`web.edit_check`) and the review screen's table
    (`web.compare`), so they never disagree about what the PDF says."""
    base = evidence(element) if base is None else base
    context = element.glyphs
    if context is None:
        return base
    if context.before or context.after:
        extent = extend_text_layer(
            base.text,
            base.reading(mathml),
            base.glyphs,
            context.before_glyphs,
            context.after_glyphs,
        )
        if extent is not None:
            fold = base.fold
            if base.decoded:  # the glyphs it took in are typed
                typed = {c for c, _ in extent.glyphs[: extent.before]}
                typed |= {c for c, _ in extent.glyphs[len(extent.glyphs) - extent.after :]}
                fold = tuple((m, c) for m, c in fold if m not in typed and c not in typed)
            return TextLayer(extent.text, extent.glyphs, True, base.decoded, fold)
    return base


# The checks whose sentence names the PDF's text (`web.messages`): said as drawn characters
# when the layer is a decoded outline.
DRAWN_WORDED = frozenset(
    {
        "equation.text_layer",
        "equation.box_ends",
        "equation.text_layer_numbers",
        "equation.text_layer_case",
    }
)


def mark_drawn(checks: list[Check], layer: TextLayer) -> None:
    """Mark the failed checks of `DRAWN_WORDED` as made against drawn characters when the
    layer they compared with is a decoded outline."""
    if layer.decoded:
        checks[:] = [
            c.model_copy(update={"drawn": True}) if c.name in DRAWN_WORDED and not c.passed else c
            for c in checks
        ]


def glyph_style_check(layer: TextLayer, latex: str) -> Check | None:
    """The failed check when a letter's style in `latex` differs from the glyphs of `layer`
    (`text_layer_compare.compare_letter_styles`), else None. Not made for the equation that
    says nothing about styles."""
    if not layer.glyphs or not compare_letter_styles(layer.glyphs, latex):
        return None
    return Check(name=GLYPH_STYLE_CHECK, passed=False, severity="warning", code=GLYPH_STYLE_CODE)


def _evaluate(
    output: EquationOutput | None,
    calls: list[ModelCall],
    element: Element,
    display: Display,
    *,
    course_bold: frozenset[str] = frozenset(),
    spoken: dict[str, str] | None = None,
    reconcile: bool = False,
    first: _Candidate | None = None,
) -> _Candidate:
    """One reading, validated and checked against the PDF. `first`: the cheap model's reading,
    when this is the main model's second one. If it has the same letters and digits as this one,
    a run both leave out at one end of the box is no mismatch, and is said as `BOX_ENDS_CODE`."""
    if output is None:
        return _Candidate(output, calls)
    candidate = _Candidate(output, calls, confidence=output.confidence)
    if not output.is_equation:
        return candidate
    span = element.glyphs.span_glyphs if element.glyphs is not None else ()
    base = evidence(element)  # the characters the PDF gives; an equation number leaves it below
    read = read_latex(output.latex)
    candidate.latex = restyle_bold_italic(read, base.text, span)
    if candidate.latex != read:
        candidate.restyled.append("bold_italic")
    if reconcile and element.glyphs is not None:
        before = candidate.latex
        candidate.latex = glyph_reconcile.restyle_script(candidate.latex, element.glyphs.scr)
        if candidate.latex != before:
            candidate.restyled.append("script")
    if isinstance(output, EquationFromFileOutput) and output.characters_differ:
        candidate.file_difference = output.difference.strip() or "differs"
    if display == "inline":
        candidate.latex = strip_trailing_punctuation(candidate.latex, trailing_marks(base))
        candidate.latex = drop_neighbour_brackets(candidate.latex, base.text)
        candidate.latex = drop_neighbour_marks(candidate.latex, base.text)
    candidate.mathml, candidate.checks = _convert(candidate.latex, display)
    if candidate.mathml is None:
        return candidate
    if reconcile:
        _reconcile(candidate, element, display, base)
        if candidate.label:  # the number is no part of the formula the glyphs are checked against
            base = replace(base, text=glyph_reconcile.without_label(base.text, candidate.label))
    candidate.speech, speech_check = _speech(candidate.mathml, spoken)
    candidate.checks.append(speech_check)
    meaning = False  # a meaning-level difference from the text layer
    mismatch = False  # the strong symbol mismatch: the text layer is no use for signs
    # A crop that holds a picture (outlined maths, an image) holds ink the text layer does not:
    # the characters it has are part of the formula, so they cannot be compared with the whole.
    # Unless the outline decode names every mark of the picture: its characters are then drawn.
    layer = (
        TextLayer(None)
        if equation_images.REASON in element.reasons and not base.decoded
        else reading_layer(element, candidate.mathml, base)
    )
    mathml = layer.reading(candidate.mathml)  # what the checks of characters compare
    trim = (
        trim_text_layer(layer.text, mathml, layer.glyphs)
        if first is not None and not layer.extended and _read_the_same_symbols(first, candidate)
        else None
    )
    if trim is not None:
        layer = TextLayer(trim.text, trim.glyphs)
        candidate.checks.append(
            Check(name=BOX_ENDS_CHECK, passed=False, severity="warning", code=BOX_ENDS_CODE)
        )
    differ = text_layer_symbols_differ(layer.text, mathml)
    if differ is not None:
        similarity = text_layer_similarity(layer.text, mathml)
        mismatch = similarity is not None and similarity < TEXT_LAYER_MISMATCH_BELOW
        # A strong mismatch (likely a hallucination) also lowers the confidence; any
        # other difference in the symbols (a wrong digit, a misread Greek letter) keeps
        # it but still needs a decision.
        symbols = "text_layer_mismatch" if mismatch else ("symbol_mismatch" if differ else None)
        candidate.checks.append(
            Check(
                name=TEXT_LAYER_CHECK,
                passed=symbols is None,
                severity="warning",
                code=symbols,
            )
        )
        if mismatch and similarity is not None:
            # scale towards half confidence as the symbol overlap goes to zero
            candidate.confidence = output.confidence * (0.5 + 0.5 * similarity)
    else:
        candidate.checks.append(not_compared(layer.text))
    if differ is False:
        # The letters and digits agree as multisets: are the numbers the same numbers,
        # and the capitals the same capitals?
        extra = text_layer_number_case_checks(layer.text, mathml)
        candidate.checks.extend(extra)
        meaning = any(not c.passed for c in extra)
    style = text_layer_style_check(
        layer.text,
        mathml,
        regular_letters=element.regular_letters,
        course_bold=course_bold,
    )
    if style is not None:
        candidate.checks.append(style)
        meaning = meaning or style.code in (COURSE_NOTATION_CODE, "style_mismatch")
    # Letter styles the text of the layer cannot show (italic against upright, bold against
    # bold italic): from the glyphs' fonts. Only when the symbols agree and the text-based
    # style check has not asked already.
    if differ is False and (
        style is None or style.code not in (COURSE_NOTATION_CODE, "style_mismatch")
    ):
        glyph_style = glyph_style_check(layer, candidate.latex)
        if glyph_style is not None:
            candidate.checks.append(glyph_style)
            meaning = True
    # Signs and relations: only against a text layer whose letters and digits mostly
    # agree with the transcription (it has some, and no strong mismatch), so a garbled
    # layer or a different equation never adds a sign flag on top.
    signs = compare_signs(layer.text, mathml) if differ is not None and not mismatch else None
    if signs is not None:
        candidate.checks.append(
            Check(
                name="equation.text_layer_signs",
                passed=not signs.mismatch,
                severity="warning",
                code="sign_mismatch" if signs.mismatch else None,
            )
        )
        meaning = meaning or signs.mismatch
    # The marks a complete decode draws (brackets, primes, dots, punctuation): exact, so any
    # difference is meaning-level, with the same gate as the signs.
    marks = marks_check(layer, mathml) if differ is not None and not mismatch else None
    if marks is not None:
        candidate.checks.append(marks)
        meaning = meaning or not marks.passed
    # Chemistry: the species (formulas with their counts, charges and states) and arrows of
    # the text layer against the reading's, in order. Only a text layer with chemistry
    # evidence is asked, and not one the symbol check already found to be another equation.
    species = None if mismatch else compare_species(layer.text, candidate.mathml)
    if species is not None:
        candidate.checks.append(
            Check(
                name="equation.text_layer_species",
                passed=not species.differ,
                severity="warning",
                code="species_mismatch" if species.differ else None,
            )
        )
        meaning = meaning or species.differ
    if meaning and candidate.confidence is not None:
        candidate.confidence *= MEANING_MISMATCH_FACTOR
    candidate.checks.extend(
        glyph_reconcile.NOTES[code].model_copy() for code in dict.fromkeys(candidate.corrections)
    )
    mark_drawn(candidate.checks, base)
    return candidate


def _reconcile(candidate: _Candidate, element: Element, display: Display, base: TextLayer) -> None:
    """Correct a valid reading from the glyphs where they are plain (`glyph_reconcile`, behind
    `Settings.equation_glyph_reconcile`). Each rule that fires re-converts the reading and is kept
    only if the result converts; the checks that follow then compare the corrected reading with
    the PDF, so a correction that is not the PDF's is still flagged. In any doubt, nothing."""
    context = element.glyphs
    if context is None or candidate.mathml is None:
        return
    first = candidate.latex

    def take(latex: str | None, code: str, label: str | None = None) -> None:
        if latex is None or latex == candidate.latex:
            return
        mathml, checks = _convert(latex, display)
        if mathml is None:
            return
        candidate.model_latex = candidate.model_latex or first
        candidate.latex, candidate.mathml, candidate.checks = latex, mathml, checks
        candidate.corrections.append(code)
        if label is not None:
            candidate.label = label

    if display == "inline":
        take(
            glyph_reconcile.drop_unit_past_box(
                candidate.latex,
                candidate.mathml,
                base.text,
                context.span_glyphs,
                context.after_glyphs,
            ),
            glyph_reconcile.UNIT_CODE,
        )
        take(
            glyph_reconcile.keep_slash(
                candidate.latex,
                base.text,
                fraction_bar="fraction bar" in element.reasons,
            ),
            glyph_reconcile.SLASH_CODE,
        )
    else:
        numbered = glyph_reconcile.edge_label(candidate.latex, context.labels.split())
        if numbered is not None:
            take(numbered[0], glyph_reconcile.NUMBER_CODE, numbered[1])
    if candidate.mathml is not None:
        layer = reading_layer(element, candidate.mathml, base)
        take(
            glyph_reconcile.reconcile_symbol(
                candidate.latex, candidate.mathml, layer.text or "", context.tex
            ),
            glyph_reconcile.SYMBOL_CODE,
        )


def _accept_at(candidate: _Candidate, settings: Settings) -> float:
    """The confidence from which this candidate is accepted: the bar of the model that
    wrote it (`Settings.accept_confidence_by_model`), else the common one."""
    model = candidate.calls[-1].model if candidate.calls else None
    return settings.accept_confidence_for(model)


def _needs_escalation(candidate: _Candidate, settings: Settings) -> bool:
    """Ask the main model again when the cheap answer is unsure, unusable, or disagrees
    with the text layer in any way, a cosmetic style difference included: the style rule
    is a heuristic, so a second reading is cheaper than a hidden vector-to-scalar error.
    Only the speech notes do not escalate (they say nothing about the transcription).

    Not when the only reason is a confidence between SKIP_ESCALATION_FROM and the accept
    bar and every check passed (`_band_only`): on the 2026-10 runs the main model's
    second reading gave the same LaTeX for most escalated answers, and that band is where
    the cheap answer is most often right. Such a fix keeps the cheap answer and the usual
    status rules (below the accept bar it is a decision), and says so in `Fix.escalation`.
    """
    if candidate.output is None or candidate.confidence is None:
        return False  # the router already tried the other model as the fallback
    if candidate.calls and candidate.calls[-1].model == settings.main_model:
        return False  # the fallback was the main model: nothing better to ask
    if candidate.output is not None and not candidate.output.is_equation:
        return True  # "not an equation" counts only from the main model (`pipeline.not_equation`)
    if _band_only(candidate, settings):
        return False
    disagrees = any(
        not c.passed and c.code not in SPEECH_CODES and c.code not in glyph_reconcile.CODES
        for c in candidate.checks
    )
    return (
        candidate.confidence < _accept_at(candidate, settings) or not candidate.usable or disagrees
    )


def _owes_main_reading(
    candidate: _Candidate, element: Element, agrees_with_page: bool | None, settings: Settings
) -> bool:
    """The cheap model's usable reading is the only reading: the page pass made no reading of
    the span to compare, and the page witness has none. Accepted as it stands, it would reach a
    student on the cheap model's word alone, so the main model reads it before the tier is
    decided (`transcribe`) and the reading is accepted only on the main model's reading or
    confirmation. This holds when the text layer was compared with it too: that comparison
    checks the letters and digits, not the structure (a stray piece, a fraction put as two
    lines, a script on the wrong symbol pass it). A reading the main model gave or confirmed,
    or that a second reader (page pass, witness) agrees with, is not owed. Nor is a box that
    asks whatever a second reading says (half a fraction)."""
    if candidate.output is None or not candidate.output.is_equation or not candidate.usable:
        return False
    if candidate.calls and candidate.calls[-1].model == settings.main_model:
        return False
    if layout.REASON_HALF_FRACTION in element.reasons:
        return False  # asks anyway (`HALF_FRACTION_CODE`); a second reading cannot show the rest
    return agrees_with_page is None and element.witness_latex is None


def _band_only(candidate: _Candidate, settings: Settings) -> bool:
    """The cheap answer's only reason to be asked again is a confidence in
    [SKIP_ESCALATION_FROM, auto_accept_confidence): it is usable and no check failed
    (a failed speech note counts: with any failed check the old rule applies)."""
    confidence = candidate.confidence
    return (
        confidence is not None
        and SKIP_ESCALATION_FROM <= confidence < _accept_at(candidate, settings)
        and candidate.usable
        and candidate.output is not None
        and candidate.output.is_equation
        and all(c.passed or c.code in glyph_reconcile.CODES for c in candidate.checks)
    )


_SINGLE_BRACED = re.compile(r"([_^])\{(\\[A-Za-z]+|[A-Za-z0-9])\}")


def _canonical(latex: str) -> str:
    """LaTeX without whitespace and without braces around a single symbol after `_` or `^`
    (`d_{0}` and `d_0` are one reading)."""
    return _SINGLE_BRACED.sub(r"\1\2", "".join(latex.split()))


def _read_the_same_symbols(first: _Candidate, second: _Candidate) -> bool:
    """Do two attempts have the same letters and digits? Two models that agree on them are
    what lets a run left out at one end of the box stand (`_evaluate`, `first`)."""
    return (
        first.mathml is not None
        and second.mathml is not None
        and mathml_bag(first.mathml) == mathml_bag(second.mathml)
    )


def _same_reading(first: _Candidate, second: _Candidate) -> bool:
    """Do two attempts transcribe the same thing? Their LaTeX, whitespace and the braces
    around a single script aside."""
    return _canonical(first.latex) == _canonical(second.latex)


def _escalation_outcome(
    first: _Candidate, escalated: _Candidate | None, skipped: bool
) -> str | None:
    """`Fix.escalation`: what the main model's second reading did (None: none was asked)."""
    if escalated is None:
        return "skipped" if skipped else None
    if not escalated.usable or escalated.output is None or not escalated.output.is_equation:
        return "failed"
    if not first.usable or first.output is None or not first.output.is_equation:
        return "changed"
    return "same" if _same_reading(first, escalated) else "changed"


def _page_stream(element: Element) -> list[str] | None:
    """The symbol stream of the page pass's reading of this span; None without one (the
    flag is off, layout found the span alone, or the LaTeX does not convert)."""
    if element.page_status != "span" or not element.page_latex:
        return None
    return page_math.latex_stream(element.page_latex)


def _agrees(candidate: _Candidate, page: list[str] | None) -> bool | None:
    """Does the candidate's reading say what the page pass's does? None when either side
    has no reading to compare."""
    if page is None or not candidate.usable or candidate.mathml is None:
        return None
    if candidate.output is None or not candidate.output.is_equation:
        return None
    stream = page_math.mathml_stream(candidate.mathml)
    return None if stream is None else stream == page


def _lift(candidate: _Candidate) -> None:
    """Two readings agree: raise the confidence to `PAGE_AGREE_CONFIDENCE`, unless a check
    other than a note failed (agreement never overrides the text-layer checks)."""
    failed = [c for c in candidate.checks if triage.asks_check(Kind.EQUATION, c)]
    if (
        candidate.confidence is not None
        and candidate.usable
        and not failed
        and candidate.confidence < PAGE_AGREE_CONFIDENCE
    ):
        candidate.confidence = PAGE_AGREE_CONFIDENCE


def _compare_readings(
    candidate: _Candidate,
    first: _Candidate,
    reread: _Candidate | None,
    page: list[str],
    *,
    asked_main_first: bool,
    lift: bool = True,
) -> None:
    """Record how the final reading stands against the page pass's, and flag it when the
    crop's readings and the page's do not meet (module constants). `lift`: agreement raises
    the confidence (`Settings.page_math_agreement_lift`)."""
    agrees = _agrees(candidate, page)
    if agrees is None:
        return
    if agrees:
        if lift:
            _lift(candidate)
        candidate.checks.append(Check(name=PAGE_READING, passed=True))
        return
    if reread is not None:
        same = (
            first.mathml is not None
            and reread.mathml is not None
            and page_math.mathml_stream(first.mathml) == page_math.mathml_stream(reread.mathml)
        )
        if same or _agrees(first, page):
            # The main model read the crop as the cheap model did (the page pass was the odd
            # one out), or the cheap reading is the page's: the answer stands as it would have.
            candidate.checks.append(Check(name=PAGE_READING_OVERRULED, passed=True))
            return
    elif not asked_main_first or not FLAG_MAIN_DISAGREES:
        return
    candidate.checks.append(
        Check(name=PAGE_READING, passed=False, severity="warning", code=PAGE_READING_CODE)
    )


def _settle_witness(
    element: Element,
    candidate: _Candidate,
    display: Display,
    *,
    course_bold: frozenset[str],
    spoken: dict[str, str] | None,
    reconcile: bool = False,
) -> tuple[_Candidate, tuple[str, Literal["crop", "page_witness"]] | None]:
    """Record how the final reading stands against the page witness's, and settle a
    disagreement: the candidate whose symbols are closer to the glyphs of the extent is the
    proposal, the other is returned as `(latex, source)` for `EquationFix.other_latex`, and
    the fix is a required decision (a failed warning). Agreement adds a passed note."""
    witness = witness_reconcile.reading(element)
    other: tuple[str, Literal["crop", "page_witness"]] | None = None
    usable = (
        candidate.usable
        and candidate.mathml is not None
        and candidate.output is not None
        and candidate.output.is_equation
    )
    if element.witness_status == "added":
        candidate.checks.append(
            Check(name=WITNESS_ADDED, passed=False, severity="warning", code=WITNESS_ADDED_CODE)
        )
    if element.witness_latex is None or not usable or candidate.mathml is None:
        return candidate, other
    if witness is None:  # the extents differ: the readings are of different stretches
        if not witness_reconcile.agrees(element.witness_latex, candidate.mathml, display=display):
            candidate.checks.append(
                Check(
                    name=WITNESS_EXTENT,
                    passed=False,
                    severity="warning",
                    code=WITNESS_EXTENT_CODE,
                )
            )
            other = (element.witness_latex, "page_witness")
        return candidate, other
    if witness_reconcile.agrees(witness, candidate.mathml, display=display):
        candidate.checks.append(Check(name=WITNESS_READING, passed=True))
        return candidate, other
    rival = _evaluate(
        EquationOutput(is_equation=True, latex=witness, confidence=candidate.confidence or 0.5),
        [],
        element,
        display,
        course_bold=course_bold,
        spoken=spoken,
        reconcile=reconcile,
    )
    winner = (
        witness_reconcile.adjudicate(evidence(element).text, candidate.mathml, rival.mathml)
        if rival.usable and rival.mathml is not None
        else "crop"
    )
    if winner == "witness":
        other = (candidate.latex, "crop")
        rival.calls = candidate.calls
        rival.confidence = candidate.confidence
        candidate = rival
    else:
        other = (witness, "page_witness")
    candidate.checks.append(
        Check(name=WITNESS_READING, passed=False, severity="warning", code=WITNESS_MISMATCH_CODE)
    )
    return candidate, other


def _prefer(main: _Candidate, cheap: _Candidate) -> _Candidate:
    """The main model's answer wins unless only the cheap one is usable (or the main
    call produced nothing, for example during an outage)."""
    if main.output is None or (not main.usable and cheap.usable):
        return cheap
    return main


# ----------------------------------------------------------------------- status


def _fix(
    element: Element,
    candidate: _Candidate,
    calls: list[ModelCall],
    display: Display,
    settings: Settings,
) -> Fix:
    def make(
        status: Status, reason: str | None = None, proposal: bool = False, review: Any = None
    ) -> Fix:
        equation = None
        if proposal and candidate.mathml is not None:
            equation = EquationFix(
                latex=candidate.latex,
                mathml=candidate.mathml,
                speech=candidate.speech,
                speech_version=SPEECH_VERSION,
                display=display,
                model_latex=candidate.model_latex if candidate.corrections else None,
                file_difference=candidate.file_difference,
                restyled=candidate.restyled if settings.equation_file_facts else [],
            )
        return Fix(
            element_id=element.id,
            kind=Kind.EQUATION,
            status=status,
            confidence=candidate.confidence,
            equation=equation,
            checks=candidate.checks,
            calls=calls,
            reason=reason,
            review=review,  # None: from the status (waiting -> required)
        )

    output, confidence = candidate.output, candidate.confidence
    if output is None or confidence is None:
        outcome = calls[-1].outcome if calls else "skipped"
        return make(Status.FAILED, f"model_{outcome}")
    if not output.is_equation:
        # The verdict counts when the main model gave it: the box goes back to what the PDF has
        # there (`pipeline.not_equation`). A cheap model's alone (the main one could not be
        # asked again) is a decision.
        if not candidate.calls or candidate.calls[-1].model != settings.main_model:
            candidate.checks.append(
                Check(
                    name="equation.not_equation",
                    passed=False,
                    severity="warning",
                    code=not_equation.UNCONFIRMED_CODE,
                )
            )
        return make(Status.ABSTAINED, "not_equation")
    if not candidate.latex and confidence < settings.abstain_confidence:
        return make(Status.ABSTAINED, "low_confidence")
    if not candidate.valid:
        return make(Status.FAILED, "invalid_latex")
    failed = [c for c in candidate.checks if not c.passed]
    if any(triage.asks_check(Kind.EQUATION, c) for c in failed):
        return make(Status.NEEDS_REVIEW, proposal=True)
    # Notes only, or none: accepted, the notes listed as optional items on the review screen. The
    # model's confidence is not asked about here: it decided whether to read the answer again.
    return make(Status.ACCEPTED, proposal=True, review="optional" if failed else "none")


def transcribe(
    element: Element,
    png: bytes,
    *,
    client: VisionClient,
    settings: Settings,
    context_text: str | None = None,
    line_png: bytes | None = None,
    first_model: str | None = None,
) -> Fix:
    """Transcribe one equation crop (with `line_png`, an inline equation's line with the
    span boxed, read under `LINE_PROMPT_NAME`). Never raises for model or validation problems (they
    become FAILED/ABSTAINED fixes); raises BudgetExceeded when spend is refused.

    `first_model`: the model of the first reading, in place of `_first_model` (a re-read that
    came back empty asks the main model, `web.reread`). The request is the one the main model
    gets from the pipeline itself.

    A bold letter layout found in running text gets its fix without a model call
    (`notation_memory.bold_letter_fix`); with course notation in force, the model gets
    it as fenced context under `NOTATION_PROMPT_NAME` (module docstring)."""
    entries = notation_memory.entries_in_force()
    spoken = notation_memory.readings(entries)
    fixed = notation_memory.bold_letter_fix(element, spoken=spoken)
    if fixed is not None:
        fixed.checks.append(
            Check(name=NOT_COMPARED, passed=True, severity="warning", code=BOLD_LETTER_CAUSE)
        )
        return fixed
    course_bold = notation_memory.course_bold_letters(entries)
    if entries:
        prompt = load_prompt(NOTATION_PROMPT_NAME)
        context_text = notation_memory.notation_context(entries, context_text)
    else:
        prompt = load_prompt(PROMPT_NAME)
    images = [png]
    instructions, version = prompt.text, prompt.version
    # The file's own account of the box, when the setting is on and it has one worth sending
    # (`file_account`): without it the request, its prompt and its reply schema are today's.
    account = file_account.account(element.glyphs) if settings.equation_file_facts else None
    schema: type[EquationOutput] = EquationOutput
    if account is not None:
        file = load_prompt(FILE_PROMPT_NAME)
        instructions = instructions.rstrip("\n") + "\n" + file.text
        version = f"{version}+{file.version}"
        schema = EquationFromFileOutput
    if line_png is not None:
        line = load_prompt(LINE_PROMPT_NAME)
        images.append(line_png)
        instructions = instructions.rstrip("\n") + "\n" + line.text
        version = f"{version}+{line.version}"
    display: Display = element.display or "block"

    def with_account(text: str | None) -> str | None:
        return text if account is None else f"{account}\n\n{text}" if text else account

    def attempt(
        model: str, *, escalation: bool = False, cheap: _Candidate | None = None
    ) -> _Candidate:
        request = VisionRequest(
            step="equation",
            model=model,
            prompt_version=version,
            instructions=instructions,
            images=images,
            context_text=with_account(first_context if not escalation else context_text),
            max_output_tokens=output_limit(model),
            image_detail="high",
            effort=settings.anthropic_effort_equation,
            # the account is data too: the fence's own limit is for the text around the box
            context_limit=None if account is None else FENCE_LIMIT + len(account) + 2,
        )
        if escalation:
            output, calls = _call_once(client, request, schema)
        else:
            output, calls = _call(client, request, schema, settings)
        return _evaluate(
            output,
            calls,
            element,
            display,
            course_bold=course_bold,
            spoken=spoken,
            reconcile=settings.equation_glyph_reconcile,
            first=cheap,
        )

    first_model = first_model or _first_model(element, settings)
    # The text around the equation goes to the main model only when it re-reads a cheap
    # answer (`Settings.equation_context_on_escalation`); course notation always goes.
    first_context = context_text
    if settings.equation_context_on_escalation and first_model != settings.main_model:
        first_context = None if not entries else context_text
    candidate = first = attempt(first_model)
    calls = list(candidate.calls)
    cheap_start = first_model != settings.main_model
    reread: _Candidate | None = None
    page = _page_stream(element)  # the page pass's reading of this span, when it has one
    first_agrees = _agrees(first, page)
    if first_agrees and settings.page_math_agreement_lift:
        _lift(first)
    if cheap_start and (
        _needs_escalation(candidate, settings)
        or first_agrees is False
        or _owes_main_reading(candidate, element, first_agrees, settings)
    ):
        reread = attempt(settings.main_model, escalation=True, cheap=first)
        calls += reread.calls
        candidate = _prefer(reread, candidate)
    if reread is not None and candidate is first:
        # The second reading the cheap answer was owed could not be made (the main model gave
        # nothing usable): the cheap answer stands, and a person is asked about it.
        candidate.checks.append(
            Check(
                name="equation.fallback_reading",
                passed=False,
                severity="warning",
                code=FALLBACK_DECISION_CODE,
            )
        )
    answered_cheaply = not first.calls or first.calls[-1].model != settings.main_model
    skipped = cheap_start and reread is None and answered_cheaply and _band_only(first, settings)
    if skipped:
        # The note rides on the answer that stands, so the review screen can say it was
        # read once; it never makes the fix wait (a note on the closed list).
        candidate.checks.append(
            Check(
                name="equation.single_reading",
                passed=False,
                severity="warning",
                code=SINGLE_READING_CODE,
            )
        )
    if (
        not cheap_start
        and candidate.output is not None
        and first.calls
        and first.calls[-1].model != settings.main_model
    ):
        # The main model was asked first and the router's fallback answered. It is judged as
        # an answer that started cheap (`_needs_escalation`), but it cannot be re-read.
        owed = (
            _needs_escalation(first, settings)
            or first_agrees is False
            or _owes_main_reading(first, element, first_agrees, settings)
        )
        candidate.checks.append(
            Check(
                name="equation.fallback_reading",
                passed=False,
                severity="warning",
                code=FALLBACK_DECISION_CODE if owed else FALLBACK_NOTE_CODE,
            )
        )
    if (
        equation_images.REASON in element.reasons
        and not is_decoded(element)  # every mark of the picture is a character the PDF draws
        and candidate.output is not None
        and candidate.output.is_equation
    ):
        candidate.checks.append(
            Check(
                name="equation.no_text_layer",
                passed=False,
                severity="warning",
                code=NO_TEXT_LAYER_CODE,
            )
        )
    if page is not None:
        _compare_readings(
            candidate,
            first,
            reread,
            page,
            asked_main_first=not cheap_start,
            lift=settings.page_math_agreement_lift,
        )
    other: tuple[str, Literal["crop", "page_witness"]] | None = None
    if element.witness_latex is not None or element.witness_status is not None:
        candidate, other = _settle_witness(
            element,
            candidate,
            display,
            course_bold=course_bold,
            spoken=spoken,
            reconcile=settings.equation_glyph_reconcile,
        )
    if layout.REASON_HALF_FRACTION in element.reasons:
        candidate.checks.append(
            Check(
                name="equation.region",
                passed=False,
                severity="warning",
                code=HALF_FRACTION_CODE,
            )
        )
    if (
        candidate.usable
        and candidate.mathml is not None
        and candidate.output is not None
        and candidate.output.is_equation
    ):
        # After the second-reading decision, so a failed accent check asks the main model for
        # nothing; before `_fix`, so it holds the fix for a decision on every acceptance path.
        accent = accent_check(element, candidate.mathml)
        if accent is not None:
            candidate.checks.append(accent)
    if candidate.label and not element.equation_label:
        # The number a display had read into its LaTeX is its number (`glyph_reconcile.edge_label`).
        element.equation_label = candidate.label
    fix = _fix(element, candidate, calls, display, settings)
    outcome = _escalation_outcome(first, reread, skipped)
    if outcome is not None:
        fix = fix.model_copy(update={"escalation": outcome})
    if other is not None and fix.equation is not None:
        fix = fix.model_copy(
            update={
                "equation": fix.equation.model_copy(
                    update={"other_latex": other[0], "other_source": other[1]}
                )
            }
        )
    # Second automated check, shadow mode (ADR 0005): records P(meaning_changing) for the
    # final proposal and the cheap answer before escalation; changes nothing else.
    from readablestem.pipeline import equation_shadow

    escalated_from = first.latex if first is not candidate and first.valid else None
    return equation_shadow.record(
        fix,
        png,
        client=client,
        settings=settings,
        cheap_latex=escalated_from,
        facts=(
            file_account.account(element.glyphs, beside=True)
            if settings.equation_file_facts
            else None
        ),
    )
