# Equations the scorer does not pair: what the 164 are, at 0.5.24 (2026-11-29)

## After wave 12 (pipeline 0.5.25, pairing version 2, 2026-11-30)

Two causes below are built, in the document task's pairing (docs/eval.md, "document"):
`pipeline_eval._pair_across_floats` pairs what the order-preserving alignment left on the same PDF
page, at a similarity of 0.9 or more; and a pair whose gold is a whole token run of our longer span
is counted as a pairing miss (`_longer_span`). Replay of the 12 development papers (`--part dev`,
every answer replayed, nothing sent, $0: `dbg_eq.py w12-03-base` before, `w12-03-final3` after,
production profile, second check off). The reading of every equation is the same; only the scorer
differs.

| Over the 1,096 gold equations | Before | After |
|---|---|---|
| paired | 964 | 999 |
| never paired | 132 | 97 |
| right and accepted | 849 | 882 |
| wrong and accepted | 7 | 5 |
| asked and right | 60 | 60 |
| asked and wrong | 16 | 15 |
| paired and a pairing miss (counted apart) | 32 | 37 |
| predicted equations with no gold partner | 104 | 69 |
| `detection_recall` | 0.880 | 0.911 |
| `detection_precision` | 0.903 | 0.935 |
| `matched_exact_printed_without_pairing_misses` | 0.9753 | 0.9792 |

"Asked" is a pair the reader marked required or did not accept (the rules of
`dbg-out/analyse_eq.py`); "wrong" is `exact_printed` false and not a pairing miss. 39 gold
equations change verdict, each read (the gold's LaTeX against our element's text and LaTeX):

- 33 were never paired and are now paired to the same formula, read right and accepted, on 6 papers
  (2305.06353: 6, 2401.11209: 1, 2407.20815: 2, 2410.12036: 1, 2504.03499: 12, 2504.04210: 11).
  By the cause of the table below: 23 of the 24 "order crossing", 3 of the 13 repeats that had a
  free element of ours, 1 of the 24 "one equation, two gold pieces" (`\bm x_t`), and 6 that table
  placed in "not found" or "not in the text layer" (a matrix, a table cell `U(1)^{(0)}_m`, three
  with a tilde and one with a prime): the old step that looked for the gold in the page's
  characters missed them, our element was there and the scorer had not paired it.
- 1 was never paired and is paired to the same formula (a centered dot, 2504.04210) and our reading
  of it is empty: asked and wrong. The scorer had hidden a real fault; it is in the count now.
- 1 was never paired and is a pairing miss: the gold `T` and our `t` (the signature is case-folded,
  so they are alike), counted apart.
- 4 were paired and wrong and are now pairing misses, 4 papers: the gold is a run of our longer
  span (2401.11209 `F_m = q(\vec v \times \vec B` for our `F_m = q(\vec v \times \vec B)`;
  2407.09859 `R_{*,2}` for `(R_{*,2})`; 2407.20815 `_5 \times S^5` for `\text{AdS}_5 \times S^5`;
  2504.03499 `\mathcal O(\sqrt T` for `\mathcal O(\sqrt T)`). Two were accepted and wrong, two asked
  and wrong.

No new wrong-and-accepted pair, and none that pairs two different formulas. The first try of the
second pass, at 0.8, paired `R_\alpha` with our `dR_\alpha` (2503.02792): not the same formula, so
the threshold is 0.9. The first try of the longer span read the text layer alone and found 2 of the
4; reading the answer's MathML too found all 4 and one more, `= F$2 * E$2 + B$2` (2505.03099),
whose only extra is a final comma the gold's signature does not keep and whose reading is wrong by
style (`\text`); sentence punctuation at the end is left out of the test for that reason.

Rows of the table below, now:

- *Order crossing* (24, 5 papers): **built.** 24 paired (23 right, 1 the empty dot).
- *Our element reads a longer span than the gold piece* (23, 5 papers): **built, narrowly.** These
  were already counted apart as pairing misses (the answer is what the file says). The new rule
  catches the 4 the flag missed, where the gold and the file differ in a glyph or the gold is cut short.
