"""The reading-order scorer: a page read as labeled is clean, and each kind of fault is named.
`readablestem eval order`: what a replay keeps of it, and the bar a page made wrong fails."""

from __future__ import annotations

import html
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from readablestem.cli.main import main
from readablestem.eval import corpus, measure, order
from readablestem.eval.measure import Converted
from readablestem.gold import layout_gold
from readablestem.pipeline import assemble, layout

ENTRIES = corpus.load_manifest()
MADE_HERE = [e for e in ENTRIES.values() if e.gold and e.kind != "public" and (e.own)]


def _as_labeled(page: dict) -> list[dict]:
    """The page read exactly as the gold says: one element a block, nothing dropped read."""
    return [
        {"kind": b["role"], "text": b["text"]} for b in page["blocks"] if b["role"] != "dropped"
    ]


def _newsletter() -> tuple[dict, list[dict], list[int]]:
    """A three-column page, its elements as labeled, and where its long paragraphs are."""
    page = corpus.load_gold(ENTRIES["s01_newsletter_3col"])["pages"][0]
    elements = _as_labeled(page)
    long = [i for i, e in enumerate(elements) if len(e["text"].split()) >= 30]
    assert len(long) >= 3
    return page, elements, long


@pytest.mark.parametrize("entry", MADE_HERE, ids=lambda e: e.id)
def test_a_page_read_as_labeled_is_clean(entry: corpus.Entry) -> None:
    gold = corpus.load_gold(entry)
    for row in order.score_document(gold, {p["page"]: _as_labeled(p) for p in gold["pages"]}):
        assert row["clean"] and row["right"], (entry.id, row["page"], row["detail"])
        assert row["faultless"], (entry.id, row["page"], row["detail"])
        assert row["broken"] == row["xjoin"] == 0 and row["opairs_ok"] == row["opairs"]


def test_two_blocks_read_in_the_wrong_order_are_an_order_fault() -> None:
    page, elements, long = _newsletter()
    a, b = long[0], long[1]
    elements[a], elements[b] = elements[b], elements[a]
    row = order.score_page(page, elements)
    assert row["opairs_ok"] < row["opairs"] and not row["clean"]
    assert row["broken"] == 0 and row["found"] == row["blocks"]


def test_two_columns_read_line_by_line_across_are_broken_blocks() -> None:
    page, elements, long = _newsletter()
    a, b = long[0], long[1]
    left, right = elements[a]["text"].split(), elements[b]["text"].split()
    across = []
    for at in range(0, max(len(left), len(right)), 7):
        across += left[at : at + 7] + right[at : at + 7]
    elements[a] = {"kind": "body", "text": " ".join(across)}
    del elements[b]
    row = order.score_page(page, elements)
    assert row["broken"] >= 2 and not row["clean"]
    assert row["flow_ok"] < row["flow_tot"]


def test_a_block_with_a_formula_that_another_column_cuts_into_is_broken() -> None:
    # The formula is one mask in the gold and three words in the output, so the block's span
    # is not its length; words from a far column read inside it or beside the formula cut it.
    before = "we minimise over every admissible path the energy"
    after = "so that the final value of the objective stays below the bound the theory predicts"
    gold = {
        "id": "formula",
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {
                        "role": "body",
                        "text": f"{before} E = mc2 {after}",
                        "mtext": f"{before} zqzq {after}",
                    }
                ],
            }
        ],
    }
    whole = f"{before} E = mc2 {after}"
    other = "meanwhile the hardware setup uses two lasers and a cooled detector in the lab"
    middle = [*before.split()[:6], other, *before.split()[6:], "E = mc2", after]
    # Text read right before or right after the formula cuts the block as well.
    cases = (
        (whole, 0),
        (" ".join(middle), 1),
        (f"{before} {other} E = mc2 {after}", 1),
        (f"{before} E = mc2 {other} {after}", 1),
        (f"{before} {' '.join(other.split()[:9])} E = mc2 {after}", 1),
    )
    for text, broken in cases:
        row = order.score_document(gold, {1: [{"kind": "p", "text": text}]})[0]
        assert (row["broken"], row["lost"]) == (broken, 0), text
        assert (
            order.score_document(gold, {1: [{"kind": "p", "text": text}]}, scorer=6)[0]["broken"]
            == broken
        )
    # A short formula beside a long one: each formula has its own length, so a line read
    # beside the short one is not hidden by the long one's.
    lead, long_formula = (
        "in what follows we now let",
        "E = 1/2 m v^2 + 1/2 k x^2 + m g h + q V + p^2",
    )
    tail_text = "be the position and recall that the energy is"
    two = {
        "role": "body",
        "text": f"{lead} x {tail_text} {long_formula} which we minimise",
        "mtext": f"{lead} zqzq {tail_text} zqzq which we minimise",
    }
    page = {"id": "two", "pages": [{"page": 1, "blocks": [two]}]}
    for text, broken in (
        (f"{lead} x {tail_text} {long_formula} which we minimise", 0),
        (f"{lead} {other} x {tail_text} {long_formula} which we minimise", 1),
    ):
        row = order.score_document(page, {1: [{"kind": "p", "text": text}]})[0]
        assert row["broken"] == broken, text


