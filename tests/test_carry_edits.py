"""T3-1, T3-2 with T3-5 and T3-16: the edits that no fix covers carry over to a new
conversion only onto an item that is unchanged.

The rules of `web/carry_edits.py` on the review fixtures' result: the earlier version gets
real edits (`web.page_edits`, the same functions the routes call), the new one is the
pipeline's output as it was, or with the item changed. What carries: words and headings
(matched by what the item said before the edit), pictures and equations added by hand
(same place, same look, nothing found there now), pages left out (same look), and the
description of an image (with its decision, onto the same picture). What never does: any of
those onto an item whose words, picture or page changed.
"""

from __future__ import annotations

import pytest

from fixtures.web.review_doc import review_output
from readablestem.core.types import (
    DocumentResult,
    Fix,
    LaterPart,
    PageFinding,
    Status,
)
from readablestem.web import carry, carry_edits, page_edits

PLAIN = "p1-e4"
INLINE = "p1-e2"
SAME = lambda page, box: True  # noqa: E731
CHANGED = lambda page, box: False  # noqa: E731


def fresh() -> tuple[DocumentResult, dict[str, bytes]]:
    output = review_output()
    return output.result, output.crops


def rows_of(*changes: page_edits.StructureChange) -> list[carry_edits.EditRow]:
    return [carry_edits.EditRow(c.element_id, c.action, c.before, c.after) for c in changes]


def element(result: DocumentResult, element_id: str):
    return next(e for e in result.elements if e.id == element_id)


def carry_all(old, old_crops, new, new_crops, rows, unchanged=SAME):
    """What the worker does, in its order: edits, then decisions, then pages left out."""
    view = carry_edits.with_omitted_back(old)
    done = carry_edits.carry_structure(view, old_crops, new, new_crops, rows, unchanged)
    new_crops.update(done.crops)
    report, changes = carry.carry_decisions(
        view, old_crops, new, new_crops, made=done.made, asked=done.asked
    )
    done.extend(carry_edits.carry_omitted(view, new, unchanged))
    return done, report, changes


# --------------------------------------------------------------------------- the words


@pytest.mark.parametrize(
    "revised",
    ["Discuss vectors, scalars and tensors.", "Discuss Vectors and scalars with the class."],
)
def test_words_are_never_put_on_a_paragraph_whose_words_changed(revised):
    old, old_crops = fresh()
    change = page_edits.edit_text(old, PLAIN, "Discuss vectors and scalars with your class.")
    new, new_crops = fresh()
    new.elements = [
        e.model_copy(update={"text": revised}) if e.id == PLAIN else e for e in new.elements
    ]
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(change))
    assert done.items == [] and done.dropped == 1
    assert element(new, PLAIN).text == revised


# --------------------------------------------------------------------------- roles


def test_a_role_set_or_cleared_by_a_person_is_carried_onto_the_unchanged_paragraph():
    old, old_crops = fresh()
    made = page_edits.set_role(old, PLAIN, "quote")
    new, new_crops = fresh()
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(made))
    assert done.items == [(carry_edits.ROLE, PLAIN)] and done.dropped == 0
    assert element(new, PLAIN).role == "quote"
    # Cleared: a role the new file's own reading gives is taken off again.
    cleared = page_edits.set_role(old, PLAIN, None)
    again, again_crops = fresh()
    again.elements = [
        e.model_copy(update={"role": "quote"}) if e.id == PLAIN else e for e in again.elements
    ]
    done, _, _ = carry_all(old, old_crops, again, again_crops, rows_of(made, cleared))
    assert done.items == [(carry_edits.ROLE, PLAIN)]
    assert element(again, PLAIN).role is None