- *Our one equation is two gold pieces* (24, 8 papers): **measured, not built.** After the second
  pass 2 of the 24 are paired. Of the 22 left, 20 are a bare script, digit, sign or unit the gold
  typed alone (`^{-1}`, `7`, `(1)`, `\theta`, `< t <`, `\mu m`), 10 of them in one paper
  (2505.03099); 2 are formulas whose second piece has no element of ours (2504.03499, in a float).
  A rule that lets one element pair with the gold pieces it holds whole was tried (the joined
  signatures of 2 to 4 consecutive gold equations alike to the element's at 0.9): it paired `1`,
  `-`, `>` and `x =` with a long formula that merely contains the character, which is not the same
  formula, and a piece cannot be told from the same letter in the text beside it. Not built; the
  pieces stay "never paired".
- *The gold text repeats on the page, one element of ours* (13, 7 papers): the repeats that have a
  second element of ours are now paired (3); the other 10 have one element for two or more gold
  equations, so our pipeline found it once. They stay unpaired.
- *No element resembles the gold* (11, 5 papers): not a pairing question; unchanged.

### After review 57 (release 0.5.26, 2026-12-01)

The review found that the longer-span test also looked in the file's own text for the element, so
a wrong reading of an element whose text holds the gold (an equation number after it: gold `E=mc^2`,
text `E = mc2 (1)`, reading `E = n c^2`) was counted a pairing miss and left the reading-quality
rate. `_longer_span` now judges what the element states: the answer's MathML, and the run must
start and end between two of its tokens. Only an element with no answer (left as text) is judged by
its text. The synthetic case fails on 9187c59c and passes now (`tests/test_eval_pipeline_document.py`).

Review 58 found the same test too wide the other way: when the element's text is the gold (`v = at`
in the file, gold `v=at`), a reading with an added token (`v = a t^2`, `v = a t_x`; `F = m a_x`
for `F=ma`; `x = 2y` for gold `x=2` with the text `x = 2`) still held the gold as a run of tokens,
and was counted a pairing miss: a wrong reading left the reading-quality rate. `_longer_span` now
also needs the element's own text signature to be longer than the gold's, so those four are wrong
readings, and `x = 2y` read from the text `x = 2y` against gold `x=2` stays a pairing miss. Review 58 also names two readings that stay judged wrong though the file
spans more (tokens that do not split as the gold's do, `<mi>ab</mi>` against gold `a b`; a
combining accent, which the signature composes and the token-by-token test does not): the
conservative side, seen on no real page of the 12 papers (the 37 pairing misses do not change).
The four synthetic cases are a case of the existing test
(`tests/test_eval_pipeline_document.py`); each of the first three fails on 39e0bb2c.

Review 59 found that the review 58 test was still too wide: it needed the element's text to be
longer than the gold, but not that our reading span only what the file prints. When the text is
longer than the gold only by an equation number (`v = at (3)` for gold `v=at`), a reading that
adds a token the file does not hold (`v = a t^2`, `(v = a t)`) still held the gold as a run of
tokens and was counted a pairing miss: a wrong reading left the reading-quality rate.
`_longer_span` now needs both when the element's text has a signature: the text is longer than
the gold, and our reading's signature is a run of whole tokens of the text's signature (our
reading spans only what the file prints). A reading that is the text, `x = 2y` read from `x = 2y`,
stays a pairing miss. When the element has no text layer (a picture of an equation: the text gives
no signature) there is nothing to compare the reading with, and the reading-only test of 39e0bb2c
stays. (The review 58 version had lost this side: with no text its length guard compared the gold
with an empty signature and called a real longer span, `(R_{*,2})` in a picture, a wrong reading.)
Three rows are added to the existing longer-span test (`tests/test_eval_pipeline_document.py`):
the numbered text, the text with a comma and a number, and the empty text; each fails on
1c4238c1 and passes now.

The first version of this guard compared the reading with the raw signature of the text. Replayed
on the 12 papers it turned four real longer spans into wrong readings, three of them only because
the file's text and the MathML spell a mark differently: the asterisk operator for `*` in
`(R_{*,2})`, the combining arrow of `\vec` written before its letter (the MathML has `→` after
it), and a root sign the MathML draws as a structure. The two are now compared as the file prints
them (`_printed_form`: no accents, root signs or asterisk operators; review 60 below says exactly
what), and a row with the asterisk operator in the text is added to the same test.

Review 60 found that "no accents" was not true: `_printed_form` dropped the categories Mn, Me
and Lm of the signature as it was, with no decomposition first and without the modifier
symbols (Sk, which holds `^` and the spacing dot above U+02D9) or the `~` of `\tilde`. A
correct longer span with `\hat`, `\tilde` or `\dot` in it was therefore compared with a
file that spells the accent another way (a letter with its dot composed, a spacing mark, a
combining mark), counted a wrong reading and left in the reading-quality rate. `_printed_form`
is now NFD first (a letter with an accent is the letter and its combining mark), then every
character of category Mn, Me, Lm or Sk is dropped, and `^` and `~`, with the asterisk operator
(U+2217, `*`), the root sign (U+221A) and the arrow of `\vec` (U+2192) mapped as before; the
text and the reading go through the same function. Four rows are added to the existing
longer-span test (`tests/test_eval_pipeline_document.py`): `\hat` as `^` against a combining
circumflex in the file, `\hat` against U+02C6, `\tilde` against a combining tilde, and `\dot`
as U+02D9 against a letter with its dot composed; each is a pairing miss and fails on
750c2884 (all four are counted wrong readings there) and passes now.

