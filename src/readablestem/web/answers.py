"""The answers of the review screen's question about an equation: one row for each, with what
students would hear if it is chosen, the words that differ marked, and the button that chooses it
(templates/review_split.html). The buttons post what they always did (`Answer.kind` names the
form); only the readings beside them are worked out here, from the product's own speech."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from markupsafe import Markup

from readablestem.web.compare import Suggestion
from readablestem.web.listen import speakable
from readablestem.web.reading_chips import Chip, OtherReading, say
from readablestem.web.speech_diff import Segment, SpokenDiff, compare_readings


@dataclass(frozen=True)
class Answer:
    heading: str  # "With a bold d"
    kind: str  # "suggest", "accept", "other" or "chip": the form its button posts; "": no button
    said: list[Segment] = field(default_factory=list)  # empty: it has no reading in words
    button: str = ""
    main: bool = False  # the one filled button of the question
    latex: str = ""  # "chip": the equation it posts
    mathml: Markup | None = None  # one of two readings: drawn in its own row
    note: str = ""  # what choosing it means for students, when that needs saying
    made: bool = False  # the answer a decided equation has
    plain: bool = False  # the letter without its style: its words are marked, but not set bold

    @property
    def what(self) -> str:
        """What its Play button says it plays."""
        return self.heading[:1].lower() + self.heading[1:]


def _segments(text: str) -> list[Segment]:
    return [Segment(text)] if text else []


def _against(reading: str, now: str) -> list[Segment]:
    """`reading` with the words that differ from what the student page has now."""
    return compare_readings(reading, now).said if reading and now else _segments(reading)


def equation_answers(
    *,
    speech: str,
    display: str,
    mathml: Markup | None,
    accept: str,  # the words of the button that keeps what the student page has; "": none
    decided: str,  # a decided equation: how it was decided
    changes_meaning: bool,
    suggestion: Suggestion | None,
    other: OtherReading | None,
    instead: Sequence[Chip],
    spoken: SpokenDiff | None,
) -> list[Answer]:
    now = speakable(speech)
    kept = spoken.said if spoken is not None and now else _segments(now)
    if other is not None:
        reading = speakable(other.speech)
        first = Answer(
            "Version A: on the student page now",
            "accept" if accept else "",
            _against(now, reading),
            "Keep version A" if accept else "",
            mathml=mathml,
        )
        second = Answer(
            "Version B: the other reading",
            "other",
            _against(reading, now),
            "Use version B",
            mathml=other.mathml,
        )
        return [first, second]
    if suggestion is not None:
        style = f"{suggestion.style} {suggestion.letter}"
        reading = speakable(say(suggestion.latex, display))
        fixed = Answer(
            f"With a {style}", "suggest", _against(reading, now), suggestion.label, main=True
        )
        if not accept:
            return [fixed]
        stays = Answer(
            f"With a {suggestion.now} {suggestion.letter}",
            "accept",
            _against(now, reading),
            suggestion.keep,
            plain=True,
        )
        return [fixed, stays]
    if decided or not accept:
        made = Answer(decided or "As it is now", "", kept, made=bool(decided))
        return [made] if now or decided else []
    keep = "Keep it as it is"
    rows = [
        Answer(
            "As it is now",
            "accept",
            _against(now, speakable(instead[0].speech)) if instead else kept,
            keep if changes_meaning else accept,
            main=not (changes_meaning or instead),
            note=f"{keep}: students get the different meaning." if changes_meaning else "",
        )
    ]
    for chip in instead:
        reading = speakable(chip.speech)
        rows.append(
            Answer(
                f"With “{chip.name}”",
                "chip",
                _against(reading, now),
                f"Use “{chip.name}”",
                latex=chip.latex,
            )
        )
    return rows
