"""A hyphen at the end of a line: a broken word loses it, a compound keeps it.

"veloc-" / "ity" is one word; "well-" / "known" is a compound that would read "wellknown"
without its hyphen. `pipeline/hyphens.py` tells them apart with a list of English words
(`pipeline/data/words-en.txt.gz`, SCOWL; source and licence in `pipeline/data/README.md`).
"""

from __future__ import annotations

from readablestem.pipeline.pdf_pages import _line_break
from readablestem.pipeline.pdf_pages.context import _Document


def _joined(before: str, after: str) -> tuple[str, str]:
    return _line_break(before, after, document=_Document())


def test_a_soft_hyphen_always_goes_and_other_line_ends_are_joined_with_a_space():
    assert _joined("a soft­", "hyphen") == ("a soft", "")
    assert _joined("ends here", "and goes on") == ("ends here", " ")
    assert _joined("the intra-", "and intermolecular") == ("the intra-", " ")
    assert _joined("the x-", "or y-intercepts") == ("the x-", " ")
    assert _joined("the elemen-", "to of a set") == ("the elemen", "")
    assert _joined("a range 5-", "7 m") == ("a range 5-", "")  # one number, one token
    assert _joined("a range 5-", "x m") == ("a range 5-", " ")  # no letter before the hyphen
    assert _joined("a dash \u2013", "like this") == ("a dash \u2013", " ")


def test_a_break_inside_an_address_the_file_links_on_both_lines_joins_without_a_space():
    """Nothing in "...PhysRevLett.1" / "23.4567" says the address goes on, so it was joined
    with a space; the link annotations the file has over both lines (one per line, as hyperref
    writes them) say it, also where an annotation covers the sentence's full stop. A named link over
    two lines ("Smith" / "Jones", "Khan" / "Academy.", "Dr." / "Smith") keeps its space."""
    import pymupdf

    from readablestem.pipeline.pdf_pages import page_facts

    address = "https://doi.org/10.1103/PhysRevLett.123.4567"
    lines = [
        "The results of this experiment are described in full in the paper by the group at",
        "https://doi.org/10.1103/PhysRevLett.1",
        "23.4567 for anyone who wants the data behind the figures and the tables in the text of",
        "this report, which was written by Smith",
        "Jones and the rest of the group, who also recommend the unit on Khan",
        "Academy and then the videos that were recorded for the Khan",
        "Academy course, which follow the same order as our lectures in the class.",
        "The notes are kept at https://example.org/people/notes/chap",
        "ter1.html. The first unit on Khan",
        "Academy. Then ask Dr.",
        "Smith about the rest of it, which is all that the course page has to say.",
    ]
    notes = "https://example.org/people/notes/chapter1.html"
    links = [(1, lines[1], address), (2, lines[2].split()[0], address)]
    links += [
        (3, "Smith", "https://example.org/people/x"),
        (4, "Jones", "https://example.org/people/x"),
        (5, "Khan", "https://www.khanacademy.org/math"),
        (6, "Academy", "https://www.khanacademy.org/math"),
        (7, "https://example.org/people/notes/chap", notes),
        (8, "ter1.html.", notes),  # the annotation covers the sentence's full stop
        (8, "Khan", "https://www.khanacademy.org/math"),
        (9, "Academy.", "https://www.khanacademy.org/math"),
        (9, "Dr.", "https://example.org/dr.smith"),
        (10, "Smith", "https://example.org/dr.smith"),
    ]

    def joined(linked: bool) -> str:
        doc = pymupdf.open()
        page = doc.new_page(width=612, height=792)
        for i, line in enumerate(lines):
            page.insert_text((72, 100 + 14 * i), line, fontsize=11)
        for i, part, uri in links if linked else []:
            width = pymupdf.get_text_length(part, fontsize=11)
            x = 72
            if lines[i].endswith(part) and lines[i] != part:
                x += pymupdf.get_text_length(lines[i][: -len(part)], fontsize=11)
            rect = pymupdf.Rect(x, 100 + 14 * i - 9, x + width, 100 + 14 * i + 3)
            page.insert_link({"kind": pymupdf.LINK_URI, "from": rect, "uri": uri})
        data = doc.tobytes()
        doc.close()
        line_break = page_facts.read(data).line_break
        text = lines[0]
        for line in lines[1:]:
            before, space = line_break(text, line)
            text = before + space + line
        return text

    assert "PhysRevLett.1 23.4567" in joined(linked=False)
    text = joined(linked=True)
    assert "PhysRevLett.123.4567 for anyone" in text
    assert "Smith Jones" in text
    assert text.count("Khan Academy") == 3  # also where the link covers the full stop
    assert "chapter1.html. The first" in text
    assert "Dr. Smith about" in text
