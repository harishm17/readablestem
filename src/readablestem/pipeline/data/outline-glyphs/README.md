# The outline glyph table

`outline-glyphs.json.gz` is the table of glyph outlines that layout's outline decode
(`pipeline/layout/outlines.py`, `outline_table.py`) matches the marks of a page against. A formula
that a PDF draws as filled outlines (OpenStax's MathJax 2 prints) holds point-for-point copies of
these outlines, scaled and moved; the decode names the character of each. It reads what the
page draws and nothing else, and it is used only to check readings of those formulas.

## What is in it

| File | What it is |
|---|---|
| `outline-glyphs.json.gz` | The table. Every glyph with an outline (its contours in font units, y down, rounded to 0.01, and the id of its class) and every class (canonical character, style, base characters, the rule that chose the character, height and bottom in font units, and whether MathJax sets it on the maths axis: a size variant, a stretched piece, a large operator). 7,758 glyphs, 7,051 classes |
| `classes.txt` | The class audit: every class with more than one member (465), its canonical character and the rule that chose it, and the glyphs that pass the round-shape test |
| `faces.json` | The 55 faces it was built from: each face's SHA-256, size and name IDs 0, 13 and 14 (the text of each name is written once, in `names`) |
| `OFL.txt` | The SIL Open Font License 1.1, with the fonts' copyright statement, as the archive ships it |
| `NOTICE-copyright.txt` | The fonts' copyright notice (name ID 0) |
| `NOTICE-user-license.txt` | The fonts' user-license notice (name IDs 13 and 14) |

## Where it came from

The glyph outlines are read from the 55 OpenType faces of the MathJax 1.1.1 font archive: the
folder `archive/STIXv1.1.1/Fonts/STIX-MathJax/otf/` of the GitHub repository `stipub/stixfonts`.
The faces are the MathJax Consortium's repackaging (Copyright 2013) of the STIX fonts (Copyright
2001-2011 by the STI Pub Companies, with portions of MicroPress and Elsevier). The licence is
the SIL Open Font License 1.1; the fonts' own text (name ID 13) says it is based on it.

`scripts/build_outline_table.py` builds the table from those faces. It fetches them with
`gh api` (or reads a folder given with `--fonts`), stops if a face's SHA-256 differs from
`faces.json`, and writes the three generated files here. `--check` compares a rebuild with the
committed files. Run it with `uv run python scripts/build_outline_table.py`. fontTools is needed
for it (the `dev` group) and is not a runtime dependency.

## Licence

The table is a Modified Version of the fonts' outlines (their points, regrouped into classes and
stored as data), so it is distributed under the SIL Open Font License 1.1 alone, as `OFL.txt` in
this folder says, and not under the MIT licence of the rest of the repository
(`THIRD_PARTY_NOTICES.md`). The licence and the notices stay with every copy of it.

The fonts' reserved font names are not used for this table: no file, face or label of it is
named with one. The faces are called by their family and variant ("Main-Bold"). The reserved
names appear only in the licence and notice texts, which are copied unchanged, and in the lines
above that say where the outlines came from.
