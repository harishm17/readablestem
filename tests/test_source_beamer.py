"""Beamer decks as LaTeX source (`FEATURE_BEAMER_SOURCE`): a frame is a section with its title as a
heading; an overlay step is left out when everything on it is also on the frame's last step, and
kept as "(step 1 of 2)" when it shows something the last step does not (the slide-deck rule of the
PDF path, docs/layout.md "Slide decks").

The grouping runs on XHTML written by hand (no LaTeXML needed). The spike on the five decks in
tests/fixtures/source/beamer/ runs the real LaTeXML in the real sandbox and is skipped without
them."""

from __future__ import annotations

from pathlib import Path

import pytest

from readablestem.config import get_settings
from readablestem.core.types import Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.source import envelope, intake
from readablestem.source import ltx_reader as reader
from readablestem.source.convert import convert_source
from source_support import FIXTURES, make_zip, needs_latexml, png_bytes

XHTML = "http://www.w3.org/1999/xhtml"
DECKS = ("kinematics", "circuits", "calculus", "mechanics", "chemistry")
DECK = "\\documentclass{beamer}\n\\begin{document}\n\\begin{frame}x\\end{frame}\n\\end{document}"


def page(body: str) -> bytes:
    return (
        f'<?xml version="1.0"?><html xmlns="{XHTML}" lang="en"><head/><body>{body}</body></html>'
    ).encode()


def slide(frame: str, step: int, title: str, body: str) -> str:
    return (
        f'<div id="{frame}.slide{step}" class="ltx_slide">'
        f'<h2 class="ltx_title ltx_frame_title ltx_title_slide">{title}</h2>{body}</div>'
    )


def para(text: str) -> str:
    return f'<div class="ltx_para"><p class="ltx_p">{text}</p></div>'


def covered(text: str) -> str:
    return f'<span class="ltx_inline-block ltx_covered"><span class="ltx_p">{text}</span></span>'


def read(body: str, tmp_path: Path) -> reader.Reading:
    return reader.read(page(body), tmp_path, beamer=True)


def texts(result: reader.Reading) -> list[str]:
    return [e.text or "" for e in result.elements]


def test_a_frame_with_one_step_is_a_heading_and_its_content(tmp_path):
    result = read(slide("F1", 1, "Velocity", para("v is x over t.")), tmp_path)
    assert texts(result) == ["Velocity", "v is x over t."]
    heading = result.fixes[result.elements[0].id].heading
    assert heading is not None and heading.level == 2


def test_the_steps_of_a_pause_build_leave_only_the_last(tmp_path):
    body = (
        slide("F1", 1, "Rules", para(f"One. {covered('Two.')} {covered('Three.')}"))
        + slide("F1", 2, "Rules", para("One. " + covered("Three.") + " Two."))
        + slide("F1", 3, "Rules", para("One. Two. Three."))
    )
    result = read(body, tmp_path)
    assert [e.kind for e in result.elements] == [Kind.HEADING, Kind.PARAGRAPH]
    assert texts(result) == ["Rules", "One. Two. Three."]


def test_covered_text_is_never_written(tmp_path):
    result = read(slide("F1", 1, "T", para(f"Seen. {covered('Hidden.')}")), tmp_path)
    assert "Hidden" not in " ".join(texts(result))
    invisible = (
        '<span class="ltx_inline-block ltx_invisible"><span class="ltx_p">Ghost.</span></span>'
    )
    assert "Ghost" not in " ".join(texts(read(slide("F1", 1, "T", para(invisible)), tmp_path)))


def test_a_step_that_shows_something_the_last_step_does_not_is_kept_with_its_number(tmp_path):
    body = (
        slide("F1", 1, "Idea", para("Base."))
        + slide("F1", 2, "Idea", para("Base.") + para("Only on step two."))
        + slide("F1", 3, "Idea", para("Base.") + para("Last."))
    )
    result = read(body, tmp_path)
    headings = [e.text for e in result.elements if e.kind is Kind.HEADING]
    assert headings == ["Idea (step 2 of 3)", "Idea"]
    assert "Only on step two." in texts(result) and "Last." in texts(result)
    assert texts(result).count("Base.") == 2  # once for the kept step, once for the last


