"""pipeline.inline_text: links, runs and passage languages in the output.

Offsets are into the element's stored text, inline markers included. Links are written
outermost and never wrap an inline equation; spans that start or end inside a marker, reach
past the text or overlap are skipped. Text without links is written exactly as before.
"""

from __future__ import annotations

import re

from readablestem.core.types import (
    Element,
    Kind,
    Link,
    Run,
    ScriptRun,
    inline_marker,
)
from readablestem.pipeline import inline_text
from readablestem.pipeline.inline_text import passage_attrs, render_inline_text

MATHS = '<math display="inline"><mi>v</mi></math>'


def paragraph(text: str, **kw) -> Element:
    return Element(id="p1-e0", kind=Kind.PARAGRAPH, page=0, bbox=(72, 72, 500, 100), order=0,
                   text=text, **kw)  # fmt: skip


def maths(element_id: str) -> str | None:
    return MATHS if element_id == "p1-e1" else None


class Styles:
    def __init__(self) -> None:
        self.added: dict[str, str] = {}

    def __call__(self, name: str, css: str) -> None:
        self.added.setdefault(name, css)


def html(element: Element, styles: Styles | None = None) -> str:
    return render_inline_text(
        element.text or "", element=element, equation=maths, add_style=styles or Styles()
    )


def uri(start: int, end: int, href: str = "https://example.org/a") -> Link:
    return Link(start=start, end=end, kind="uri", href=href)


def to(start: int, end: int, target: str = "p1-e5", kind: str = "crossref") -> Link:
    return Link(start=start, end=end, kind=kind, target_id=target)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- links


def test_a_web_link_keeps_its_visible_text():
    text = "Read the course syllabus first."
    element = paragraph(text, links=[uri(9, 24)])
    assert html(element) == 'Read the <a href="https://example.org/a">course syllabus</a> first.'


def test_an_unsafe_href_never_reaches_the_output():
    # The model refuses one; a stored result edited by hand could still hold one.
    link = uri(0, 4).model_construct(start=0, end=4, kind="uri", href="javascript:alert(1)")
    internal = to(5, 9).model_construct(start=5, end=9, kind="crossref", target_id='x" onclick')
    stored = paragraph("Open this now").model_copy(update={"links": [link, internal]})
    assert html(stored) == "Open this now"


# --------------------------------------------------------------------------- language


def test_a_passage_language_is_an_attribute_of_its_block():
    assert passage_attrs(paragraph("Bonjour.", lang="fr")) == ' lang="fr"'
    assert passage_attrs(paragraph("Hello.")) == ""
    # A stored value that is not a well-formed tag is left out (the model only checks
    # the shape loosely).
    assert passage_attrs(paragraph("x", lang="en-a")) == ""


# ------------------------------------------------------------------ raised and lowered text


def script(start: int, end: int, kind: str) -> ScriptRun:
    return ScriptRun(start=start, end=end, kind=kind)  # type: ignore[arg-type]


def test_script_runs_are_written_as_sup_and_sub():
    text = "H2O and Na+ and g/cm3"
    element = paragraph(
        text, script_runs=[script(1, 2, "sub"), script(10, 11, "sup"), script(20, 21, "sup")]
    )
    assert html(element) == "H<sub>2</sub>O and Na<sup>+</sup> and g/cm<sup>3</sup>"


# --------------------------------------------------------------------------- struck text


def test_struck_text_is_written_as_del_and_said_as_deleted():
    # F-509: the meaning must not depend on a screen reader announcing <del>.
    text = f"Midterm on October 3 October 10, see {inline_marker('p1-e1')} and the notes."
    start, marker = text.index("October 3"), text.index(inline_marker("p1-e1"))
    element = paragraph(
        text,
        links=[uri(0, 7)],
        runs=[
            Run(start=start, end=start + 9, kind="deleted"),
            Run(start=marker, end=text.index(" and"), kind="deleted"),  # an equation
        ],
    )
    styles = Styles()
    out = html(element, styles)
    said = '<span class="visually-hidden readablestem">deleted: </span><del>{}</del>' + (
        '<span class="visually-hidden readablestem"> end deleted</span>'
    )
    # The struck run is said once; the words stay as they were.
    assert out.startswith('<a href="https://example.org/a">Midterm</a> on ')
    assert said.format("October 3") + " October 10, see " + said.format(MATHS) in out
    assert out.count("deleted: ") == 2 and out.endswith(" and the notes.")
    assert inline_text.DELETED_CLASS in styles.added
    # Without struck runs the text is written exactly as before, with no rule added.
    unmarked = Styles()
    assert html(paragraph(text, links=[uri(0, 7)]), unmarked) == (
        f'<a href="https://example.org/a">Midterm</a> on October 3 October 10, see {MATHS}'
        " and the notes."
    )
    assert unmarked.added == {}


def test_the_one_choice_that_is_bold_is_said_as_marked():
    """An answer key marks its answers by bold alone, which no screen reader says."""

    def said(text: str, bold: str) -> str:
        start = text.index(bold)
        run = Run(start=start, end=start + len(bold), kind="strong")
        return re.sub(r"<[^>]*>", "", html(paragraph(text, runs=[run])))

    assert said("T F: Buses are fixed.", "F") == "T marked: F end marked: Buses are fixed."
    assert said("(Yes / No)", "Yes") == "(marked: Yes end marked / No)"
    assert said("Is it A B C D", "C") == "Is it A B marked: C end marked D"
    assert (
        said("(TRUE) (FALSE) All of it", "(TRUE)") == "(marked: TRUE end marked) (FALSE) All of it"
    )
    assert said("True or false: it moves.", "false: it moves.") == (
        "True or marked: false end marked: it moves."
    )
    assert said("Hits: increase / no change / decrease.", "no change") == (
        "Hits: increase / marked: no change end marked / decrease."
    )
    for text, bold in (
        ("T F: Circle one.", "T F"),
        ("Yes, no trouble.", "Yes"),
        ("L. A law", "L."),
        ("F T F F T", "T"),  # a row of a truth table
        ("Score: 8/10", "8"),
        ("at 5 m/s", "s"),
        ("the input/output ratio", "output"),
    ):
        assert said(text, bold) == text
