"""`run.convert_pdf` with `FEATURE_IMAGE_PAGES` (ADR 0007): the real layout reads a scan, a
fake model answers, and what comes out is checked: the elements and fixes, the second reading
of the display equations, the fallback to a kept image, the cost, and the output page.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pymupdf

from image_page_support import block, cell, math, scan_pdf, text
from readablestem.config import Settings
from readablestem.core import triage
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import DocumentResult, Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.ops.report import render_report
from readablestem.pipeline import image_page, run
from readablestem.pipeline.assemble import CHECKER, IMAGE_PAGE_NOTE, say


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


DAY = date(2026, 11, 11)
PAGE = {
    "blocks": [
        block("heading", level=1, runs=[text("Motion in one dimension")], y0=40, y1=80),
        block(
            "paragraph",
            runs=[text("The speed"), math("v"), text("is distance over time.")],
            y0=100,
            y1=160,
        ),
        block("equation", latex="v = \\frac{d}{t}", label="(1)", y0=200, y1=260),
        block(
            "paragraph", confidence="low", runs=[text("Mass is [illegible] kg.")], y0=300, y1=340
        ),
        block(
            "table",
            rows=[
                {"cells": [cell("t", "col"), cell("d", "col")]},
                {"cells": [cell("1"), cell("5")]},
            ],
            y0=400,
            y1=500,
        ),
        block("figure", description="A cart on a ramp.", y0=550, y1=700),
    ]
}


def equation_answer(latex: str) -> Any:
    return lambda request: {"is_equation": True, "latex": latex, "confidence": 0.95}


def client(
    payload: dict[str, Any] | None = PAGE,
    equation: str = "v = \\frac{d}{t}",
    **kw: Any,
) -> FakeVisionClient:
    return FakeVisionClient(
        responders={"image_page": lambda r: payload, "equation": equation_answer(equation)},
        **kw,
    )


def convert(
    pdf: bytes,
    *,
    fake: FakeVisionClient | None = None,
    on: bool = True,
    config: dict[str, Any] | None = None,
    **kw: Any,
) -> DocumentResult:
    s = settings(feature_image_pages=on, **(config or {}))
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = fake or client(budget=budget)
    return run.convert_pdf(pdf, settings=s, client=fake, **kw).result


def kinds(result: DocumentResult, page: int = 0) -> list[Kind]:
    return [e.kind for e in result.elements if e.page == page]


def fix_of(result: DocumentResult, kind: Kind, nth: int = 0):
    elements = [
        e
        for e in result.elements
        if e.kind is kind and e.id in {f.element_id for f in result.fixes}
    ]
    return result.fix_for(elements[nth].id)


# ------------------------------------------------------------------------ the flag


# ------------------------------------------------------------------- a converted page


def test_a_scanned_page_becomes_elements_and_fixes_with_a_tier_each():
    result = convert(scan_pdf())
    assert result.image_only_pages == []  # read: no longer kept whole
    assert kinds(result)[:2] == [Kind.FIGURE, Kind.HEADING]  # the original page, then the title
    by_reason = {f.element_id: f for f in result.fixes}
    [heading] = [e for e in result.elements if e.kind is Kind.HEADING]
    assert by_reason[heading.id].review == "optional"
    paragraphs = [e for e in result.elements if e.kind is Kind.PARAGRAPH]
    sure, unsure = (by_reason[p.id] for p in paragraphs)
    # the sure paragraph holds a formula and nothing failed: a note, not a decision
    assert (sure.status, sure.review) == (Status.ACCEPTED, "optional")
    assert (unsure.status, unsure.review) == (Status.NEEDS_REVIEW, "required")
    [table] = [e for e in result.elements if e.kind is Kind.TABLE]
    # nothing the table's checks object to: a note (a picture of a table has no text layer)
    assert (by_reason[table.id].status, by_reason[table.id].review) == (
        Status.ACCEPTED,
        "optional",
    )
    figure = [e for e in result.elements if e.kind is Kind.FIGURE][1]
    assert by_reason[figure.id].review == "optional"
    # What a person must decide: the paragraph with an [illegible] marker. The equation read
    # from its crop and the table fail no check on the list, so they are notes.
    assert result.stats.required_decisions == 1
    assert result.stats.by_review["required"] == 1
    # the page's own reading of an equation says which model made it: the main model's, which
    # is another model than the cheap one that reads the crop when the main one is out
    page_read = [e for e in result.elements if e.kind is Kind.EQUATION and e.page_latex]
    assert page_read and {e.page_model for e in page_read} == {Settings().main_model}
    # Every counter says the same one. The command's summary, the eval's review load and
    # the weekly report once left out a page's paragraphs, which the review screen counts.
    load = triage.review_load(result.fixes)
    assert load.required_decisions == triage.required_decisions(result.fixes) == 1
    assert load.required_by_kind["paragraph"] == 1
    counts = {(kind, "decisions:required"): n for kind, n in load.required_by_kind.items()}
    weekly = render_report(counts | {("job", "pages"): 1}, since=DAY, until=DAY)
    assert "1 (1.00 per page)" in weekly


def test_a_page_only_the_fallback_model_read_asks_on_every_fix():
    """The main model reads a page first. When it cannot (an API error), the cheap model's
    reading stands with nobody else's: every text, table and figure made from it asks."""
    assert convert(scan_pdf()).stats.required_decisions == 1
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    down = client(fail_models={Settings().main_model: "api_error"}, budget=budget)
    result = convert(scan_pdf(), fake=down)
    assert down.requests[0].model == Settings().main_model  # asked first
    made = [f for f in result.fixes if f.kind is not Kind.EQUATION]
    assert made and all(
        f.review == "required" and "fallback_not_reread" in {c.code for c in f.failed_checks}
        for f in made
    )
    # both equations ask: the page's inline one, and the display one read from its crop (the
    # only other reading it agrees with is the page's, by the same cheap model)
    equations = [f for f in result.fixes if f.kind is Kind.EQUATION]
    assert len(equations) == 2 and all(
        f.review == "required" and "fallback_not_reread" in {c.code for c in f.failed_checks}
        for f in equations
    )

    # The main model failing only the page request and answering a recovery request for a left-out
    # stretch does not make the page's own reading the main model's: what the cheap model read
    # still asks, and the recovered stretch (read by the main model) carries its own reader.
    main = Settings().main_model

    class DownForThePage(FakeVisionClient):
        def run(self, request, schema, *, is_fallback=False):
            asked = [r for r in self.requests if r.step == "image_page"]
            self.fail_models = (
                {main: "api_error"} if request.step == "image_page" and not asked else {}
            )
            return super().run(request, schema, is_fallback=is_fallback)

    def answer(request: Any) -> dict[str, Any]:
        asked = sum(r.step == "image_page" for r in recovering.requests)
        words = "Scanned 0 on 0" if asked <= 2 else "Recovered line"  # the page, then its recovery
        return {"blocks": [block("paragraph", runs=[text(words)], x0=100, x1=500, y0=100, y1=160)]}

    recovering = DownForThePage(
        responders={"image_page": answer},
        budget=JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100),
    )
    result = convert(scan_pdf(), fake=recovering)
    models = [r.model for r in recovering.requests if r.step == "image_page"]
    assert models[0] == main and models[-1] == main and len(models) == 3  # page, fallback, recovery
    texts = {e.id: e.text for e in result.elements}
    by_text = {texts[f.element_id]: f for f in result.fixes if f.kind is Kind.PARAGRAPH}
    assert "fallback_not_reread" in {c.code for c in by_text["Scanned 0 on 0"].failed_checks}
    assert "fallback_not_reread" not in {c.code for c in by_text["Recovered line"].failed_checks}


