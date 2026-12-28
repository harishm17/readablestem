"""The listening transcript (`web.listen`): what a screen reader says for a converted file,
worked out from fixture HTML (equations, chemistry, tables, figures, a picture kept as an image,
a slide deck, languages), and that LaTeX never reaches it."""

from __future__ import annotations

import pytest

from readablestem.pipeline import listening
from readablestem.web import listen


def doc(body: str, lang: str = "en", title: str = "Kinematics") -> str:
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>.x {{ color: red }}</style></head><body>{body}</body></html>"
    )


def said(items: list[listen.Item]) -> list[str]:
    return [i.say for i in items]


def test_page_title_landmarks_headings_paragraphs_and_lists():
    items = listen.build_transcript(
        doc(
            '<a class="skip-link" href="#main">Skip to main content</a>'
            '<nav aria-label="Contents"><details class="toc-details"><summary>Contents</summary>'
            '<ul><li><a href="#a">Intro</a></li></ul></details></nav>'
            "<main><h1>Motion</h1><h2>Kinematics</h2><p>Speed is <em>distance</em> over time.</p>"
            "<p>Set it to <em>.95</em> here.</p>"
            "<p>Type cd .. or ls ./notes to move .</p><p>Words are separated by .\u2019s</p>"
            "<ul><li>one</li><li>two<ul><li>inner<ol><li>most</li></ol></li></ul></li><li>three</li></ul></main>"
            '<footer aria-label="About this version"><p>Tell your instructor.</p></footer>'
        )
    )
    spoken = said(items)
    assert spoken[:2] == ["Page title: Kinematics", "Page language: English"]
    # F-120: the skip link and the bare landmark are said before the lesson, chosen by kind;
    # Play starts at the navigation, the first item with content. F-122: plain role words.
    # O-177: the contents list is navigation, read as its entries, not as a collapsed section.
    assert spoken[2:6] == [
        "Skip link: Skip to main content",
        "Navigation, Contents",
        "List, 1 item",
        "link Intro",
    ]
    assert [i.before for i in items[:5]] == [True, True, True, False, False]
    assert "Main content" in spoken
    assert items[2].kind == "skip-link"
    assert "Navigation, Contents" in spoken
    assert "Heading level 1: Motion" in spoken
    assert "Heading level 2: Kinematics" in spoken
    assert "Speed is distance over time." in spoken
    assert "Set it to .95 here." in spoken  # a decimal with no zero keeps the space before it
    assert "Type cd .. or ls ./notes to move." in spoken  # and so does a path
    assert "Words are separated by .\u2019s" in spoken
    assert "List, 3 items" in spoken
    assert "List, 1 item, nested" in spoken
    assert spoken.index("one") < spoken.index("two") < spoken.index("inner")
    assert spoken[spoken.index("inner") + 3 :][:2] == ["End of 2 nested lists", "three"]
    assert "Footer, About this version" in spoken
    # the style sheet is never read
    assert not any("color" in s for s in spoken)
    assert [i.kind for i in items if i.kind == "heading"] == ["heading", "heading"]
    assert items[spoken.index("List, 3 items")].role == "List"


def test_a_footnote_is_announced_and_code_is_read_line_by_line():
    items = listen.build_transcript(
        doc(
            "<main><pre><code>for i in x:\n    print(i)</code></pre>"
            # (braces and labels are read out: the indentation adds nothing)
            "<pre><code>main:\n    push a\n.L2:\n    ret</code></pre>"
            "<p>Run <code>git add .</code> , then <code>S -&gt; a . B</code></p>"
            '<div class="algorithm"><ul><li>skip ;</li><li>;</li></ul></div>'
            '<div role="doc-footnote" lang="fr"><p>12 Voir la note. <a role="doc-backlink" '
            'href="#r">Back</a></p></div><div role="doc-footnote"><p>100 mL is used.</p></div>'
            "</main>"
        )
    )
    spoken = said(items)
    note = next(i for i in items if i.say.startswith("Footnote 12: Voir la note."))
    assert note.lang == "fr" and "Footnote: 100 mL is used." in spoken
    assert spoken.index("Code, 2 lines: for i in x:") + 1 == spoken.index("level 2: print(i)")
    assert "push a" in spoken and "ret" in spoken
    # a space before a mark is the author's in code, and only there
    assert "Run git add ., then S -> a . B" in spoken
    assert "skip ;" in spoken and ";" in spoken