def test_a_value_the_output_sets_in_bold_digits_is_the_value() -> None:
    gold = {"id": "bold", "pages": [{"page": 1, "blocks": [{"role": "body", "text": "value 395"}]}]}
    heard = {1: [{"kind": "p", "text": "the value \U0001d7d1\U0001d7d7\U0001d7d3 volts"}]}
    assert order.score_document(gold, heard)[0]["found"] == 1
    assert order.score_document(gold, heard, scorer=6)[0]["lost"] == 1


def test_a_sidebar_joined_to_a_far_paragraph_is_a_cross_join() -> None:
    page, elements, long = _newsletter()
    a, far = long[0], long[-1]
    assert far - a > 1
    elements[a] = {"kind": "body", "text": elements[a]["text"] + " " + elements[far]["text"]}
    del elements[far]
    row = order.score_page(page, elements)
    assert row["xjoin"] == 1 and not row["clean"]


def test_a_running_header_that_is_read_counts_as_leaked() -> None:
    page, elements, _ = _newsletter()
    header = next(b for b in page["blocks"] if b["role"] == "dropped")
    before = order.score_page(page, elements)["leaked"]
    row = order.score_page(page, [{"kind": "p", "text": header["text"]}, *elements])
    assert row["leaked"] == before + 1
    assert row["furniture"] == 1 and row["right"] and not row["faultless"]


_PARAGRAPH = (
    "Every resistor above absolute zero makes a small random voltage, because its charge "
    "carriers move about with the heat of the material."
)
_NEXT = (
    "The size of that voltage grows with the square root of the resistance, of the "
    "temperature and of the bandwidth the meter listens to."
)
_CAPTIONS = (
    "Figure 1: the noise voltage against resistance at room temperature.",
    "Figure 2: the same measurement with the resistor cooled in liquid nitrogen.",
)


def _report_page() -> tuple[dict, list[dict]]:
    """A page of a heading, two paragraphs and two captioned pictures, and its elements
    as a reader that gets it right gives them."""
    roles = ("heading", "body", "body", "figure", "caption", "figure", "caption")
    texts = ("Thermal noise in a resistor", _PARAGRAPH, _NEXT, "", _CAPTIONS[0], "", _CAPTIONS[1])
    page = {
        "page": 1,
        "blocks": [{"role": role, "text": text} for role, text in zip(roles, texts, strict=True)],
    }
    elements = [
        {"kind": "heading", "text": texts[0]},
        {"kind": "paragraph", "text": _PARAGRAPH},
        {"kind": "paragraph", "text": _NEXT},
        {"kind": "figure", "text": _CAPTIONS[0]},
        {"kind": "figure", "text": _CAPTIONS[1]},
    ]
    assert order.score_page(page, elements)["faultless"]
    return page, elements


def test_a_line_of_the_margin_that_is_read_is_furniture() -> None:
    page, elements = _report_page()
    read = [*elements, {"kind": "paragraph", "text": "Page 12 of 40"}]
    row = order.score_page(page, read)
    assert (row["stray"], row["furniture"]) == (1, 0)  # no one said it is a margin line
    row = order.score_page(page | {"margins": ["Page 12 of 40"]}, read)
    assert (row["stray"], row["furniture"]) == (1, 1) and row["right"] and not row["faultless"]


def test_a_paragraph_read_as_two_elements_is_cut_unless_a_formula_stands_between() -> None:
    page, elements = _report_page()
    said = _PARAGRAPH.split()
    halves = [{"kind": "paragraph", "text": " ".join(part)} for part in (said[:10], said[10:])]
    row = order.score_page(page, [elements[0], *halves, *elements[2:]])
    assert row["cut"] == 1 and row["right"] and not row["faultless"]
    formula = {"kind": "equation", "text": "V = 4 k T R"}
    row = order.score_page(page, [elements[0], halves[0], formula, halves[1], *elements[2:]])
    assert row["cut"] == 0 and row["faultless"]


