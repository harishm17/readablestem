"""Which pages are the slides of a deck, and what their titles are (`pipeline.slides`), on made-up
page views. The steps of a slide that are left out are in tests/test_page_facts.py."""

from __future__ import annotations

from readablestem.pipeline import slides


def row(text: str, y: float = 100.0, size: float = 10.0, x: float = 30.0) -> slides.RowView:
    return slides.RowView(text, (x, y, x + 6 * len(text), y + size), size)


def view(
    number: int,
    rows: list[slides.RowView],
    label: str | None = None,
    *,
    size: tuple[float, float] = (363.0, 272.0),
    marks: list[slides.Mark] | None = None,
) -> slides.PageView:
    return slides.PageView(number, size[0], size[1], label, rows, marks or [])


def test_a_formula_in_the_top_of_a_slide_is_not_its_title():
    """The slide's title is the text above a large formula, not the formula."""
    pages = [
        view(
            n,
            [
                row(title, y=20, size=30.0),
                row("x = -b / 2a", y=60, size=50.0),
                row("The roots of a quadratic follow from this formula", y=200),
            ],
        )
        for n, title in enumerate(["Alpha", "Beta", "Gamma"])
    ]
    deck = slides.detect(None, pages)
    assert deck is not None
    assert [t.text for t in deck.titles.values()] == ["Alpha", "Beta", "Gamma"]


def test_slides_titled_with_sums_are_a_deck_whose_sums_are_not_titles():
    titles = ["C++", "A+B", "C++ 17", "N+1", "C/C++", "X+Y", "Q+A", "Alpha"]
    pages = [
        view(
            n, [row(title, y=20, size=30.0), row("Body text of the slide goes in this line", y=200)]
        )
        for n, title in enumerate(titles)
    ]
    deck = slides.detect(None, pages)
    assert deck is not None
    assert [t.text for t in deck.titles.values()] == ["C++", "C++ 17", "C/C++", "Q+A", "Alpha"]