def test_a_numbered_list_says_the_number_the_page_draws_before_each_item():
    # An exam's "9." is drawn by the browser from `start`, so it is in no item's words: a
    # listener heard question 9 with no number. Printed markers (role="list") are already words.
    spoken = said(
        listen.build_transcript(
            doc(
                '<main><ol start="9"><li>Which mask?<ol type="a"><li>8 bits</li>'
                '<li value="4">16 bits</li></ol></li>'
                '<li><math display="block"><mi>x</mi></math>Solve it.</li></ol>'
                '<ol class="printed-markers" role="list"><li><span class="list-marker">(i)</span>'
                " Sketch.</li></ol><ul><li>plain</li></ul></main>"
            )
        )
    )
    assert "9. Which mask?" in spoken and "a. 8 bits" in spoken and "d. 16 bits" in spoken
    # An item that starts with an equation: its number comes first, by itself.
    assert spoken.index("10.") < spoken.index("Solve it.")
    assert "(i) Sketch." in spoken and "plain" in spoken


def test_block_equation_is_spoken_with_its_label_never_as_latex():
    mathml = (
        '<math display="block"><mrow><mi>v</mi><mo>=</mo><mfrac><mi>d</mi><mi>t</mi></mfrac>'
        "</mrow></math>"
    )
    items = listen.build_transcript(
        doc(
            f'<main><div class="equation equation-labelled" id="p1-e1">{mathml}'
            '<span class="equation-label"><span class="visually-hidden">Equation </span>'
            "2.4</span></div></main>"
        )
    )
    eq = next(i for i in items if i.kind == "equation")
    assert eq.say == "Equation 2.4: v equals d over t"
    assert eq.role == "Equation 2.4"


@pytest.mark.parametrize(
    "words, spoken",
    [
        ("Proof. Hence n is even. BOX", "end of proof"),
        ("By Lemma 3, it is closed. BOX", "end of proof"),
        ("Fill in 3 + 4 = BOX", "square"),
        ("The symbol BOX is a square.", "square"),
        ("Is 7 a prime number? BOX", "square"),
        ("1. BOX", "square"),
        ("I agree to the terms. BOX", "square"),  # (a box to tick)
    ],
)
def test_a_box_after_the_last_sentence_ends_the_proof(words, spoken):
    box = "<math><mi>□</mi></math>"
    [text] = said(listen.build_transcript(doc(f"<main><p>{words.replace('BOX', box)}</p></main>")))[
        -1:
    ]
    assert ("end of proof" in text) == (spoken == "end of proof")
    item = f"<main><ul><li>{words.replace('BOX', box)}</li></ul></main>"  # (one to tick too)
    ends = "end of proof" in said(listen.build_transcript(doc(item)))[-1]
    assert ends == words.startswith("Proof")
    proof = item.replace("<li>", "<li><p>Let n be 2k.</p><p>").replace("</li>", "</p></li>")
    assert ("end of proof" in said(listen.build_transcript(doc(proof)))[-1]) == (
        spoken == "end of proof"
    )
    assert spoken in text
    for before, last in ((f"By {box} = 4,", "end of proof"), ("Is 7 prime?", "square")):
        alone = f"<main><p>A short proof. {before}</p><p>{box}</p></main>"  # (a displayed formula)
        assert said(listen.build_transcript(doc(alone)))[-1:] == [last]


def test_a_wide_formula_stays_in_the_sentence_of_its_list_item():
    wide = '<span class="equation-scroll" role="group" aria-label="Equation">{}</span>'.format
    math = "<math><mi>a</mi><mo>=</mo><mi>b</mi></math>"
    items = listen.build_transcript(
        doc(f"<main><ul><li>Show that {wide(math)} is a field.</li></ul></main>")
    )
    assert said(items)[-1].endswith("Show that a equals b is a field.")