def test_two_blocks_read_as_one_element_are_merged_and_a_heading_among_them_is_named() -> None:
    page, elements = _report_page()
    both = {"kind": "paragraph", "text": _PARAGRAPH + " " + _NEXT}
    row = order.score_page(page, [elements[0], both, *elements[3:]])
    assert (row["merged"], row["heading_merged"]) == (1, 0) and not row["faultless"]
    titled = {"kind": "paragraph", "text": elements[0]["text"] + " " + _PARAGRAPH}
    row = order.score_page(page, [titled, *elements[2:]])
    assert (row["merged"], row["heading_merged"]) == (1, 1) and not row["faultless"]


_INDEX = {
    # the same words twice in the gold, told apart only by the page number
    "same words": (["mass 3", "mass 7", "matter 9"], ["mass 3 mass 7", "matter 9"]),
    # the second of two entries with the same words, joined to the entry after it
    "twin and next": (
        ["mass 3", "mass 7", "matter 9"],
        ["mass 3", "mass 7 matter 9"],
    ),
    # a letter heading whose word starts the entry after it
    "letter heading": (
        ["A", "A prime 142", "abacus 12", "abc 15"],
        ["A A prime 142", "abacus 12", "abc 15"],
    ),
}


@pytest.mark.parametrize("name", _INDEX)
def test_two_index_entries_read_as_one_element_are_joined(name: str) -> None:
    entries, joined = _INDEX[name]
    blocks = [{"role": "body", "text": t, "entry": True, "unit": i} for i, t in enumerate(entries)]
    gold = {"id": "index", "pages": [{"page": 1, "blocks": blocks}]}
    for texts, right in ((entries, 1), (joined, 0)):
        heard = {1: [{"kind": "p", "text": text} for text in texts]}
        row = order.score_document(gold, heard)[0]
        assert (row["right"], row["ejoin"]) == (right, 1 - right), (name, texts)


def test_a_caption_heard_with_the_other_picture_is_on_the_wrong_one() -> None:
    page, elements = _report_page()
    assert order.score_page(page, elements)["caption_judged"] == 2
    pictures = [{"kind": "figure", "text": ""}, {"kind": "figure", "text": ""}]
    captions = [{"kind": "paragraph", "text": caption} for caption in _CAPTIONS]
    # Both captions after both pictures: the first one is heard beside the second picture.
    row = order.score_page(page, [*elements[:3], *pictures, *captions])
    assert row["caption_wrong"] == 1 and not row["faultless"]


