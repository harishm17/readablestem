"""The student file's title (T1-7) and contact line (T1-17), as the assembler writes them."""

from __future__ import annotations

import base64
import io
import re

import pytest

from readablestem.core.types import Element, Fix, HeadingFix, Kind, Status
from readablestem.pipeline import assemble, html_checks

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def _heading(eid: str, order: int, text: str, level: int) -> tuple[Element, Fix]:
    element = Element(
        id=eid, kind=Kind.HEADING, page=0, bbox=(0, 0, 10, 10), order=order, text=text
    )
    fix = Fix(
        element_id=eid,
        kind=Kind.HEADING,
        status=Status.ACCEPTED,
        confidence=0.9,
        heading=HeadingFix(level=level, text=text),
    )
    return element, fix


def render(title, headings=(("Contents", 2),), **kw) -> str:
    pairs = [_heading(f"p1-e{i}", i, text, level) for i, (text, level) in enumerate(headings)]
    return assemble.render_html(
        title=title,
        lang="en",
        elements=[e for e, _ in pairs],
        fixes=[f for _, f in pairs],
        crops={},
        **kw,
    )


def title_of(html: str) -> str:
    match = re.search(r"<title>(.*?)</title>", html)
    assert match
    return match.group(1)


def test_a_title_the_instructor_set_is_used_as_typed_and_becomes_the_top_heading():
    html = render("1 Derivatives", title_set=True)
    assert title_of(html) == "1 Derivatives"
    content = re.sub(r'<section id="checked-notice".*?</section>\n', "", html, flags=re.S)
    assert re.search(r"<main>\n<h1 [^>]*>1 Derivatives</h1>\n<h2", content)  # after the notice
    assert html_checks.static_checks(html)


def headings_of(html: str) -> list[tuple[int, str]]:
    return [(int(m.group(1)), m.group(2)) for m in re.finditer(r"<h([1-6])[^>]*>(.*?)</h", html)]


SLIDES = (("Motion", 1), ("Position", 2), ("Constant acceleration", 1), ("Velocity graph", 1))


def test_slide_titles_are_h2_under_the_one_h1_the_document_title():
    """T3-13: a file with a top-level heading per slide has one h1, the title."""
    html = render("Kinematics slides", headings=SLIDES)
    assert headings_of(html) == [
        (1, "Kinematics slides"),
        (2, "Motion"),
        (3, "Position"),
        (2, "Constant acceleration"),
        (2, "Velocity graph"),
    ]
    assert html.count("<h1") == 1 and title_of(html) == "Kinematics slides"
    assert html_checks.static_checks(html)


@pytest.mark.parametrize(
    ("title", "headings", "h1"),
    [
        # The title is the first heading: that heading is the h1, said once.
        ("Kinematics", (("1 Kinematics", 1), ("Position", 2), ("Forces", 1)), "1 Kinematics"),
        ("Physics notes", (("Motion", 1), ("Forces", 1)), "Physics notes"),
    ],
    ids=["equal", "several"],
)
def test_the_title_is_one_h1_said_once_in_every_output(title, headings, h1):
    """SW6c (F-255, F-568): exactly one H1, the page's title, and the title is the text of
    exactly one heading in the page, the Word file, the EPUB and the Listen transcript."""
    from readablestem.pipeline import export_docx, export_epub
    from readablestem.web import documents, listen

    html = render(title, headings=headings)

    def words(text: str) -> list[str]:  # "1 Kinematics" and "KINEMATICS." are one title
        return re.findall(r"[a-z]+", text.casefold())

    def said(texts: list[str]) -> int:
        return sum(words(text) == words(h1) for text in texts)

    page = headings_of(html)
    assert [level for level, _ in page].count(1) == 1 and said([t for _, t in page]) == 1
    content = export_epub.export_epub(html).content
    book = headings_of(content)
    assert [level for level, _ in book].count(1) == 1 and said([t for _, t in book]) == 1
    heard = [i for i in listen.build_transcript(html) if i.role.startswith("Heading level ")]
    assert [i.role for i in heard].count("Heading level 1") == 1
    assert said([i.text for i in heard]) == 1
    if export_docx.available():  # the Word file's title as the download names it
        import docx

        made = export_docx.export_docx(html, title=documents.display_title(title, "notes.pdf"))
        styled = [(p.style.name, p.text) for p in docx.Document(io.BytesIO(made.data)).paragraphs]
        named = [text for style, text in styled if style == "Title" or "Heading" in style]
        assert [style for style, _ in styled].count("Heading 1") == 1 and said(named) == 1
    assert title_of(html) == h1  # the page title is the H1's text


def test_a_chosen_title_is_escaped():
    html = render('Forces <script>x</script> & "more"', title_set=True)
    assert "<script>x" not in html
    assert title_of(html) == "Forces &lt;script&gt;x&lt;/script&gt; &amp; &quot;more&quot;"


def footer(html: str) -> str:
    """The student note, which holds the contact line (inside `<main>`, after the content)."""
    return html[html.index('<section id="about-conversion"') :]


def test_an_email_contact_line_is_a_mailto_link_in_the_footer():
    html = render("Physics notes", contact="prof.lee@example.edu")
    assert (
        "tell your instructor: "
        '<a href="mailto:prof.lee@example.edu?subject=Physics%20notes%3A%20a%20problem%20with'
        '%20this%20document">Email your instructor about this document</a> '
        "(prof.lee@example.edu).</p>" in footer(html)
    )
    assert all(c.passed for c in html_checks.static_checks(html))


@pytest.mark.parametrize(
    "contact",
    [
        "javascript:alert(1)",
        "https://" + "a" * 400 + ".edu",
    ],
)
def test_anything_that_is_not_an_email_or_web_address_is_left_out(contact):
    html = render("T", contact=contact)
    assert f"<p>{assemble.CONTACT}</p>" in footer(html)
    assert "<script>x" not in html and "javascript:" not in html


# --------------------------------------------------------------------------- not-converted notes


def unconverted(contact, audience=assemble.STUDENT) -> str:
    """Two pages; an equation on page 2 that could not be converted, with text we must not
    send anywhere."""
    heading, fix = _heading("p1-e0", 0, "Motion", 1)
    equation = Element(
        id="p2-e1", kind=Kind.EQUATION, page=1, bbox=(72, 100, 172, 120), order=2,
        text="SECRET = mc2", equation_label="(7)",
    )  # fmt: skip
    failed = Fix(element_id="p2-e1", kind=Kind.EQUATION, status=Status.FAILED, reason="refused")
    return assemble.render_html(
        title="Physics notes",
        title_set=True,
        lang="en",
        elements=[heading, equation],
        fixes=[fix, failed],
        crops={"p2-e1": PNG},
        contact=contact,
        audience=audience,
    )


def instructor_links(html: str) -> list[str]:
    return re.findall(
        r'<a href="(mailto:[^"]+)">Email your instructor about this equation</a>', html
    )
