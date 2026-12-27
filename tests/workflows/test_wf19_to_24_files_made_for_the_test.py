"""WF19 and WF22. Files made for the test, uploaded as the owner and read where a
person reads them: the job page and its checks, the page picture and the student's file.

Nothing here comes from the corpus. Each file is built by `builders` or by a function below,
and its model answers are not recorded: a step that needs one carries on without it, as it
does in production when a model fails, so what is read is what a person gets then. One test
a walk, and it holds what the walk found that works; what it found that does not is in the
register (F-505, F-509, F-511, F-515, F-541).

Not walked here, and why: WF20 (the page check was removed in wave 18: it ran in no job) and
WF21 (the offer, its price and the choice are read by
`tests/test_web_image_pages_option.py`; reading the pages needs a recorded model answer).
"""

from __future__ import annotations

import io
from collections.abc import Callable

import harness
import pymupdf
import pytest
from builders import load

pytestmark = pytest.mark.workflow

READY = "Converted"
WITH_NOTES = "Converted, with notes to read"


@pytest.fixture(scope="module")
def made(site: harness.ReplaySite) -> Callable[[str, bytes], str]:
    """Converts a file once for the whole module and gives its job's id."""
    done: dict[str, str] = {}

    def convert(name: str, data: bytes) -> str:
        if name not in done:
            done[name] = site.convert_file(name, data)
        return done[name]

    return convert


def student_text(site: harness.ReplaySite, job_id: str) -> str:
    return harness.words(site.student_file(job_id).xpath("//main")[0])


def state(site: harness.ReplaySite, job_id: str) -> str:
    """The state the documents list tells for the job."""
    (badge,) = site.page("/app").xpath(
        f'//a[@id="doc-{job_id}"]/ancestor::tr[1]//*[contains(@class, "status-badge")]'
    )
    return harness.words(badge)


# ------------------------------------------------------------------------------------- WF19


def test_wf19_hidden_text_is_left_out_and_counted_and_a_sideways_page_is_read_upright(
    site: harness.ReplaySite, made: Callable[[str, bytes], str]
) -> None:
    files = load()
    hidden = made("invisible-text.pdf", files["invisible-text.pdf"].make())
    text = student_text(site, hidden)
    marks = ("WHITE", "TINY:", "MICRO", "MODE3", "OFFPAGE2", "BLACKONBLACK", "NEARWHITE")
    assert [mark for mark in marks if mark in text] == []
    assert "LIGHTGREY" in text  # grey 0.75 can be read by a sighted person: it stays
    assert "Name the two layers of the membrane" in text
    assert [n for n in site.result(hidden).notices if n.code == "hidden_text_ignored"]
    links = site.page(f"/jobs/{hidden}").xpath(
        '//main//ul[contains(@class, "check-list")]//a[starts-with(@href, "/jobs/")]/@href'
    )
    assert links
    for link in links:
        assert site.browser.get(link, follow_redirects=True).status_code == 200, link

    turned = made("sideways-no-rotate.pdf", files["sideways-no-rotate.pdf"].make())
    picture = site.browser.get(f"/jobs/{turned}/pages/2.png")
    assert picture.status_code == 200
    shown = pymupdf.Pixmap(io.BytesIO(picture.content))
    assert shown.width > shown.height  # the landscape page, upright
    text = student_text(site, turned)
    assert "Its first sentence must be read upright" in text
    assert text.index("Week 1") < text.index("Week 8")

    # F-541: what a reviewer wrote on the page is read as notes, the pen and the pushpins are
    # no figures, and the attached files are named, not converted.
    marked = made("annotations.pdf", files["annotations.pdf"].make())
    text = student_text(site, marked)
    for note in (
        "Note on the page: Safety first: this step is graded.",
        "Note on the page: Correction: use 30 mL, not 25 mL. The 25 is a typo.",
        "Note on the page: Not 40: use 37 degrees.",
    ):
        assert note in text
    assert "Answer key: the colour turns blue" not in text  # a hidden annotation stays hidden
    found = {n.code: n for n in site.result(marked).notices}
    assert found["annotations_read"].count == 3 and "Moved to May 8" in text
    assert sorted(found["attachments_not_converted"].names) == [
        "buffer_datasheet.txt",
        "rubric.txt",
    ]
    page = harness.words(site.page(f"/jobs/{marked}").xpath("//main")[0])
    assert "buffer_datasheet.txt" in page and "rubric.txt" in page