def test_a_paragraph_the_page_before_keeps_is_moved_and_not_lost() -> None:
    opening = "the survey asked every household how often the bus ran in the evening"
    tail = "most answered that it came twice an hour and was rarely late in winter"
    next_one = "a second round of visits followed in spring to check the first answers"
    gold = {
        "id": "two_pages",
        "pages": [
            {"page": 1, "blocks": [{"role": "body", "text": opening + " " + tail}]},
            {
                "page": 2,
                "blocks": [{"role": "body", "text": tail}, {"role": "body", "text": next_one}],
            },
        ],
    }
    joined = {
        1: [{"kind": "p", "text": opening + " " + tail}],
        2: [{"kind": "p", "text": next_one}],
    }
    _, here = order.score_document(gold, joined)
    assert (here["moved"], here["lost"], here["found"]) == (1, 0, 1)
    # The same words on no page next to it are lost.
    _, here = order.score_document(gold, {2: [{"kind": "p", "text": next_one}]})
    assert (here["moved"], here["lost"]) == (0, 1)
    # A page's first block is still moved when a footnote that is found stands before it in
    # the gold (a footnote found must not hide the first block of the page).
    note = "a note from the survey office says that the visits were paid for by the council"
    with_note = {
        **gold,
        "pages": [
            gold["pages"][0],
            {
                "page": 2,
                "blocks": [
                    {"role": "footnote", "text": note},
                    *gold["pages"][1]["blocks"],
                ],
            },
        ],
    }
    joined[2] = [{"kind": "p", "text": next_one}, {"kind": "p", "text": note}]
    _, here = order.score_document(with_note, joined)
    assert (here["moved"], here["lost"]) == (1, 0)
    # Only the paragraph that ends the page before runs across: the same words read in the
    # middle of its last element, with more text after them, are not on this page.
    middle = {1: [{"kind": "p", "text": opening + " " + tail + " " + next_one + " " + note}]}
    middle[2] = [{"kind": "p", "text": next_one}]
    _, here = order.score_document(gold, middle)
    assert (here["moved"], here["lost"]) == (0, 1)
    # The paragraph the page before keeps ends the text of that page: when the page's own
    # paragraphs are heard after it, page 2's block is read in the middle of page 1 and the
    # page is not right. A title page's notes and addresses (here six) may follow it.
    paragraphs = [
        "the council funded the survey office for three years",
        "buses on the northern routes ran late during every winter month",
        "households near the depot reported the most delays overall",
        "a vote in spring approved a new timetable for the evening service",
        "the committee thanked every volunteer who drove the survey vans",
    ]
    paragraphs = [text + "." for text in paragraphs]
    notes = [f"note {n} gives the address of the author" for n in "abcdef"]
    page_one = {
        "paragraphs follow": (
            [("body", p) for p in paragraphs],
            [paragraphs[0], paragraphs[1] + " " + tail, *paragraphs[2:]],
            0,
        ),
        "notes follow": (
            [("body", paragraphs[0]), *[("footnote", n) for n in notes]],
            [paragraphs[0] + " " + tail, *notes],
            1,
        ),
    }
    alike = [f"paragraph {w} of the first page says {w} things on the topic." for w in "abcde"]
    page_one["paragraphs follow, alike"] = (
        [("body", p) for p in alike],
        [alike[0], alike[1] + " " + tail, *alike[2:]],
        0,
    )
    for blocks, read, moved in page_one.values():
        cases = {
            "id": "after",
            "pages": [
                {"page": 1, "blocks": [{"role": role, "text": text} for role, text in blocks]},
                gold["pages"][1],
            ],
        }
        heard = {
            1: [{"kind": "p", "text": text} for text in read],
            2: [{"kind": "p", "text": next_one}],
        }
        first, here = order.score_document(cases, heard)
        assert (here["moved"], here["lost"], here["right"]) == (moved, 1 - moved, moved)
        # Read into the sentence that ends the page before, it is a merge there.
        assert first["merged"] == moved
    # The page's text that follows is read in pieces: together they hold the paragraph.
    last_words = paragraphs[4].split()
    third = len(last_words) // 3
    pieces = [
        " ".join(last_words[:third]),
        " ".join(last_words[third : 2 * third]),
        " ".join(last_words[2 * third :]),
    ]
    cases = {
        "id": "pieces",
        "pages": [
            {"page": 1, "blocks": [{"role": "body", "text": text} for text in paragraphs]},
            gold["pages"][1],
        ],
    }
    heard = {
        1: [{"kind": "p", "text": text} for text in (*paragraphs[:3], paragraphs[3] + " " + tail)]
        + [{"kind": "p", "text": text} for text in pieces],
        2: [{"kind": "p", "text": next_one}],
    }
    _, here = order.score_document(cases, heard)
    assert (here["moved"], here["lost"]) == (0, 1)
    # Where the page before has no gold, only the three elements at its end can hold the
    # paragraph that runs across; where the page after has none, its first three.
    read = [paragraphs[0], paragraphs[1] + " " + tail, *paragraphs[2:]]
    heard = {
        1: [{"kind": "p", "text": text} for text in read],
        2: [{"kind": "p", "text": next_one}],
    }
    (here,) = order.score_document({"id": "alone", "pages": [gold["pages"][1]]}, heard)
    assert (here["moved"], here["lost"]) == (0, 1)
    last_on_one = {"role": "body", "text": tail}
    page_one_only = {"id": "alone", "pages": [{"page": 1, "blocks": [last_on_one]}]}
    for before_it, moved in (paragraphs[1:3], 1), (paragraphs[1:4], 0):
        read = [*before_it, tail + " " + next_one]
        heard = {1: [], 2: [{"kind": "p", "text": text} for text in read]}
        (here,) = order.score_document(page_one_only, heard)
        assert (here["moved"], here["lost"]) == (moved, 1 - moved), len(before_it)
    # A block that the page does hold, as the second reading finds it, is not moved because
    # the page before ends with the same words.
    masked = {
        "role": "body",
        "text": "let a b c d e f g h be the values we keep",
        "mtext": "let zqzq be the values we keep",
    }
    ends = "earlier text ends with let a b c d e f g h be the values we keep"
    both = {
        "id": "masked",
        "pages": [
            {"page": 1, "blocks": [{"role": "body", "text": ends}]},
            {"page": 2, "blocks": [masked, {"role": "body", "text": next_one}]},
        ],
    }
    heard = {
        1: [{"kind": "p", "text": ends}],
        2: [
            {"kind": "p", "text": "let \u03b1 be the values we keep"},
            {"kind": "p", "text": next_one},
        ],
    }
    _, here = order.score_document(both, heard)
    assert (here["found"], here["moved"], here["lost"]) == (2, 0, 0)
    _, old = order.score_document(both, heard, scorer=6)
    assert (old["found"], old["moved"]) == (1, 1)