def test_two_frames_are_two_groups_whatever_their_steps(tmp_path):
    body = (
        slide("F1", 1, "A", para("Same."))
        + slide("F1", 2, "A", para("Same."))
        + slide("F2", 1, "B", para("Same."))
    )
    assert [e.text for e in read(body, tmp_path).elements if e.kind is Kind.HEADING] == ["A", "B"]


def test_sections_are_the_top_level_and_frames_sit_below_them(tmp_path):
    def heading(tag: str, kind: str, text: str) -> str:
        return (
            f'<{tag} class="ltx_title ltx_title_{kind}">'
            f'<span class="ltx_tag">1 </span>{text}</{tag}>'
        )

    body = (
        '<h1 class="ltx_title ltx_title_document">Deck</h1>'
        + slide("F0", 1, "Before sections", para("a"))
        + heading("h2", "section", "Part")
        + slide("S1.F1", 1, "In the part", para("b"))
        + heading("h3", "subsection", "Detail")
        + slide("S1.SS1.F1", 1, "In the detail", para("c"))
    )
    result = read(body, tmp_path)
    levels = {
        e.text: result.fixes[e.id].heading.level  # type: ignore[union-attr]
        for e in result.elements
        if e.kind is Kind.HEADING
    }
    assert levels == {
        "Deck": 1,
        "Before sections": 2,
        "Part": 1,
        "In the part": 2,
        "Detail": 2,
        "In the detail": 3,
    }
    assert result.title == "Deck"


# --------------------------------------------------------------------------- intake


def test_a_deck_is_refused_unless_the_switch_is_on():
    with pytest.raises(intake.SourceRefused) as raised:
        intake.inspect("a.tex", DECK.encode())
    assert raised.value.code == "source_beamer"
    info = intake.inspect("a.tex", DECK.encode(), beamer_ok=True)
    assert info.beamer and info.pages == 1


# --------------------------------------------------------------------------- the spike


def deck_blob(name: str) -> bytes:
    text = (FIXTURES / "beamer" / f"{name}.tex").read_text()
    files = {f"{name}.tex": text, "circuit.png": png_bytes()}
    return envelope.wrap("zip", f"{name}.zip", f"{name}.tex", make_zip(files))


@pytest.fixture
def beamer_on(monkeypatch):
    monkeypatch.setenv("FEATURE_BEAMER_SOURCE", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# What LaTeXML wrote for the fixture decks (latexml.out): the Beamer binding's own complaints.
BINDING = (
    "Error:malformed:ltx:titlepage <ltx:titlepage> isn't allowed in <ltx:g> at deck.tex; line 8",
    "Error:malformed:ltx:item <ltx:item> isn't allowed in <ltx:inline-block> at deck.tex; line 18",
    "Error:malformed:ltx:itemize Closing </ltx:itemize> whose open descendents do not auto-close"
    " at deck.tex; line 18 col 0",
    "Error:malformed:ltx:inline-block Attempt to close </ltx:inline-block>, which isn't open"
    " at deck.tex; line 18 col 0",
    "Error:malformed:ltx:slidesequence <ltx:slidesequence> isn't allowed in <ltx:slidesequence>"
    " at String; line 0 col 0",
    "Error:unexpected:\\end{beamer@frame} Can't close environment beamer@frame;"
    " at deck.tex; line 6 col 0",
)


@needs_latexml
@pytest.mark.parametrize("name", DECKS)
def test_the_spike_decks_convert_with_no_unknown_command(name, beamer_on):
    result = convert_source(
        deck_blob(name), settings=get_settings(), client=FakeVisionClient()
    ).result
    assert result.origin == "beamer"
    assert not [n for n in result.notices if n.code == "source_error"]  # no frame hit an error
    report = result.source_report  # and the reader read every frame whole
    assert report is not None and (report.unread_words, report.unread_pictures) == (0, 0)
    headings = [e for e in result.elements if e.kind is Kind.HEADING]
    assert len(headings) >= 3
    assert "web version of a LaTeX slide deck" in result.html
    assert all(f.status is Status.ACCEPTED for f in result.fixes if f.kind is not Kind.FIGURE)
