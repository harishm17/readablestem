"""heading_step.heading_fixes and pdf_pages.heading_levels (deterministic, no model)."""

from __future__ import annotations

from readablestem.core.types import Element, Kind, Status
from readablestem.pipeline.heading_step import heading_fixes
from readablestem.pipeline.pdf_pages import (
    REASON_IMAGE_HEADING,
    REASON_LARGER_FONT,
    REASON_NUMBERED,
    REASON_TAGGED,
    heading_levels,
)


def heading(
    order: int, text: str, size: float, *reasons: str, bold: bool = True, kind: Kind = Kind.HEADING
) -> Element:
    return Element(
        id=f"p1-e{order}",
        kind=kind,
        page=0,
        bbox=(72.0, 72.0 + 20 * order, 300.0, 86.0 + 20 * order),
        order=order,
        text=text,
        font_size=size,
        bold=bold,
        reasons=list(reasons),
    )


def large(order: int, text: str, size: float, *extra: str) -> Element:
    return heading(order, text, size, REASON_LARGER_FONT, *extra)


def test_a_heading_with_weak_evidence_has_one_note_and_a_sure_one_none():
    bold = ("bold body-size line",)
    fixes = heading_fixes(
        [
            large(0, "UNIT 2", 22.0),  # all capitals, larger font
            heading(1, "2.3 Units of Speed", 11.0, *bold, REASON_NUMBERED),
            heading(2, "EX.", 11.0, *bold),
            heading(3, "Remember the order of operations:", 11.0, *bold),
        ]
    )
    notes = [[c.code for c in f.checks if not c.passed] for f in fixes]
    assert notes == [[], [], ["heading.weak_evidence"], ["heading.weak_evidence"]]
    assert [f.review for f in fixes] == ["none", "none", "optional", "optional"]
    assert {f.status for f in fixes} == {Status.ACCEPTED}


def test_heading_levels_cluster_sizes_and_put_bold_lines_below():
    elements = [
        large(0, "Chapter 2 Motion", 22.0),
        large(1, "2.1 Position", 16.0),
        large(2, "2.2 Velocity", 16.5),  # within 5 % of 16: same level
        large(3, "Units", 13.0),
        heading(4, "Worked example", 11.0, "bold body-size line"),
        heading(5, "2.2.1 Average speed", 11.0, "bold body-size line", REASON_NUMBERED),
        heading(6, "2.2.1.1 Sign of velocity", 11.0, "bold body-size line", REASON_NUMBERED),
        heading(7, "Not a heading", 30.0, REASON_LARGER_FONT, kind=Kind.PARAGRAPH),
    ]
    assert heading_levels(elements) == {
        "p1-e0": 1,
        "p1-e1": 2,
        "p1-e2": 2,
        "p1-e3": 3,
        "p1-e4": 4,
        "p1-e5": 4,
        "p1-e6": 5,  # one number deeper than "2.2.1" among the bold headings
    }


def test_the_headings_of_one_series_have_one_level_whatever_page_each_was_read_from():
    """The page reader sees one page at a time: it calls a page's first problem the page's title
    (level 1) and a part of a problem a problem. A PDF's own tag is not changed, nor the level of
    a numbered list that starts again, which is a list of its own; and no heading leaves the one
    it stands under on its page."""
    read = [  # (page, the level read, heading, the level written)
        (0, 1, "Homework 3", 1),
        (0, 2, "Problem #1", 2),
        (0, 3, "Problem #1-1", 3),
        (1, 2, "Problem #1-2", 3),
        (1, 2, "Problem #2", 2),
        (2, 1, "Problem #3 [10 pts]", 2),
        (2, 2, "Correctness", 3),
        (3, 2, "Problem #4", 2),
    ]
    sections = [
        (0, 2, "1. Introduction", 2),
        (0, 2, "2. Methods", 2),
        (0, 3, "Procedure", 3),
        (0, 4, "1. Weigh", 4),
        (1, 4, "2. Heat", 4),
        (2, 1, "3. Results", 2),
        (2, 2, "Yield", 3),
        (2, 2, "4. Discussion", 2),
    ]
    chapter = [
        (0, 1, "Chapter 2: Forces", 1),
        (0, 2, "Introduction", 2),
        (0, 2, "2.1 Mass", 2),
        (0, 3, "Step 1", 3),
        (0, 3, "Step 2", 3),
        (0, 3, "Step 3", 3),
        (1, 2, "2.2 Weight", 2),
        (1, 3, "Procedure", 3),
        (1, 4, "Step 1", 4),
        (1, 4, "Step 2", 4),
        (1, 3, "Question 1", 3),
        (2, 2, "Exercises", 2),
        (2, 3, "1. A box", 3),
        (2, 3, "2. A car", 3),
        (2, 3, "Harder ones", 3),
        (2, 4, "Question 2", 4),
        (3, 1, "2.3 Friction", 2),
    ]
    page_titles = [
        (0, 1, "Introduction", 1),
        (1, 1, "2.1 Mass", 1),
        (1, 2, "Exercises", 2),
        (1, 3, "1. A box", 3),
        (1, 3, "2. A car", 3),
        (2, 1, "2.2 Weight", 1),
        (3, 1, "Summary", 1),
    ]
    course = [  # the weeks of the schedule are not the parts the pages are about
        (0, 1, "Course", 1),
        (0, 2, "Schedule", 2),
        (0, 3, "Week 1", 3),
        (0, 3, "Week 2", 3),
        (0, 2, "Grading", 2),
        (1, 1, "Week 1", 1),
        (1, 2, "Reading", 2),
        (2, 1, "Week 2", 1),
        (2, 2, "Reading", 2),
    ]
    lab = [  # "Step 1" of Experiment B has nothing above it on its page
        (0, 1, "Lab", 1),
        (0, 2, "Experiment A", 2),
        (0, 3, "Step 1", 3),
        (0, 3, "Step 2", 3),
        (0, 2, "Experiment B", 2),
        (1, 1, "Step 1", 3),
        (2, 1, "Step 2", 3),
        (2, 1, "Results", 1),
    ]

    def written(rows):
        elements = [
            heading(n, text, 11.0, f"{REASON_IMAGE_HEADING}{level}").model_copy(
                update={"page": page}
            )
            for n, (page, level, text, _) in enumerate(rows)
        ]
        return elements, [f.heading.level for f in heading_fixes(elements) if f.heading]

    assert written(sections)[1] == [level for *_, level in sections]
    assert written(chapter)[1] == [level for *_, level in chapter]
    assert written(page_titles)[1] == [level for *_, level in page_titles]
    assert written(course)[1] == [level for *_, level in course]
    assert written(lab)[1] == [level for *_, level in lab]
    elements, levels = written(read)
    assert levels == [level for *_, level in read]

    tagged = elements[5].model_copy(update={"reasons": [f"{REASON_TAGGED}1"]})
    fixes = heading_fixes([*elements[:5], tagged, *elements[6:]])
    assert fixes[5].heading and fixes[5].heading.level == 1