_SURVEY = {
    "opening": "the survey asked every household how often the bus ran in the evening",
    "tail": (
        "most answered that it came twice an hour and was rarely late during the winter "
        "months on the northern routes"
    ),
    "second": (
        "a second round of visits followed in spring to check the first answers and the "
        "results were steady across every district"
    ),
    "depot": (
        "households near the depot reported more delays than households on the northern "
        "routes during the winter months"
    ),
}


def test_a_moved_block_takes_no_part_in_the_order_of_the_page_it_is_not_on() -> None:
    # The first paragraph of page 2 is kept by page 1; page 2's last paragraph repeats the
    # end of it. The words of the moved paragraph are not on page 2 to be read in order, so
    # they must not be placed at the repeated phrase and called out of order.
    s = _SURVEY
    gold = {
        "id": "moved",
        "pages": [
            {"page": 1, "blocks": [{"role": "body", "text": s["opening"] + " " + s["tail"]}]},
            {
                "page": 2,
                "blocks": [
                    {"role": "body", "text": t} for t in (s["tail"], s["second"], s["depot"])
                ],
            },
        ],
    }
    heard = {
        1: [{"kind": "p", "text": s["opening"] + " " + s["tail"]}],
        2: [{"kind": "p", "text": s["second"]}, {"kind": "p", "text": s["depot"]}],
    }
    row = order.score_document(gold, heard)[1]
    assert (row["moved"], row["lost"], row["right"], row["why"]) == (1, 0, 1, [])
    # Scored as before the scorer left moved blocks out of the stream tests, it fails.
    old = order.score_document(gold, heard, scorer=6)[1]
    assert old["right"] == 0 and old["why"] == ["order"]


_LOST = {
    # every word of the paragraph stands on the page, in the reverse order
    "reversed": (
        {"role": "body", "text": "alpha beta gamma delta epsilon zeta eta theta iota kappa"},
        "kappa iota theta eta zeta epsilon delta gamma beta alpha",
    ),
    # a number after a heading's words is its own, not a page number
    "example number": ({"role": "heading", "text": "Example 7"}, "example of the survey"),
    # a section number in front of a heading's word
    "section number": ({"role": "heading", "text": "3.2 Results"}, "results were steady"),
    # a block of formulas, with the glue words "for all" starting another paragraph
    "formula glue": (
        {"role": "body", "text": "x > 0 for all x", "mtext": "zqzq > zqzq for all zqzq"},
        "for all of the households the answers hold",
    ),
    # a heading that the gold masks whole, which is not on the page
    "masked heading": (
        {"role": "heading", "text": "PRELIMINARIES", "mtext": "zqzq"},
        "the survey asked every household",
    ),
    # a line to fill in, whose label stands inside another paragraph and does not start it
    "blank line": (
        {"role": "body", "text": "Name: ____________"},
        "the name of the survey office is on the cover",
    ),
}


@pytest.mark.parametrize("name", _LOST)
def test_a_block_the_page_does_not_hold_fails_the_page_as_lost(name: str) -> None:
    # The block is not read, and the page is not right for it, though words of it stand on
    # the page: the second reading of version 7 must not find it there.
    s = _SURVEY
    block, other = _LOST[name]
    gold = {
        "id": "lost",
        "pages": [
            {"page": 1, "blocks": [{"role": "body", "text": s["opening"]}, block]},
        ],
    }
    heard = {1: [{"kind": "p", "text": t} for t in (s["opening"], other)]}
    row = order.score_document(gold, heard)[0]
    assert (row["lost"], row["right"], row["why"]) == (1, 0, ["lost"]), name
    if name == "reversed":
        assert order.score_document(gold, heard, scorer=6)[0]["right"] == 1