def test_an_edit_made_again_does_not_answer_an_error_found_since():
    """The second look found an error in a paragraph that was edited, or left out, before, or in
    an equation given back to the text: the words are changed again and the person is still asked;
    the other two are not taken out unseen."""
    words = "Discuss vectors and scalars with your class."
    for item, edit in (
        (PLAIN, lambda r: page_edits.edit_text(r, PLAIN, words)),
        (PLAIN, leave_plain_out),
        (INLINE, lambda r: page_edits.not_an_equation(r, INLINE)),
    ):
        old, old_crops = fresh()
        made = edit(old)
        new, new_crops = fresh()
        found = element(new, item)
        found.findings = [PageFinding(version_says="x", page_shows="y", why="Another thing.")]
        said = found.text
        if new.fix_for(item) is None:
            new.fixes.append(
                Fix(
                    element_id=item,
                    kind=found.kind,
                    status=Status.NEEDS_REVIEW,
                    review="required",
                    sources=["second_look"],
                )
            )
        done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(made))
        fix = new.fix_for(item)
        assert fix is not None and fix.pending
        assert element(new, item).text == (element(old, item).text if done.items else said)
        if edit is leave_plain_out:  # left out in answer to that error, it stays out
            answer = leave_plain_out(new)
            later, later_crops = fresh()
            element(later, item).findings = list(found.findings)
            carry_all(new, new_crops, later, later_crops, rows_of(answer))
            assert all(e.id != item for e in later.elements)


# --------------------------------------------------------------------------- left out


def leave_plain_out(result: DocumentResult) -> page_edits.StructureChange:
    return page_edits.leave_out_block(result, PLAIN)


def test_a_paragraph_left_out_is_left_out_again_on_the_unchanged_paragraph_only():
    old, old_crops = fresh()
    made = page_edits.leave_out_block(old, PLAIN)
    new, new_crops = fresh()
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(made))
    assert done.items == [(carry_edits.BLOCK_LEFT_OUT, PLAIN)] and done.dropped == 0
    assert [b.element.id for b in new.left_out_blocks] == [PLAIN]
    assert all(e.id != PLAIN for e in new.elements)
    # Put back, it is not carried; on a paragraph whose words changed it is listed, not made.
    put_back = page_edits.put_back_block(old, PLAIN)
    again, again_crops = fresh()
    done, _, _ = carry_all(old, old_crops, again, again_crops, rows_of(made, put_back))
    assert done.items == [] and not again.left_out_blocks
    old, old_crops = fresh()
    made = page_edits.leave_out_block(old, PLAIN)
    changed, changed_crops = fresh()
    changed.elements = [
        e.model_copy(update={"text": "Another sentence entirely."}) if e.id == PLAIN else e
        for e in changed.elements
    ]
    done, _, _ = carry_all(old, old_crops, changed, changed_crops, rows_of(made))
    assert done.items == [] and done.dropped == 1 and not changed.left_out_blocks


def test_a_paragraph_split_into_parts_is_split_again_at_the_same_lines_on_the_same_words():
    cut = "Discuss vectors\nand scalars with the class."
    old, old_crops = fresh()
    made = page_edits.split_block(old, PLAIN, cut)
    new, new_crops = fresh()
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(made))
    assert done.items == [(carry_edits.BLOCK_SPLIT, PLAIN)] and done.dropped == 0
    texts = [e.text for e in sorted(new.elements, key=lambda e: e.order) if e.page == 0]
    assert "Discuss vectors" in texts and "and scalars with the class." in texts
    assert done.changes[(carry_edits.BLOCK_SPLIT, PLAIN)].action == "split_block"
    # Undone, there is nothing to carry; on words that changed it is listed, not made.
    undone, undone_crops = fresh()
    undo = page_edits.undo(old, PLAIN, made.before["structure"])
    done, _, _ = carry_all(old, old_crops, undone, undone_crops, rows_of(made, undo))
    assert done.items == [] and done.dropped == 0
    old, old_crops = fresh()
    made = page_edits.split_block(old, PLAIN, cut)
    changed, changed_crops = fresh()
    changed.elements = [
        e.model_copy(update={"text": "Another sentence entirely."}) if e.id == PLAIN else e
        for e in changed.elements
    ]
    done, _, _ = carry_all(old, old_crops, changed, changed_crops, rows_of(made))
    assert done.items == [] and done.dropped == 1
    # Reworded first and then split: both are made again, or both are listed.
    old, old_crops = fresh()
    worded = page_edits.edit_text(old, PLAIN, "Discuss vectors and forces with the class.")
    made = page_edits.split_block(old, PLAIN, "Discuss vectors\nand forces with the class.")
    new, new_crops = fresh()
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(worded, made))
    assert [k for k, _ in done.items] == [carry_edits.TEXT, carry_edits.BLOCK_SPLIT]
    assert "and forces with the class." in [e.text for e in new.elements] and not done.dropped
    done, _, _ = carry_all(old, old_crops, changed, changed_crops, rows_of(worded, made))
    assert done.items == [] and done.dropped == 2
    # Two paragraphs that say the same are told apart by place, as for a rewording.
    old, old_crops = fresh()
    new, new_crops = fresh()
    for result in (old, new):
        twin = element(result, PLAIN).model_copy(update={"id": "p2-e90", "page": 1, "order": 900})
        result.elements.append(twin)
    made = page_edits.split_block(old, "p2-e90", cut)
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(made))
    assert done.items == [(carry_edits.BLOCK_SPLIT, "p2-e90")]


