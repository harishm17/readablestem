"""The Tier 2 failure classes of the extended development set.

The extended development set (`gold/devset.py`, docs/eval.md "Extended development set")
exists so that accuracy work on the classes the original development set cannot see can
be built and measured without touching held-out data. Each class here is one row of the
coverage table (`CLASSES`); an item carries the ids of the classes it belongs to in its
`classes` field. The classifier that put the committed items in their classes went with
the `gold devset build` command (in git at 079619a8).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DevClass:
    id: str
    group: str  # maths | notation | prose | structure | image
    label: str
    unit: str  # what one item is: equation, script run, heading, table, ...
    target: int  # items wanted in the whole set (maths classes: 20 to 40)
    backlog: str  # the backlog items (T2-n) this class feeds


CLASSES: tuple[DevClass, ...] = (
    DevClass("inline_fraction", "maths", "Inline stacked fractions", "equation", 40, "T2-1"),
    DevClass("system_braced", "maths", "Systems of equations with a brace", "equation", 20, "T2-2"),
    DevClass(
        "multirow_equations",
        "maths",
        "Multi-row equations (unbraced systems, worked steps)",
        "equation",
        20,
        "T2-2",
    ),
    DevClass("determinant", "maths", "Determinants", "equation", 20, "T2-2"),
    DevClass("matrix", "maths", "Matrices", "equation", 20, "T2-2"),
    DevClass("piecewise_words", "maths", "Piecewise functions with words", "equation", 20, "T2-2"),
    DevClass(
        "numbered_exercise_eq", "maths", "Numbered exercises with equations", "equation", 40, "T1-5"
    ),
    DevClass("display_large", "maths", "Large display formulas (slides)", "equation", 20, "T1-14"),
    DevClass("equation_image", "image", "Equations as pictures", "equation", 20, "T2-3"),
    DevClass("chem_formula", "notation", "Chemical formulas", "equation", 20, "T2-4"),
    DevClass("chem_charge", "notation", "Charges on ions", "equation", 20, "T2-4"),
    DevClass("chem_equation", "notation", "Chemical equations", "equation", 20, "T2-4"),
    DevClass(
        "nuclide", "notation", "Nuclide notation (stacked prefix scripts)", "equation", 20, "T2-5"
    ),
    DevClass(
        "prose_unit_power",
        "prose",
        "Units with superscripts in prose (cm3, m/s2)",
        "script run",
        40,
        "T2-4",
    ),
    DevClass(
        "prose_chem_script",
        "prose",
        "Chemical subscripts and charges in prose",
        "script run",
        40,
        "T2-4",
    ),
    DevClass("prose_nuclide", "prose", "Nuclide prefix scripts in prose", "script run", 20, "T2-5"),
    DevClass(
        "prose_script_other",
        "prose",
        "Other sub- and superscripts in running text",
        "script run",
        40,
        "T2-4",
    ),
    DevClass("code_block", "structure", "Code blocks", "block", 20, "-"),
    DevClass("glossary_entry", "structure", "Glossary and key terms", "entry", 40, "-"),
    DevClass("table_data", "structure", "Data tables", "table", 20, "-"),
    DevClass("table_layout", "structure", "Layout tables", "table", 10, "-"),
    DevClass(
        "heading_sentence",
        "structure",
        "Headings that are sentences (bold lines)",
        "heading",
        40,
        "T2-7",
    ),
    DevClass(
        "heading_repeated_label", "structure", "Repeated heading labels", "heading", 40, "T2-7"
    ),
    DevClass(
        "heading_multiline", "structure", "Headings long enough to wrap", "heading", 20, "T2-8"
    ),
    DevClass("hyphen_break", "structure", "Words hyphenated at a line end", "line end", 40, "T1-9"),
)
CLASS_IDS = tuple(c.id for c in CLASSES)