def test_headings_are_counted_at_the_level_the_document_keeps() -> None:
    def heading(text: str, level: int | None) -> dict:
        return {"role": "heading", "text": text, **({"level": level} if level else {})}

    body = {"role": "body", "text": "the first part says how the work was done in the field"}
    titles = [("Introduction", 1), ("Methods", 2), ("Results", 2), ("Limits", 1)]
    leveled = {"id": "d", "pages": [{"page": 1, "blocks": [body, *(heading(*t) for t in titles)]}]}
    plain = {
        "id": "d",
        "pages": [{"page": 1, "blocks": [body, *(heading(t, None) for t, _ in titles)]}],
    }

    def heard(tags: list[str]) -> dict:
        elements = [{"kind": "p", "text": body["text"]}]
        return {
            1: elements
            + [{"kind": tag, "text": t} for tag, (t, _) in zip(tags, titles, strict=True)]
        }

    # Every heading one level lower than the source's: the document keeps that.
    (row,) = order.score_document(leveled, heard(["h2", "h3", "h3", "h2"]), levels=True)
    assert (row["levels"], row["levels_ok"]) == (4, 4)
    # One heading off the document's usual level, and one not read as a heading.
    (row,) = order.score_document(leveled, heard(["h2", "h3", "h4", "p"]), levels=True)
    assert (row["levels"], row["levels_ok"]) == (4, 2)
    # Gold with no levels, or a view that has none, has no level counts.
    assert "levels" not in order.score_document(plain, heard(["h2"] * 4), levels=True)[0]
    assert "levels" not in order.score_document(leveled, heard(["h2"] * 4))[0]


def test_a_page_missing_from_the_output_finds_nothing() -> None:
    gold = corpus.load_gold(ENTRIES["s01_newsletter_3col"])
    (row,) = order.score_document(gold, {})
    assert row["found"] == 0 and row["lost"] == row["blocks"] and not row["clean"]


def test_student_html_is_heard_by_page_without_hidden_text() -> None:
    document = f"""<html><body><nav><p>Skip to content</p></nav><main>
      <h1>cells.pdf</h1>
      <h1 id="p1-e0">Cell structure</h1>
      <p>Cells have <span aria-hidden="true">decorative</span> membranes.</p>
      <p>Water is <math><mi>H</mi><msub><mi></mi><mn>2</mn></msub><mi>O</mi></math> and
        <img src="b.png" alt="E = mc2{assemble.EQUATION_TEXT_ALT_SUFFIX}"> holds.</p>
      <p class="flag-note readablestem" role="note">This equation is shown as an image.</p>
      <p>The alloy LiR<sub>2</sub>Cu is <em>very</em>stable<br>and the<span>se</span> hold.</p>
      <dl><dt>Ion</dt><dd>an atom with a charge</dd></dl>
      <ul><li>Organelles<ul><li>Nucleus</li></ul></li></ul>
      <hr role="doc-pagebreak" id="page-2" aria-label="Page 2">
      <table><caption>Sizes</caption><tr><th>Part</th><td>5 nm</td></tr></table>
      <math display="block"><mi>x</mi><mo>=</mo><mn>2</mn></math>
      <figure><img src="a.png" alt="A cell"><figcaption>Figure 1: a cell</figcaption></figure>
      <script>var x = 1;</script>
    </main><footer><p>Made with care</p></footer></body></html>"""
    pages = order.elements_from_html(document)
    # The title the writer adds and its notes are not the document's words.
    first = [(e["kind"], " ".join(e["text"].split())) for e in pages[1]]
    assert first == [
        ("h1", "Cell structure"),
        ("p", "Cells have membranes."),
        # A formula's letters stand side by side, and an equation left as a picture is
        # heard as the PDF's own text of it.
        ("p", "Water is H2O and E = mc2 holds."),
        # A subscript or an italic run inside a word does not split it; a line break does.
        ("p", "The alloy LiR2Cu is verystable and these hold."),
        # A term and its description are one entry, as the gold holds a glossary's.
        ("dt", "Ion an atom with a charge"),
        ("li", "Organelles"),
        ("li", "Nucleus"),
    ]
    # A formula on a line of its own and a picture are each one element.
    assert [(e["kind"], e["text"].split()) for e in pages[2]] == [
        ("table", ["Sizes", "Part", "5", "nm"]),
        ("math", ["x=2"]),
        ("figure", []),
        ("figcaption", ["Figure", "1:", "a", "cell"]),
    ]


def test_a_layout_dump_is_heard_with_inline_equations_and_captions_in_place() -> None:
    records = [
        {"id": "e2", "kind": "paragraph", "page": 1, "order": 1, "text": "so ⟦q1⟧ holds"},
        {"id": "q1", "kind": "equation", "page": 1, "order": 2, "text": "E = m c 2"},
        {"id": "e1", "kind": "heading", "page": 1, "order": 0, "text": "Energy"},
        {"id": "f1", "kind": "figure", "page": 2, "order": 0, "text": "", "caption": "Figure 1"},
    ]
    pages = order.elements_from_layout(records)
    assert [" ".join(e["text"].split()) for e in pages[1]] == ["Energy", "so E = m c 2 holds"]
    assert pages[2][0]["text"].split() == ["Figure", "1"]