def test_unreadable_math_is_said_honestly_not_skipped():
    items = listen.build_transcript(doc("<main><math display='block'><mfoo/></math></main>"))
    eq = next(i for i in items if i.kind == "equation")
    assert eq.say.startswith("Equation: ")
    assert "\\" not in eq.say


def test_figure_alt_caption_and_long_description():
    items = listen.build_transcript(
        doc(
            '<main><figure id="f1"><img src="data:image/png;base64,AA" alt="A rising line.">'
            "<figcaption>Figure 2.1 Position.</figcaption></figure>"
            '<details class="figure-description"><summary>Long description of figure 2.1'
            "</summary><p>The line starts at zero.</p>"
            '<div class="table-scroll" role="group"><table><caption>Data</caption>'
            '<thead><tr><th scope="col">t</th><th scope="col">d</th></tr></thead>'
            "<tbody><tr><td>0</td><td>1</td></tr></tbody></table></div></details></main>"
        )
    )
    spoken = said(items)
    assert "Figure: A rising line." in spoken
    assert "Figure 2.1 Position." in spoken
    assert "Collapsed section: Long description of figure 2.1" in spoken
    assert "The line starts at zero." in spoken
    assert next(i for i in items if i.text == "The line starts at zero.").role == (
        "Long description"
    )
    assert any(s.startswith("Table, Data, 1 row, 2 columns") for s in spoken)
    # a decorative picture is skipped
    quiet = listen.build_transcript(doc('<main><img alt="" src="x"></main>'))
    assert not any(i.kind == "figure" for i in quiet)


def test_a_picture_kept_as_an_image_is_announced_as_not_converted():
    html = doc(
        '<main><div class="flagged" data-status="needs_review" data-reason="kept_image">'
        '<figure><img src="data:image/png;base64,AA" alt="Page 3 of the PDF, not converted.">'
        '</figure><p class="flag-note readablestem" role="note">'
        '<span class="flag-label">Not converted.</span> The original page is kept as a picture.'
        "</p></div>"
        '<p>Then <span class="flagged-inline" data-status="needs_review">'
        '<img src="x" alt="Equation from the PDF: v = d / t">'
        '<span class="flag-label" aria-hidden="true">(equation not converted)</span></span>'
        " follows.</p></main>"
    )
    items = listen.build_transcript(html)
    kept = next(i for i in items if i.kind == "not-converted")
    assert kept.say == "Image, not converted: Page 3 of the PDF, not converted."
    note = next(i for i in items if i.kind == "note")
    assert note.say == "Note: Not converted. The original page is kept as a picture."
    inline = next(i for i in items if i.text.startswith("Then"))
    assert "not converted" in inline.say
    assert "not-converted" in inline.kinds


TABLE = (
    '<main><div class="table-scroll" role="group" tabindex="0"><table><caption>Table 1 Speeds'
    '</caption><thead><tr><td></td><th scope="col">Time (s)</th><th scope="col">Distance (m)'
    "</th></tr></thead><tbody>"
    + "".join(
        f'<tr><th scope="row">Run {n}</th><td>{n}</td><td>{n * 10}</td></tr>' for n in range(1, 13)
    )
    + "</tbody></table></div></main>"
)