def test_the_output_page_has_the_notice_and_the_original_page_to_open():
    result = convert(scan_pdf())
    html = result.html
    assert IMAGE_PAGE_NOTE.student in html  # said to the student: small errors are possible
    assert say(IMAGE_PAGE_NOTE, CHECKER) not in html  # what only the person who checks is told
    assert 'class="image-page-note' in html
    assert "<details" in html and "<summary>Show the original page 1</summary>" in html
    assert 'alt="Original of page 1."' in html
    assert "data:image/jpeg;base64," in html
    assert "<script" not in html
    assert "Page 1 was converted from an image of the page" in html  # the note for students
    assert "verified" not in html.lower()


def test_scan_layer_check_compares_a_scans_own_text_layer_with_the_read_and_never_sends_it():
    path = Path(__file__).parent / "fixtures" / "handwriting" / "scan_ocr.pdf"
    with pymupdf.open(path) as doc:
        words = [w[4] for w in doc[0].get_text("words")]

    def differs(share: float, *, on: bool = True) -> tuple[list[int], FakeVisionClient]:
        said = " ".join(words[: int(len(words) * share)])
        fake = client({"blocks": [block("paragraph", runs=[text(said)])]})
        result = convert(path.read_bytes(), fake=fake, config={"scan_layer_check": on})
        return [n.count for n in result.notices if n.code == "image_page_layer_differs"], fake

    assert differs(1.0)[0] == []  # the read has every word the layer has
    assert differs(0.9)[0] == []  # a tenth short is inside what a scanner's noise explains
    counts, fake = differs(0.5)
    assert counts and counts[0] >= 15  # half the page left out: a notice, counting the words
    assert differs(0.5, on=False)[0] == []  # off, nothing is compared
    layer = {w for w in words if len(w) > 4}
    sent = " ".join(r.context_text or "" for r in fake.requests)
    assert fake.requests and not any(w in sent for w in layer)