def test_what_a_replay_keeps_of_the_order_holds_none_of_the_documents_words() -> None:
    entry = ENTRIES["s01_newsletter_3col"]
    pdf = corpus.document(entry)
    labeled = _as_labeled(corpus.load_gold(entry, pdf)["pages"][0])
    page = "".join(f"<p>{html.escape(element['text'])}</p>" for element in labeled)
    result = SimpleNamespace(elements=layout.analyze(pdf).elements, html=f"<main>{page}</main>")

    kept, by_bar = measure.order_rows(entry.id, pdf, result)

    assert kept is not None and set(kept) == {"elements", "html"}
    assert by_bar is not None and set(by_bar) == {"elements", "html"}
    (heard,), (held,) = kept["html"], kept["elements"]
    assert heard["right"] and heard["faultless"] and held["found"] > 0
    words = {key for row in (heard, held) for key, value in row.items() if isinstance(value, str)}
    assert words == {"id"}  # the entry's name: no fault's text is kept
    assert measure.order_rows("w_lecture_5111", pdf, result) == (None, None)  # no gold


def _replayed(entry_id: str, *, out_of_order: bool = False) -> Converted:
    """A corpus file as a replay keeps its order: read as labeled, or with the first two
    long paragraphs of its first page the other way round."""
    gold = corpus.load_gold(ENTRIES[entry_id])
    pages = {page["page"]: _as_labeled(page) for page in gold["pages"]}
    if out_of_order:
        first = pages[1]
        a, b = [i for i, e in enumerate(first) if len(e["text"].split()) >= 30][:2]
        first[a], first[b] = first[b], first[a]

    def counted(scorer: int) -> dict[str, list]:
        rows = [
            {key: value for key, value in row.items() if key != "detail"}
            for row in order.score_document(gold, pages, scorer=scorer)
        ]
        return {"html": rows, "elements": rows}

    now = counted(order.VERSION)
    return Converted(
        entry_id,
        pages=len(now["html"]),
        order=now,
        order_bar=counted(order.BAR_VERSION),
    )


def test_a_page_that_was_right_and_is_not_fails_the_bar(tmp_path, capsys) -> None:
    def kept(name: str, *run: Converted) -> str:
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"runs": [[done.as_dict() for done in run]]}))
        return str(path)

    def eval_order(*args: str) -> int:
        return main(["eval", "order", *args])

    before, after = str(tmp_path / "before.json"), str(tmp_path / "after.json")
    glossary = _replayed("s07_glossary")
    good = kept("good", _replayed("s01_newsletter_3col"), glossary)
    bad = kept("bad", _replayed("s01_newsletter_3col", out_of_order=True), glossary)
    assert eval_order("--from", good, "--out", before) == 0

    assert eval_order("--from", bad, "--out", after, "--against", before) == 1
    assert "s01_newsletter_3col page 1" in capsys.readouterr().out
    was, now = (json.loads(Path(path).read_text())["metrics"] for path in (before, after))
    made_here = "self-made"
    assert was["sources"]["html"]["groups"][made_here]["right"] == 3
    assert now["sources"]["html"]["groups"][made_here]["right"] == 2
    # The other way round a page became right, which the bar allows and the report names.
    assert eval_order("--from", good, "--against", after) == 0
    assert "became right: s01_newsletter_3col page 1" in capsys.readouterr().out
    # A record made by the version a bar was written under is held to that version: this
    # run's figures by it are in the same record, and the bar is judged on them.
    older = json.loads(Path(before).read_text())
    bar = json.loads(Path(after).read_text())["metrics"]["bar"]
    assert bar["scorer"] == order.BAR_VERSION == order.VERSION - 1
    older["metrics"] = older["metrics"]["bar"]
    Path(before).write_text(json.dumps(older))
    assert eval_order("--from", good, "--against", before) == 0
    assert f"by version {order.BAR_VERSION} of the scorer" in capsys.readouterr().out
    # A record scored by any other version counts other things.
    older["metrics"]["scorer"] -= 1
    Path(before).write_text(json.dumps(older))
    assert eval_order("--from", good, "--against", before) == 2