def test_table_is_announced_with_size_headers_and_rows_with_their_headers():
    items = listen.build_transcript(doc(TABLE))
    spoken = said(items)
    head = next(s for s in spoken if s.startswith("Table, "))
    assert head == (
        "Table, Table 1 Speeds, 12 rows, 3 columns. Column headers: Time (s), Distance (m)"
    )
    assert "Row 1 of 12: Run 1; Time (s): 1; Distance (m): 10" in spoken
    assert "Row 12 of 12: Run 12; Time (s): 12; Distance (m): 120" in spoken
    # an empty cell under a header is said, or the row sounds complete
    gap = said(listen.build_transcript(doc(TABLE.replace("<td>10</td>", "<td></td>"))))
    assert "Row 1 of 12: Run 1; Time (s): 1; Distance (m): blank" in gap
    # a merged cell is said under every column, and in every row, it covers
    merged = TABLE.replace("<td>10</td>", '<td rowspan="2">10</td>').replace("<td>20</td>", "")
    assert "Row 2 of 12: Run 2; Time (s): 2; Distance (m): 10" in said(
        listen.build_transcript(doc(merged))
    )
    wide = TABLE.replace("<td>1</td><td>10</td>", '<td colspan="2">10</td>')
    assert "Row 1 of 12: Run 1; Time (s) and Distance (m): 10" in said(
        listen.build_transcript(doc(wide))
    )
    # a form's labels each stand beside their own answer, in the order printed
    cells = ["<th scope='row'>Name</th><td></td>", "<th scope='row'>Phone</th><td>5</td>"]
    form = f"<table><tr>{''.join(cells)}</tr></table>"
    assert "Row 1 of 1: Name; blank; Phone; 5" in said(listen.build_transcript(doc(form)))
    unfilled = form.replace("<td>5</td>", "<td></td>")
    assert "Row 1 of 1: Name; blank; Phone; blank" in said(listen.build_transcript(doc(unfilled)))


def test_a_row_mostly_empty_counts_its_blanks_and_a_title_is_said_once():
    head = "<tr><th colspan='6'>Disk trace</th></tr>"
    head += "<tr><th>op</th>" + "".join(f"<th>b{n}</th>" for n in range(1, 6)) + "</tr>"
    empty = "<td></td>"
    rows = [
        f"<th scope='row'>read</th><td>r</td>{empty * 4}",
        f"<th scope='row'>data</th>{empty * 5}",
        empty * 6,
    ]
    table = f"<thead>{head}</thead>" + "".join(f"<tr>{row}</tr>" for row in rows)
    spoken = said(listen.build_transcript(doc(f"<main><table>{table}</table></main>")))
    assert spoken[-4:] == [
        "Table, Disk trace, 3 rows, 6 columns. Column headers: op, b1, b2, b3, b4, b5",
        "Row 1 of 3: read; b1: r; the other 4 blank",
        "Row 2 of 3: data; 5 blank",
        "Row 3 of 3: 6 blank",
    ]


def test_every_item_has_an_id_from_its_element_that_is_stable_and_unique():
    html = doc(
        '<main><h1 id="h1">Kinematics</h1><p>First</p><p>Second</p><p id="p9">Third</p>'
        "<table><tr><th>a</th></tr><tr><td>1</td></tr><tr><td>2</td></tr></table>"
        '<ul><li>one</li><li>two</li></ul><hr role="doc-pagebreak" aria-label="Page 2" id="pg2">'
        "</main>"
    )
    first = listen.build_transcript(html)
    refs = [i.ref for i in first]
    assert all(refs) and len(set(refs)) == len(refs)
    assert refs == [i.ref for i in listen.build_transcript(html)]
    by_text = {i.text: i.ref for i in first}
    assert by_text["Kinematics"] == "h1" and by_text["Third"] == "p9"
    assert by_text["Page 2"] == "pg2"
    # An element with no id is named by its place, so a new heading elsewhere leaves it be.
    later = listen.build_transcript(html.replace("<h1", "<h2 id='new'>New</h2><h1"))
    assert {i.text: i.ref for i in later}["Second"] == by_text["Second"]


def test_very_long_transcripts_stop_with_a_note():
    body = "".join(f"<p>p{n}</p>" for n in range(listening.MAX_ITEMS + 50))
    items = listen.build_transcript(doc(f"<main>{body}</main>"))
    assert len(items) == listening.MAX_ITEMS + 1
    assert items[-1].kind == "note"


def test_a_decimal_in_the_pdfs_text_is_not_a_difference():
    """The PDF's side of a comparison is read as fairly as the page's: "6.4" is one number, and
    the full stop after a sentence is not said."""
    from readablestem.web.speech_diff import read_text_layer, spoken_diff

    assert read_text_layer("v = 6.4.") == "v equals 6.4"
    assert spoken_diff("v equals 6.4", "v = 6.4") is None
    assert spoken_diff("v equals 6.4", "v = 6.5") is not None