def test_work_on_words_said_several_times_stays_on_the_line_it_was_done_on():
    def said(*pages: str) -> tuple[DocumentResult, dict[str, bytes]]:
        result, _ = fresh()
        plain = element(result, PLAIN)
        result.elements, result.fixes = [], []
        for page, question in enumerate(pages):
            for n, text in enumerate((question, "Answer", "Exercises")):
                at = {"id": f"p{page + 1}-e{n}", "page": page, "order": 10 * page + n}
                result.elements.append(plain.model_copy(update=at | {"text": text}))
        result.stats.pages = len(pages)
        for page in range(len(pages)):
            page_edits.make_heading(result, f"p{page + 1}-e2", "2")  # the tool asks about each
            asks = {"status": Status.NEEDS_REVIEW, "reviewed": False, "review": "required"}
            result.fixes[-1] = result.fixes[-1].model_copy(update=asks)
        return result, {}

    old, old_crops = said("What is a set?", "What is a map?", "What is a group?")
    change = page_edits.edit_text(old, "p2-e1", "Answer: a function")
    decided = next(f for f in old.fixes if f.element_id == "p2-e2")
    decided.status, decided.reviewed = Status.ACCEPTED, True
    # As many of each as before: a page put in front, and the last one taken out.
    new, new_crops = said("What is a ring?", "What is a set?", "What is a map?")
    done, report, _ = carry_all(old, old_crops, new, new_crops, rows_of(change))
    assert done.items == [(carry_edits.TEXT, "p3-e1")]
    assert report.carried == ["p3-e2"]
    # Nothing moved, but the earlier file has one more item: a paragraph a person split.
    lines = ("What is a set?", "Read the text.\nThen answer.", "Answer")
    old, old_crops = said(*lines)
    split = page_edits.split_block(old, "p2-e0", "Read the text.\n\nThen answer.")
    change = page_edits.edit_text(old, "p3-e0", "Answer: a function")
    new, new_crops = said(*lines)
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(split, change))
    assert sorted(done.items) == [(carry_edits.BLOCK_SPLIT, "p2-e0"), (carry_edits.TEXT, "p3-e0")]


# --------------------------------------------------------------------------- pages left out


def test_words_changed_in_a_paragraph_over_a_break_are_carried_when_its_second_page_is_left_out():
    def joined() -> tuple[DocumentResult, dict[str, bytes]]:
        result, crops = fresh()
        cart = element(result, PLAIN)
        cart.text = "The cart rolls along the rail to its far end."
        cart.last_page = 1
        cart.later_parts = [
            LaterPart(page=1, at=cart.text.index("to its"), bbox=(72.0, 72.0, 300.0, 90.0))
        ]
        result.stats.pages = 3
        return result, crops

    old, old_crops = joined()
    change = page_edits.edit_text(old, PLAIN, "The cart rolls down the rail to its far end.")
    page_edits.omit_page(old, 1, pages=3)
    new, new_crops = joined()
    done, _, _ = carry_all(old, old_crops, new, new_crops, rows_of(change))
    assert done.dropped == 0 and new.omitted_pages == [1]
    assert "down" in (element(new, PLAIN).text or "")
    assert "far end" not in (element(new, PLAIN).text or "")


def test_a_page_that_looks_different_is_not_left_out():
    old, old_crops = fresh()
    page_edits.omit_page(old, 1, pages=3)
    new, new_crops = fresh()
    new.stats.pages = 3
    done, _, _ = carry_all(old, old_crops, new, new_crops, [], CHANGED)
    assert done.items == [] and done.dropped == 1
    assert done.not_applied == [(carry_edits.PAGE_LEFT_OUT, 2)]
    assert new.omitted_pages == [] and [e for e in new.elements if e.page == 1]