Review 61 found that dropping every `^`, `~`, mark and modifier also dropped what is no accent: the
slash through `≠` (NFD gives `=` and the combining long solidus, class 1) and the `~` of "not" (`~p`).
A reading `a = 0` for the file's `a ≠ 0` was therefore a longer span, a wrong reading left the
reading-quality rate. `_printed_form` is still NFD first and drops the marks of category Mn, Me, Lm
and Sk, but keeps a combining mark of class 1 (an overlay: the slash of `≠`, `∉`, `∄`) and a `^` or
`~` that does not follow a letter or digit (an accent stands after its base; a negation or an
operator stands on its own). Three rows are added to the existing longer-span test
(`tests/test_eval_pipeline_document.py`): `≠` read as `\neq` is a pairing miss, `≠` read as `=` is a
wrong reading, and `~p` read as `p` is a wrong reading; the last two fail on 516a0aee and pass now.
Two leftovers are accepted. A reading that adds an accent the file does not print, outside the gold
piece (`\hat p` or `\tilde p` against the file's plain `p`), is counted a pairing miss, not a wrong
reading: the printed form drops the accent on both sides, so the reading is a run of the file's
longer span. That side is not conservative: such a wrong reading is hidden among the misses rather
than counted wrong. And three right readings are now counted wrong, because "straight after a letter
or digit" stands in for "is an accent": an ASCII `^` exponent after a bracket in the file's text
(`(a+b)^2`), `\widehat` over a bracketed group, and `\hat{f'}`, where the hat follows a prime;
those err the conservative way. Neither shows on the 12 papers (the replay below: 0 of 999 pairs
change against review 60), so the printed form is left as it is; counting the accents each side
drops, and asking the reading for no more than the file, would close the first (review 62).

Replay of the 12 papers on the review 61 branch (`dbg_eq.py w12-r61-offline`, seeded as above, $0,
0 answers asked of a model), against the review 60 branch (`w12-r60-offline`): no gold equation
changes verdict (0 of 999 pairs, 95% interval 0 to 0.38%, Wilson), so the new rows touch no real
page of the 12 papers. Against `w12-rel-seed03` the table is the
review 59 one: pairing misses 36 (37 before), asked and wrong 16 (15), right and accepted 882, right
and asked 60, wrong and accepted 5; the one change, a pairing miss counted wrong and asked, is the
damaged text layer described above.

Replay of the 12 papers on the review 59 branch (`dbg_eq.py w12-r59-final`, seeded as above, $0),
against `w12-rel-seed03`: one gold equation changes verdict, from pairing miss to asked and wrong
(1 of 1,096, 0.09%, 95% interval 0.02% to 0.52%, Wilson). The element's text layer there lacks
the first letters of what the answer reads (a damaged text layer: the reading spans more than the
file prints), so the answer is its own and is counted, as the review asks; it was flagged for
review, so no wrong answer is accepted on its account. Pairing misses 36 (3.6% of 999 pairs,
interval 2.6% to 5.0%; 37 before), asked and wrong 16 (15), wrong and accepted 5 of 887 accepted
(unchanged), right 942 of the 963 pairs that are not pairing misses (0.978, interval 0.967 to
0.986), never paired 97 (unchanged). A reading that is right but longer than a damaged text layer
therefore counts as wrong: the conservative side, seen once in the 12 papers.

Replay of the 12 development papers on the release branch with the fix (`dbg_eq.py
w12-rel-seed03`, seeded with the answers of the arms above; n = 1,096 gold equations in 12
papers, every answer replayed, $0), against the last arm above (`w12-03-final3`, the scorer before
the fix). The same replay on the review 58 branch (`w12-r58`) gives the same table, row for row:

| | before the fix | fixed |
|---|---|---|
| paired | 999 | 999 |
| never paired | 97 | 97 |
| right and accepted | 882 | 882 |
| wrong and accepted | 5 | 5 |
| asked and right | 60 | 60 |
| asked and wrong | 15 | 15 |
| pairing misses | 37 | 37 |

No gold equation changes verdict (`cmp.py`, 0 of 1,096, 95% interval 0 to 0.35%, Wilson; the same
0 of 1,096 for the review 58 change): none of the 12 papers has the numbered case or an added
token, and all 37 pairing misses (3.7% of the 999 pairs, interval 2.7% to 5.1%), among them the 4
longer-span ones above, are kept. Of the 962 pairs that are not pairing misses, 942 are right:
0.979 (95% interval 0.968 to 0.987, Wilson). Wrong and accepted: 5 of the 887 accepted pairs,
0.6% (interval 0.2% to 1.3%). These are 12 papers of one development set: a rate here says how
the scorer reads these papers, and no claim about other papers.
A replay seeded only with the older development recording lacks 12 answers to requests of 3
papers (2401.11209, 2407.20815, 2504.03499) and fails those 11 equations: seed the replay with the
arms' answers, as here.

The cross-float pass: of the 35 pairs it made on the 12 papers, all 35 have a similarity of
exactly 1 (the best of our reading and the file's text), none between 0.9 and 1, so none pairs two
formulas that differ in a character (`x_1` and `x_2`). Nothing is changed in the rule: 0 of 35
(95% interval 0 to 9.9%: 35 pairs cannot rule out a rate of one in ten).

Records made before it: a report without `metrics.pairing_version` was made by version 1 and is read
as it was (the new key is the only addition; every old key keeps its meaning, and the new items
carry the same fields). The recorded document reports in `data/eval/` are not made again, so a
figure of `pairing_misses`, `detection_recall` or `matched` compares only to a report of the same
version.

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
  aligner would move every recorded score; the causes built for are listed under "After wave 12" above. Of the 58 not found, the largest
  cause on the most papers is "a table cell" (4 papers) and it is three causes of the table step, not one;
  no cause that belongs to equation detection or spans reaches 3 papers (the percent numbers are the
  gold's convention, measured and refused in docs/eval-equation-round5.md, "Detection").
- The equation replay does not move: nothing changed. 849 right and accepted, 7 wrong and accepted, 39 asked
  and right, 8 asked and wrong.
- **What the table cells would cost**, if the table step is taken up (Phase 2): at most 36 new equation
  requests on these papers, about $0.003 at Haiku's recorded price ($0.00009 a request), $0.02 with the
  share that Opus reads a second time (13%, $0.0038 a request).

## O-481: what moving the box on the line image would cost to record again (an estimate; nothing drawn differently)

The line image of an inline equation (`layout.access.crop_line`) carries the box drawn 1 pt outside the span.
The box is part of the picture, so any move of it changes the bytes of every inline request, and every
recorded answer to an inline request stops matching. Counted from the replay (dev) and the corpus replay
(`dbg-out/w11-04/corpus_scan.py`; counts only), priced at the recorded price of one request (Haiku $0.00009,
Opus $0.0038, from the recorded calls of the current prompt):

| Set | Inline equations | Requests (Haiku + Opus) | Recorded price |
|---|---|---|---|
| dev, the 12 papers | 932 | 1,040 (921 + 119) | $0.54 |
| dev2, the same PDFs: the other 13 papers added (25 papers, layout only) | 1,982 in all (85 are table cells) | about 2,210 at dev's mix | about $1.15 |
| corpus, 73 uploads | 1,188 | 1,391 (1,063 + 328) | $1.44 |

Drawn outside the text (any move of the box): every one of these, about $1.15 for dev and dev2 together and
$1.44 for the corpus, about $2.6 in all, with the second readings (Opus) as they are today; a changed
first reading can change whether a second is asked, so the figure is not exact.

Moved only where a root, a bar or an accent is (equations whose reading has `\sqrt`, `\bar`, `\hat`,
`\tilde`, `\vec` and the like, or whose text layer has the root sign): dev 72 equations, 88 requests, $0.07
(the 54 of the box test of O-481: 52 still exist, 59 requests, $0.035); dev2's 25 papers about 150
equations, 190 requests, $0.15 (scaled by inline equations); corpus 48 equations, 69 requests, $0.22.
About $0.4 in all, 260 requests. The first variant re-records everything; the second changes one request in
13.

## O-489: readings that drop a bar, bracket, comma or slash the text layer has (count only)

A reading drops a sign when the PDF text of its span has more of it than the reading's MathML
(`dbg-out/w11-04/dev_o489.py`, `corpus_scan.py`; spans under 300 characters, table cells left out).

| | Readings with a text layer | Drop a sign | Already asked | Not asked |
|---|---|---|---|---|
| dev, 12 papers | 903 | 4 (all brackets) | 2 (1 right, 1 wrong) | 2 (1 right, 1 wrong) |
| corpus, 73 uploads | 1,350 | 18 (17 brackets, 1 comma, 1 bar; one drops two kinds) | 13 | 5 |

Of the 15 wrong readings on dev that have a text layer, 13 have the same letters, digits and Greek letters as
the text layer, and 2 of those differ in a sign alone: one is asked about, one is not. A check that counted
these signs would ask 2 more readings of 903 on dev (1 of them wrong) and 5 more of 1,350 on the corpus; the
corpus has no gold, so how many of the 5 are wrong is not known. Nothing is built: a count of this size
does not show the check is worth widening (the plan's own line says a wider check asks more).