def test_wf19_a_file_cut_off_is_not_ready_until_the_owner_answers_and_the_student_is_told_always(
    site: harness.ReplaySite, made: Callable[[str, bytes], str]
) -> None:
    """F-505. A six-page PDF cut in the middle opens only after repair, with pages 4 to 6 empty:
    the page asks before it says "Converted", and the student file says the pages are not
    there before and after the owner continues. A file with a damaged cross-reference table
    that repairs with content on every page asks nothing."""
    files = load()
    cut = made("truncated.pdf", files["truncated.pdf"].make())
    assert state(site, cut) not in {READY, WITH_NOTES}
    page = harness.words(site.page(f"/jobs/{cut}").xpath("//main")[0])
    assert "looks cut off" in page and "Continue with pages 1 to 3" in page
    assert "Every part the tool found was converted" not in page
    told = "pages 4 to 6 of the original pdf are empty"
    assert told in student_text(site, cut).lower()

    sent = site.browser.post(
        f"/jobs/{cut}/cut-off", data={"csrf_token": harness.token(site.browser, f"/jobs/{cut}")}
    )
    assert sent.status_code == 303
    site.page(f"/jobs/{cut}/review")
    assert state(site, cut) == WITH_NOTES  # may be shared, but never plain "Converted"
    page = harness.words(site.page(f"/jobs/{cut}").xpath("//main")[0])
    assert "Pages 4 to 6 of the PDF are empty" in page and "Every part the tool found" not in page
    assert told in student_text(site, cut).lower()

    repaired = made("xref-damaged.pdf", files["xref-damaged.pdf"].make())
    site.page(f"/jobs/{repaired}/review")
    assert state(site, repaired) == READY
    assert not [n for n in site.result(repaired).notices if n.review == "required"]
    assert "cut off" not in student_text(site, repaired)


# ------------------------------------------------------------------------------------- WF22

SENTENCES = (
    "The course covers the structure of cells, how energy moves through them and how they "
    "divide, and every week has a reading, a lab and a short quiz that count towards the grade. "
)


def syllabus() -> bytes:
    """A syllabus with a date struck and replaced, a bold warning, an answer key in red, a
    footnote, a typed email and web address, and a passage in Spanish."""
    css = (
        "body{font-family:sans-serif;font-size:11pt;line-height:1.35} "
        "h1{font-size:18pt} h2{font-size:14pt} p{margin:0 0 8pt 0}"
    )
    red = "<span style='color:#c00000'>{}</span>"
    spanish = (
        "Los estudiantes deben leer el capítulo uno antes de la primera clase y responder las "
        "preguntas al final de la sección. "
    )
    html = (
        "<h1>Biology 101 Syllabus</h1><h2>Dates</h2>"
        f"<p>{SENTENCES * 2}The midterm is on <del>March 3</del> March 10 in room 210, and the "
        f"final project is due <s>April 28</s> May 5.</p><p>{SENTENCES * 2}</p>"
        "<p><b>WARNING: Late work is not accepted after the final date.</b></p>"
        f"<h2>Contact</h2><p>{SENTENCES * 2}Email the instructor at jane.doe@university.edu or "
        "visit https://courses.example.edu/bio101 for notes.</p>"
        f"<h2>Answer key</h2><p>{SENTENCES}Quiz 1: {red.format('B')}, {red.format('D')}, "
        f"{red.format('A')}.</p><h2>Lectura</h2><p>{spanish * 2}</p>"
        f"<p>{SENTENCES * 2}Grading is based on labs and exams.<sup>1</sup></p>"
    )
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_htmlbox(pymupdf.Rect(72, 60, 540, 690), html, css=css)
    page.draw_line((72, 710), (200, 710))
    page.insert_text((72, 724), "1 Lab grades are averaged before the exams are added.", fontsize=9)
    return doc.tobytes()


def test_wf22_a_footnote_and_typed_addresses_are_links_and_the_spanish_is_told(
    site: harness.ReplaySite, made: Callable[[str, bytes], str]
) -> None:
    student = site.student_file(made("syllabus.pdf", syllabus()))
    (mark,) = student.xpath('//a[@role="doc-noteref"]')
    (note,) = student.xpath(f'//*[@id="{mark.get("href").lstrip("#")}"]')
    assert "averaged before the exams" in harness.words(note)
    assert student.xpath('//a[starts-with(@href, "mailto:jane.doe@university.edu")]')
    assert student.xpath('//a[starts-with(@href, "https://courses.example.edu/")]')
    (spanish,) = student.xpath('//*[contains(text(), "Los estudiantes deben leer")]')
    assert spanish.xpath("ancestor-or-self::*[@lang][1]/@lang")[0].startswith("es")
    (english,) = student.xpath('//*[contains(text(), "Grading is based on labs")]')
    assert english.xpath("ancestor-or-self::*[@lang][1]/@lang")[0].startswith("en")