# ----------------------------------------------------------------------------- fallback


def test_a_spend_cap_that_refuses_the_call_leaves_the_page_kept_and_says_why():
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=0.0001), max_usd=0.0001, max_calls=100)
    result = convert(scan_pdf(), fake=client(budget=budget))
    assert result.image_only_pages == [0]
    summary = result.image_pages
    assert summary is not None and summary.stopped_by is not None
    assert summary.per_page[0].outcome == "budget_exceeded"
    assert any(f.reason == "scanned_page" for f in result.fixes)


def test_a_build_that_raises_leaves_the_page_kept(monkeypatch):
    def broken(*args: Any, **kwargs: Any):
        raise RuntimeError("bad block")

    monkeypatch.setattr(image_page, "build", broken)
    result = convert(scan_pdf())
    assert result.image_only_pages == [0]
    assert result.image_pages is not None and result.image_pages.converted == 0


def test_a_page_that_is_not_a_scan_is_never_sent_to_the_pass():
    out = pymupdf.open()
    page = out.new_page(width=612, height=792)
    for line in range(8):
        page.insert_text((72, 100 + 30 * line), f"A typed line number {line}.", fontsize=12)
    fake = client()
    result = convert(out.tobytes(), fake=fake)
    assert "image_page" not in [r.step for r in fake.requests]
    assert result.image_pages is None and result.image_only_pages == []


def test_a_page_of_ink_the_guard_stopped_is_read_and_keeps_its_typed_title(monkeypatch):
    """Every kept page the box asked for is read: also a page of drawings whose ink was not
    analysed (kind "unread"), which used to stay a picture with no call made. The title typed
    over it is kept when the read leaves it out."""
    from pathlib import Path

    from readablestem.pipeline import page_type

    monkeypatch.setattr(page_type, "INK_GUARD_S", 0.0)
    doc = pymupdf.open(Path(__file__).parent / "fixtures" / "handwriting" / "ink_no_layer.pdf")
    doc[0].insert_text((72, 60), "Kinematics", fontsize=22)
    fake = client()
    result = convert(doc.tobytes(), fake=fake)
    assert [r.step for r in fake.requests].count("image_page") == 1
    assert result.image_only_pages == []
    assert result.image_pages is not None and result.image_pages.converted == 1
    said = [e.text for e in result.elements if e.kind in (Kind.HEADING, Kind.PARAGRAPH)]
    assert "Motion in one dimension" in said and "Kinematics" in said

    # With the box off no page is read, and nothing says one was.
    off = convert(doc.tobytes(), on=False)
    assert off.image_pages is None and off.image_only_pages == [0]


# ------------------------------------------------------------- review changes the output


def test_a_rejected_paragraph_is_written_as_the_picture_of_its_region():
    from readablestem.pipeline import assemble

    result = convert(scan_pdf())
    unsure = next(
        e for e in result.elements if e.kind is Kind.PARAGRAPH and "illegible" in (e.text or "")
    )
    fix = result.fix_for(unsure.id)
    assert fix is not None
    fix.status = Status.REJECTED
    fix.reviewed = True
    crops = {unsure.id: _png()}
    html = assemble.render_html(
        title=result.title,
        lang=result.lang,
        elements=result.elements,
        fixes=result.fixes,
        crops=crops,
    )
    assert "Mass is [illegible] kg." not in html
    assert "Text on page 1, not converted to text." in html
    assert "Not converted." in html


def _png() -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    pixmap.set_rect(pixmap.irect, (30, 30, 30))
    return pixmap.tobytes("png")


# ----------------------------------------------------------------- what the reading left out


# --------------------------------------------------- recovery and the second reading
