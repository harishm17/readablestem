# Equations the scorer does not pair: what the 164 are, at 0.5.24 (2026-11-29)

Development part only (`--part dev`, 12 papers, 1,096 gold equations), plus `dev2` for detection. Every model
answer replayed, nothing sent, $0. Built to answer one question: of the gold equations the document task does
not pair with an equation of ours, how many does the pipeline not find, and by what step? Nothing was built
(see "Result").

**The short version.** 164 of 1,096 gold equations are not paired (132 never paired, 32 paired to an equation
that reads another span). **95 of them are equations the pipeline found and read; the scorer could not pair
them** (an order-preserving alignment against a gold that lists floats and algorithms in source order, a
repeat counted once, two gold pieces typed apart that the pipeline reads as one). 11 are not in the page's
text layer. **58 are not found**: 36 are cells of tables (4 papers, three different causes), 10 are inline
formulas in running text left unmarked (4 papers, no two alike), 8 are bare scripts or signs the gold types
alone, 4 are numbers with a percent sign. No cause of the 58 that belongs to equation detection or spans
holds on 3 papers, so none is built. The figure the document task prints as "never paired" understates what
the pipeline finds by 95 equations of 1,096 (8.7 points).

## Method

- **Replay.** `/home/harish/code/rs-wt/dbg-out/dbg_eq.py` (docs/eval-equation-round5.md "What was run"), copied
  with two additions that write beside the items: `elements.jsonl` (every final element of each paper: kind,
  page, box, display) and `best.jsonl` (for every gold equation, the three predicted equations most like
  it, whatever the alignment did). Production profile, second check off, offline, at base `c0727329`
  (pipeline 0.5.24). The 12 requests that 0.5.24 changed have their answers in the arm
  `dbg-out/eq/w10-04-after-offline` (wave 10); with them seeded, no request lacks an answer. The
  replay of the equation step gives 849 right and accepted, 7 wrong and accepted, 39 asked and right, 8 asked
  and wrong (903 equations), against 847, 7, 39 and 10 in the 0.5.21 baseline (`a2-offline`): two more
  right, two fewer asked and wrong, from the changes of 0.5.22 to 0.5.24.
- **Where a gold equation sits.** Found in the page's characters by its text (`scripts/eq_diag_common.py`
  `locate`), as in docs/eval-equation-diagnostics.md; the elements that hold at least half of its characters
  are the element at its place. A text that occurs several times on a page is counted by place: with
  G gold equations of one text and E of its places inside an equation element of ours, the
  G minus E left over are the ones without an element at their place.
- **One cause each**, the first that fits, in the order of the table. Scripts: `dbg-out/w11-04/`
  (`classify.py`, `classify2.py`, `classify5.py`, `classify6.py`); the outputs are `unpaired3.json` and
  `cat6.json` in `dbg-out/eq/w11-04-base3-offline`.

## The 164 by cause (dev, 12 papers)

| Cause | Gold equations | Papers |
|---|---|---|
| **The pipeline found it; the scorer does not pair it** | **95** | |
| ... our element is right and unpaired: the gold lists floats, algorithms and captions in source order, ours are in page order, and the alignment never crosses | 24 | 5 |
| ... our one equation is two gold pieces (`c_A^{(1)}` and `(1)`, `x_{n-1}` and `^{-1}`; the author typed them apart) | 24 | 8 |
| ... our element reads a longer span than the gold piece (`\tau_m = 20` for `\tau_m`; paired, and counted wrong, a pairing miss) | 23 | 5 |
| ... the gold text repeats on the page (`p_T`, `\eta`, `n = 10^4` in text and in a float); one element, so the repeat stays unpaired | 13 | 7 |
| ... no element of ours resembles the gold: a bare script, sign or digit typed alone (`^{-1}`, `>`, `\pm`, `1`) | 11 | 5 |
| **Not found** (no equation element at its place) | **58** | |
| ... a table cell | 36 | 4 |
| ... an inline formula in running text, left unmarked (`4^{N}`, `\tilde f_{t+1}(\cdot)`, a `\langle..\rangle` list) | 10 | 4 |
| ... a bare script or sign typed alone, where nothing of ours is (`_{ex}`, `^{-2}`, `0`, `+`) | 8 | 4 |
| ... a number with a percent sign typed in math (`95\%`, `3\%`) | 4 | 2 |
| **Not in the page's text layer** (a glyph drawn, no characters to find) | **11** | 8 |

Beside them, 7 gold equations are "split" (two or more of our equations are pieces of one gold equation):
2 have an equation of ours at their place, 2 sit in a paragraph, 3 are not in the text layer.

**The table cells, by mechanism** (36 gold equations): 26 are one paper's (2501.06896 p2) table whose grid
has four values to a cell, each on its own line (a cell of several lines is left to the table step's model:
`layout.tables._cell_maths`); 5 are headers with math in them (2410.12036 p1 and p4, O-482); 4 are cells of
words with a formula in them (`Undersaturated, ε < 0`, 2407.09859 p4: not taken as a formula by design); 1 is
a repeat. Three mechanisms, none on 3 papers, all in the table step.

## dev2

The same 12 papers, the same PDFs (identical hashes), the gold made again; detection only, since its recorded
answers are those of earlier versions. 164 are not paired (139 never paired, 25 pairing misses), and by the
same causes: 94 found by the pipeline and not paired by the scorer, 59 not found (36 table cells, 11 inline,
8 bare fragments, 4 percents), 11 not in the text layer. Every cause of the table is counted in dev2 too.

## Result

- **Built: nothing.** The cause of the largest group is the scorer, not the product, and changing the
  aligner would move every recorded score; it is left as it is, with this page as the account. Of the 58 not found, the largest
  cause on the most papers is "a table cell" (4 papers) and it is three causes of the table step, not one;
  no cause that belongs to equation detection or spans reaches 3 papers (the percent numbers are the
  gold's convention, measured and refused in docs/eval-equation-round5.md, "Detection").
- The equation replay does not move: nothing changed. 849 right and accepted, 7 wrong and accepted, 39 asked
  and right, 8 asked and wrong.
- **What the table cells would cost**, if the table step is taken up (Phase 2): at most 36 new equation
  requests on these papers, about $0.003 at Haiku's recorded price ($0.00009 a request), $0.02 with the
  share that Opus reads a second time (13%, $0.0038 a request).