def test_a_layout_gold_set_is_scored_with_no_model_and_a_held_out_one_only_for_a_release(
    tmp_path,
) -> None:
    entry = ENTRIES["s01_newsletter_3col"]
    root = tmp_path / "set"
    (root / "files").mkdir(parents=True)
    (root / "gold").mkdir()
    (root / "files" / "news.pdf").write_bytes(corpus.document(entry))
    gold = corpus.load_gold(entry) | {"id": "news", "kind": "made here", "source": "a test"}
    (root / "gold" / "news.json").write_text(json.dumps(gold))
    # A file the reader refuses is named as not measured, and the others are still scored.
    (root / "files" / "torn.pdf").write_bytes(b"%PDF-1.4 torn")
    (root / "gold" / "torn.json").write_text(json.dumps(gold | {"id": "torn"}))

    def eval_order(side: str, *args: str, written: str = "") -> tuple[int, dict]:
        written = written or side
        registry, out = tmp_path / f"{written}.json", tmp_path / f"{written}-record.json"
        listed = layout_gold.registry_of(root, "tiny", "a test", side)
        registry.write_text(json.dumps(listed | {"side": written}))
        named = ["--set", "tiny", "--root", str(root), "--registry", str(registry)]
        code = main(["eval", "order", *named, "--out", str(out), *args])
        return code, json.loads(out.read_text()) if out.is_file() else {}

    code, record = eval_order("development")
    assert code == 0 and record["set"] == "tiny" and record["split"]["name"] == "development"
    student = record["metrics"]["sources"]["html"]
    assert student["all"]["pages"] == 1 and set(student["groups"]) == {"made here"}
    assert [page["page"] for page in record["metrics"]["pages"]] == [1]
    assert record["metrics"]["uploads"]["not_measured"] == ["torn"]

    # A held-out set is not scored while the reader is worked on, and its record names no page.
    assert eval_order("held-out") == (2, {})
    assert eval_order("held-out", "--for-release", "--only", "news")[0] == 2  # scored whole
    # A held-out run writes its record: without --out it is refused before it is listed as run.
    held = ["--set", "tiny", "--root", str(root), "--registry", str(tmp_path / "held-out.json")]
    assert main(["eval", "order", *held, "--for-release"]) == 2
    assert not (tmp_path / "held-out.runs.json").exists()
    code, record = eval_order("held-out", "--for-release")
    assert code == 0 and record["split"]["name"] == "held-out"
    assert record["metrics"]["sources"]["html"]["all"]["pages"] == 1
    assert record["metrics"]["pages"] == []
    # The bar of an earlier version is reported beside it, from the same run, with no page.
    bar = record["metrics"]["bar"]
    assert bar["scorer"] == order.BAR_VERSION and bar["pages"] == []
    assert bar["sources"]["html"]["all"]["pages"] == 1
    # It is scored once for a version: the second run for the same release is refused.
    assert eval_order("held-out", "--for-release")[0] == 2
    # A registry with any other word for its side is refused, for a release too.
    assert eval_order("held-out", "--for-release", written="heldout") == (2, {})


def test_formulas_the_pdf_draws_in_a_gold_block_are_counted_against_the_page_a_student_gets() -> (
    None
):
    # "Solve ⟨four outlined glyphs⟩ now.": the text layer has the words, so the gold block has
    # no mask where the formula stands. The marks are in the PDF; a check mark before the
    # line is no formula. The page holds the formula as an inline equation, or has lost it.
    import pymupdf

    from readablestem.eval import formula_presence

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 120), "Solve", fontsize=11)
    page.insert_text((165, 120), "now.", fontsize=11)
    for rect in [
        *(pymupdf.Rect(110 + 8 * k, 113, 115 + 8 * k, 120) for k in range(4)),
        pymupdf.Rect(60, 113, 66, 119),
    ]:  # the last: a marker before the line
        shape = page.new_shape()
        shape.draw_oval(rect)
        shape.finish(color=None, fill=(0, 0, 0))
        shape.commit()
    gold = {
        "id": "d",
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {
                        "role": "body",
                        "text": "Solve now.",
                        "mtext": "Solve now.",
                        "boxes": [[72, 110, 100, 122], [165, 110, 190, 122]],
                    }
                ],
            }
        ],
    }
    having = (
        '<main><hr role="doc-pagebreak" id="p1"><p>Solve <span class="flagged-inline">'
        "(equation not converted)</span> now.</p></main>"
    )
    lost = '<main><hr role="doc-pagebreak" id="p1"><p>Solve now.</p></main>'
    rows = {}
    for name, document in (("having", having), ("lost", lost)):
        pages = order.elements_from_html(document)
        rows[name] = formula_presence.score_document(
            gold, doc.tobytes(), pages, document, scorer=order.VERSION
        )[1]
    assert rows["having"]["formulas"] == rows["lost"]["formulas"] == 1
    assert (rows["having"]["maths_found"], rows["having"]["fblocks_all"]) == (1, 1)
    assert (rows["lost"]["maths_found"], rows["lost"]["fblocks_none"]) == (0, 1)
