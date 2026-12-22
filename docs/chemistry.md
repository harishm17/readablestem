# Chemistry

How formulas, ions, state symbols, reactions and concentrations are found in a PDF, written
as MathML, and read aloud, and what it does not do yet.
Code: `pipeline/chem.py` (detection and `\ce`), `pipeline/layout/inline_runs.py` (`_chem_words`,
`_with_chemistry`, `_reaction_row`), `pipeline/speech_chem.py`, `core/latex_groups.py`,
`pipeline/equation_step.py` (`expand_ce`, `read_latex`), `models/prompts/equation.md` ("Chemistry").

## The problem

Chemistry was the book where the system scored worst (primary `exact_lenient` 0.041 on the
registered held-out run, the same for the chatbots). The
analysis of that run (2026-10-20) found, for a student who listens to the page, five causes
that are about what the output says and not about the answer key:

1. formulas and ions in running text that was printed as plain letters with raised or lowered
   digits (`H3O+`, `Fe3+`, `SO4 2-`) were raised text, not mathematics, and a reaction on a line
   of its own (`Ag+(aq) + Cl-(aq) -> AgCl(s)`) was a paragraph with its arrow cut out as a one
   glyph equation;
2. a subscript after a closing bracket (`[A]_0`, `(SO4)3`) was hung on the bracket alone, so a
   reader said "close bracket sub 0";
3. a charge on a two-letter element symbol (`Na+`) hung on the lowercase letter alone (`N`, `msup(a, +)`);
4. reaction arrows and state symbols were read as symbols ("right arrow", "open parenthesis a q
   close parenthesis");
5. a chatbot (and the model, when asked) writes chemistry as mhchem, `\ce{...}`, which the strict
   converter could not read, so every such answer failed.

## What was built

| Part | Where |
|---|---|
| Detection of formulas, ions, state symbols, reactions in running text and on display lines | `pipeline/chem.py` (pure string rules), `layout._chem_words`, `_chem_runs`, `_with_chemistry`, `_reaction_row` |
| `\ce{...}` to plain LaTeX, a tested subset, the rest refused | `chem.ce_to_latex`, `chem.convert_ce_commands`, `chem.expand_ce`, `equation_step.read_latex` |
| The equation prompt asks for `\ce` | `models/prompts/equation.md` and `equation_notation.md`, section "Chemistry" |
| Subscripts and superscripts after `(...)` and `[...]` belong to the group | `core/latex_groups.group_delimited_scripts`, called by `validate.safe_latex_to_mathml` |
| A charge or a count hangs on the whole element symbol; a long arrow is an operator | `chem.group_element_symbols`, `chem.arrows_as_operators`, called by `safe_latex_to_mathml` |
| Speech | `pipeline/speech_chem.py`, hooks in `pipeline/speech.py` |
| Tests | `tests/test_chem_detect.py`, `test_chem_ce.py`, `test_layout_chemistry.py`, `test_speech_chem.py`, `test_steps_equation_chem.py` |

## Detection

A formula is mathematics, so it is marked as an inline equation even in the middle of a
sentence: `CO2 emissions` has an inline equation `CO2`. That is a decision, and it is cheap to
reverse (`layout._with_chemistry`): a reader who hears "C O 2" and moves on loses nothing, and one
who needs to step into the formula can. The rules are in docs/layout.md ("Chemistry in running
text and on display lines"); in short:

- The evidence has to be something only chemistry has: a **lowered count** on an element or a
  bracket (`H2O`, `Al2(SO4)3`), a **raised charge** (`Na+`, `SO4 2-`: digits then a sign, never a
  sign then digits, which is an exponent), or a **state symbol** (`(aq)`, `(s)`, `(l)`, `(g)`; in MathML one `(s)`, `(l)` or `(g)` is
  not enough, since `\mathrm{Re}(s)` is a function of s, and neither are two of them
  (`\mathrm{Y}(s)=\mathrm{H}(s)`): only `(aq)` is, and the species it follows).
- Every letter must belong to an element symbol. `cm3`, `m2`, `mol-1`, `Kw`, `Nature1`, `NASA1`,
  `pH` and ordinary words are not formulas.
- **Scripts are required.** Plain letters and digits that the PDF set at one size (`H2O`) cannot
  be told from a word, so they are left alone; a Word document that writes `H2O` without a
  subscript is not helped.
- A reaction is an arrow with species on each side (`→ ⟶ ⇌ ⇄ ↔ ←`, and the `−→` TeX prints); the
  words around the arrow that are species, `+` and coefficients are part of it, and a word that
  is only elements and carries no evidence (`HCl`, `NaOH`) counts inside a reaction and nowhere
  else. A row that is one reaction is a display equation line.
- Brackets around a formula are kept (`[H3O+]`, a concentration); parentheses around the whole of
  it are not (`(NaHCO3)`).

Precision, measured. On the 121 PDFs of `scripts/layout_identity.py` (the repository's fixtures,
the development set, the authored material and the development pages printed into the cache),
96 are identical before and after. The 25 that differ are the chemistry material (21 files: the section prints, the authored chemistry document and a fixture), the
Word lecture (it has formulas and ions in its sentences), one
lecture slide whose reaction line was a heading and is now an equation, and a space after
"Simplify:" in the two prints of an algebra section. No physics, algebra, statistics, slide or
Word text gained a formula that is not one.

### Spans: lists, half-reactions, `E°cell` and arrow labels (2026-11-03)

The span errors of the development run (18 gold equations: 4 extra, 13 partial, 1 split) had four
layout causes, fixed in `pipeline/layout/inline_runs.py` (the chemistry functions) and
the detection half of `pipeline/chem.py`; the rules are in docs/layout.md ("Chemistry in running
text and on display lines").

| Cause | What the layout did | Now |
|---|---|---|
| `CO3 2−, F−` and `(a) A ⇌ B; (b) C ⇌ D` | one inline run, or one display line, for the whole list | one equation per ion; one inline equation per reaction, list marker left out |
| `E°cell`, `E°cathode`, `ΔS°298` | the degree sign sat inside the lowered label in the text layer (`E c°ell`), the inline equation was cut in two (`E c`, `ell`), and two degree signs of one row were inserted as one block (`E c° °athode`) | the label is whole and the degree sign follows it; the sign is part of the inline run after a symbol |
| `anode (oxidation):` set apart from its reaction | the block was cut after the label | the label joins its reaction (12 glyph sizes, labels that name a half-reaction only) |
| a label over an arrow (`\xrightarrow{high temperature}`, one over and one under, a long arrow) | only a label of 12 characters or less, and only with a one-dash arrow, was joined; the label counted in the row's size and made the subscripts of the formulas "text" | any script-size label over or under an arrow is part of the reaction, read after the arrow in words of its own (`chem.Word.over_arrow`); the arrow word may have up to 12 dashes |

What was left: the rule under a half-reaction block (`Overall:` is below a `¯` row; the gold has
one equation, the layout two: 16.3 and 16.4, 5 equations), `x = …` lines cut at the edge and the
cut of `H2O(g) → H2O(l)` (the crop, equations plan T4), the degree sign of `ΔG°` set at full size,
and the equations in the table cells.

## Writing it: `\ce`

The equation prompt asks for mhchem for chemical species (`\ce{H2O}`, `\ce{SO4^2-}`,
`\ce{2 H2 + O2 <=> 2 H2O}`) and for ordinary LaTeX around it. The model's answer is written out
as plain LaTeX before any check (`equation_step.read_latex`: `expand_ce`, then `clean_latex`); the
LaTeX allowlist, the converter, the MathML checks and the text-layer cross-check all see the
converted reading. `clean_latex` itself does not convert: the proof applies it to the chatbot
arms' recorded LaTeX, whose numbers must not move.

`read_latex` is the one entry on every path that takes LaTeX from a model or a person: the
equation step, the table step (cells), the image-page reader and its second reading
(`image_page`, `image_page_check`), the table HTML's words-and-formulas cells, and the review screen's edit box for an equation and for a
table cell (`web.edit_check`). Each stores the converted LaTeX, so an edited `\ce{H2O}` is
saved, shown and exported as `\text{H}_2\text{O}`. A `\ce` outside the subset stays as it is and
fails the LaTeX check with the code `unsupported_ce` (check `latex.allowed_commands`; any other
unknown command is still `unknown_command`). The edit box says "The chemistry in \ce{...} is
outside what this tool can read: write the formula with ordinary LaTeX, or check it for a typo."
and nothing is saved. The proof's arms (`proof/systems.py`) and the gold side of the eval
(`gold/arxiv_gold.py`) do not expand it, on purpose (recorded numbers must not move).

| Supported | Examples |
|---|---|
| species of element symbols with counts | `H2O`, `C6H12O6`, `CuSO4.5H2O` |
| brackets and parentheses with counts | `Ca(OH)2`, `Al2(SO4)3`, `[Cu(NH3)4]^2+` |
| charges | `Na+`, `OH-`, `SO4^2-`, `Fe^3+`, `Fe^{3+}`, `Fe+++`, `e-` |
| state symbols | `(aq)`, `(s)`, `(l)`, `(g)`, with a condition: `(aq, 0.10 M)`, `(g, 1 atm)` (a number, then `M mM m atm bar kPa Pa mmHg torr` or no unit) |
| the excited state, on a nuclide only | `^{60}_{28}Ni^*` (a bare `Ni^*` is refused: speech reads the star only on a nuclide) |
| gas and precipitate marks | `CO2 ^`, `AgCl v` (after a species, set apart by a space; written `\uparrow`, `\downarrow`) |
| coefficients | `2`, `0.5`, `1/2` |
| arrows | `->`, `-->`, `<-`, `<--`, `<->`, `<=>`, with a label `->[\Delta]`, `->[heat]`, or two (`->[above][below]`; text, numbers, `\text{...}`, `^\circ`) |
| bonds | `-` (between atoms, or opening a group: `-C#N`), `=`, `#` |
| nuclides | `^{14}_{6}C`, `^{0}_{-1}e`, `_{6}^{14}C` |
| particles | `e-`, `n`, `p` |

Not supported, and refused (`CeError`, then the LaTeX check says `unknown_command`, the cheap
model's answer goes to the main model, and a reading that still has it is a failed fix with a
required decision, the picture kept): `<=>>` and `<<=>`, a mark that does not follow a species
(on a coefficient, an arrow, or two in a row, glued to the formula, or followed by a number), a star on a bare species, `$...$` in the body, a
condition with a unit that is not listed or a second condition, a three-part arrow label,
anything that is not a species (words, a generic letter such as `A`). The prompt says what to do
instead: ordinary LaTeX with `\ce` only around the species inside it.

Three repairs at conversion make the MathML what a screen reader needs (docs/output.md,
"Chemistry"): a script after `(...)` or `[...]` is hung on the group, a charge or count after an
element symbol of two letters is hung on the symbol (`msup(mrow(N, a), +)`, not `N`, `msup(a, +)`),
and a long arrow is an operator and not an identifier.

## Reading it aloud

`pipeline/speech_chem.py`; the same strings are on the review screen and in `alttext` when
`MATHML_ALTTEXT` is on. One predicate, `speech_chem.is_species`, decides whether a token is a
species by itself, and every chemistry reading asks only it: the state symbols, the reaction
arrow, "the concentration of" and the chemistry-row test (`is_chem_row`). **Yes:** a formula with
a count of two or more (`H_2O`, `CO_2`), a two-letter element symbol with a count of two or more
(`Cl_2`, `Br_2`) unless it names a dimensionless group (`Re`, `Fr`, `Pr`, `Ca`, `Sc`, `Bi`, `Ra`,
`Ar`, `Eu`, `Ga`: `\mathrm{Re}_2` is "R e sub 2"), two or more element symbols that spell elements with a
lowercase letter in them (`NaCl`, `HCl`), a nuclide (its mass number and atomic number, or its
mass number before a plain element symbol; `{}^2\mathrm{B}_2` is not one), any charged species
(`H^+`, `Cl^-`, `SO_4^{2-}`), a letter with a count of two or more beside an element symbol, no
space between (`H_2O`), and anything after `(aq)`. A count may be text, as a book writes `NO_2`.
**Only with evidence beside it:** a run of single capitals (`NO`, `HI`, `CO`, and `NP`, `PV`,
`CPU`, `NPV`, which are as often an acronym or a product): a species with a coefficient, a count
or a state of its own (`2NO`, `NO_2`, `NO(g)` in a reaction; two counted letters, `C_2H_4`, need a `(g)`, `(l)` or `(aq)` after them, or to be typed in one `\mathrm{}` group, which the converter marks `:chemical-formula`), or beside a species that needs
nothing beside it (`CO + NO_2`, `2NO + O_2`). **No:** one upright capital or lowercase letter
however often it repeats and whatever stands beside it (a state symbol, an arrow, a bracket, a
number), one element symbol (`Na`, `Re`), a letter with a plain script or a subscript of 1
(`\mathrm{C}_1`, `\mathrm{Fr}_1`, `\mathrm{Re}_2`, `\mathrm{x}^-`), a letter below a run of
capitals (`\mathrm{SS}_{\mathrm{B}}`: an index, a formula's only in a row that is chemistry), a run of
capitals any of whose subscripts in the expression is no count (`\mathrm{CF}_0`, `\mathrm{CF}_1`,
`\mathrm{CF}_2`: indexed everywhere, `speech_chem.mark_indices`; a lone `\mathrm{CF}_2` stays a
formula), and a count that an author's
space cuts off (`\mathrm{V}\,\mathrm{I}_2`, `P_2=\mathrm{V}_2\mathrm{I}_2`), because each is the same
token as a variable, a constant or a name. `\implies` and `\Longrightarrow` are logic and never a
reaction arrow. A row is chemistry only when it holds at least one such species, so a variable
that is set upright is not "H", `\mathrm{V}(s)=\mathrm{I}(s)` is not "solid" and
`T:\mathrm{V}\rightarrow\mathrm{W}` is "right arrow"; a state word belongs to the species it
follows (`\mathrm{NO}(s)=\mathrm{Y}(s)` reads "Y open parenthesis s close parenthesis"). A bracket
around lone capitals (`[\mathrm{M}]`, `[\mathrm{A}][\mathrm{B}]/[\mathrm{C}]`) is a bracket: spelled
is safe, a wrong "concentration of" is not. "The concentration of" is decided once per
expression: when any bracket holds a species (`[\mathrm{H}^+]`, `[\mathrm{H_3O^+}]`,
`[\mathrm{NH_3}]`, two or more counted letters `[\mathrm{N}_2\mathrm{O}_5]`) or a delta stands
before a bracket of a formula (`\Delta[\mathrm{NO}]/\Delta t`), or two or more brackets each hold
only an upright formula (a run of capitals, or a letter with a count: `k[\mathrm{NO}]^2[\mathrm{O}_2]`,
`[\mathrm{HI}]^2/([\mathrm{H}_2][\mathrm{I}_2])`), every bracketed upright letter or formula in it
reads as one (`[\mathrm{N_2}]`, `[\mathrm{HA}]`); `[\mathrm{F}]=[\mathrm{M}][\mathrm{L}]` holds no
formula and stays brackets. OpenStax's `]^m` (the power on the closing bracket alone) is the
bracket with its power (`_nest_bracket_powers`). Capitals that spell element symbols as text
(`<mtext>NO</mtext>`) are said as letters, whatever the row: "N O", never the word "no". A charged capital in a bracket is a species like any other (`[\mathrm{A}^+]`
beside `[\mathrm{HA}]`), and in a row with no species it is read as written (`x=[\mathrm{A}^+]b`).
Both shapes of MathML
are read: the converter's (one `mi` per element symbol, see "MathML shape" below) and
OpenStax's (`mtext` for `HSO` or `2e`, an empty-based charge). A state is read as `(` `aq` `)` or as
one `mtext (aq)`, a nuclide as `mmultiscripts` or as an empty base with its numbers.

| Page | Spoken |
|---|---|
| H₂O | H 2 O |
| SO₄²⁻ | S O 4 2 minus |
| Fe³⁺ | F e 3 plus |
| Na⁺ + Cl⁻ → NaCl | N a plus, plus C l minus reacts to form N a C l |
| Ag⁺(aq) + Cl⁻(aq) → AgCl(s) | A g plus aqueous, plus C l minus aqueous, reacts to form A g C l solid |
| 2 H₂ + O₂ ⇌ 2 H₂O | 2, H 2 plus O 2 is in equilibrium with 2, H 2 O |
| CaCO₃(s) →(Δ) CaO(s) + CO₂(g) | C a C O 3 solid, reacts, with heat, to form C a O solid, plus C O 2 gas |
| [H₃O⁺] = [OH⁻] | the concentration of H 3 O plus equals the concentration of O H minus |
| Zn²⁺(aq, 0.10 M) | Z n 2 plus aqueous, 0.10 molar |
| E°(Cu²⁺/Cu) | cap E degrees open parenthesis C u 2 plus slash C u close parenthesis |
| ⁶⁰₂₈Ni* → ⁶⁰₂₈Ni + γ | nickel 60, atomic number 28, excited state reacts to form nickel 60, atomic number 28 plus gamma |
| [Cu(NH₃)₄]²⁺ | open bracket C u open parenthesis N H 3 close parenthesis 4 close bracket 2 plus |
| ¹⁴₆C | carbon 14, atomic number 6 |

Element symbols are spelled ("N a", not "Na"), counts are numbers with no "sub" (a coefficient and
a count are told apart by a pause: a comma follows the coefficient, "2, H 2 O", as a teacher says "two, H two O"), a charge is
its number and its sign, a `+` after a charge or a state symbol follows a comma so it is not read
as a second charge. Names are not substituted ("sulfate"): a reading must not say more than the
page. A concentration is read only for a bracket around a formula; `[A]` stays "open bracket A
close bracket" because `[3]` and `[x]` are not concentrations.

## Readings for states, couples and tables

From listening to what the review screen said (`tests/test_speech_chem_fixes.py`):

- A state with conditions, `(aq, 0.10 M)` or `(g, 1 atm, 298 K)`, reads the state and then each
  condition: "aqueous, 0.10 molar", "gas, 1 atmosphere, 298 kelvin". Only a number with a unit
  is read this way; any other condition leaves the markup read as it was. `M` is "molar" only
  here, inside a state.
- A `/` between two species (`Cu²⁺/Cu`, `Cl₂/Cl⁻`) is a redox couple and reads "slash". A `/`
  after a bracket or a closing parenthesis, or between italic letters, is still "divided by".
- A half-reaction table (species, an arrow in a cell of its own, species) reads each row with
  the arrow between the species ("reacts to form"), not "right arrow" in a cell alone.
- `↑` after a species in a reaction reads "gas given off" and `↓` "precipitate" (elsewhere "up
  arrow", "down arrow").
- An asterisk after a nuclide (`⁶⁰₂₈Ni*`) reads ", excited state". An asterisk after another
  species is not guessed at.
- In a chemistry row, a unit after a decimal number reads as a unit (`0.0592 V`: V is also
  vanadium), and `mol`, `L⁻¹`, `s⁻¹` side by side read as one rate unit ("moles per liter
  second"). A whole number before a symbol stays a coefficient (`2 K`).

Left as they are: an aligned block of half-reactions reads "row 1: row 1:" (a label row of the table
reading, not chemistry), and two-letter symbols are spelled "C u"; the ion names ("sulfate") are never
said.

## What a screen reader says (MathCAT and SRE)

The speech above is ours. A student's screen reader reads the MathML in the page: NVDA 2026.1
and JAWS with MathCAT, MathJax and ChromeVox with Speech Rule Engine. `scripts/screenreader_speech.py`
runs our MathML and the gold's through both and reports where they differ, with a flag for
whether MathCAT recognized the input as chemistry (it marks `data-chem-formula` or
`data-chem-equation`; `docs/eval.md`, "Speech under screen-reader engines", has the commands and
what the numbers do not show). Build the engines once:

```
scripts/speech_oracles/build.sh     # MathCAT v0.7.7 from source (rustup into ~/.cargo, no sudo),
                                    # SRE 4.1.5 from npm; into .local/speech-oracles/
uv run python scripts/screenreader_speech.py --items after.jsonl --gold data/dev-v2/dev \
  --sections chemistry-atoms-first latex-chemistry
```

`intent` makes MathCAT treat the expression as chemistry; it does not change how a formula is spelled.
MathCAT splits a state out of an `mtext` only when the text is shorter than four characters, so `(s)`
works and `(aq)` does not, which is why the shape below writes a state as three tokens.

## MathML shape (pipeline 0.5.2)

A student's screen reader follows the MathML, so the shape decides what is said. The converter
(`validate.safe_latex_to_mathml`, the one place MathML is made from LaTeX for equations, table
cells, review edits and the notation memory) now rewrites a converted tree in two
steps: `pipeline/mathml_shape.py` for all math and `pipeline/chem_mathml.py` for chemistry.
MathCAT's chemistry rules (`src/chemistry.rs` of the version the oracle builds) decide the
chemistry shape:

| Written | Shape | Why |
|---|---|---|
| an element symbol | one `mi` per symbol (`<mi>Na</mi>`); `NaCl` is two. Beside other math a one-letter symbol keeps `mathvariant="normal"` | MathCAT marks an element `mi` or `mtext`; one token per symbol is what its own repairs aim for. With `intent` on the root no style is needed, and Speech Rule Engine reads an explicit one aloud ("normal H") |
| a count or a charge | on the last symbol of the species (`msub`, `msup`, `msubsup`); `SO4^2-` is `S` then `msubsup(O, 4, 2−)` | the shape MathCAT writes itself for sulfate |
| a state `(aq)` `(s)` `(l)` `(g)` after a species | `mo (`, `mi aq`, `mo )` | an `mtext` of four characters is not taken apart (`(aq)` read "(aq)"), one of three is |
| a nuclide of an element, or the electron | `mmultiscripts(C, mprescripts, 6, 14)` | an empty-based `msubsup` is read "C with 2 prescripts"; MathCAT checks the numbers against the element. A neutron, proton, positron, alpha, beta or gamma, and an excited nuclide (`Ni^*`), keep the converter's shape: MathCAT has no rule for them (it reads the star "super times" and then no longer takes the nuclide as one) |
| an arrow | `mo`; a labeled arrow is the `mo` and its label in a `mover` | the `mstyle` and `mpadded` around `\xrightarrow` made MathCAT fail with "Pattern match/replacement failure" and say nothing, once the symbols are `mi` |
| a formula or reaction on its own | `intent=":chemical-formula"` or `":chemical-equation"` on the `math` element | MathCAT reads `intent` only there; a small reaction (`H2 -> O2`) is under its own likelihood threshold without it |

The forms of the `\ce` subset ("Writing it: `\ce`") in this shape: a state with a condition
(`(aq, 0.10 M)`) stays one `mtext` because MathCAT has no rule for a condition (it reads the text;
our own reading says "aqueous, 0.10 molar") and counts as evidence like a plain state; the gas
and precipitate marks are the operators `↑` and `↓` after the species (MathCAT reads them
"up arrow", "down arrow" and keeps the equation chemistry; our reading says "gas given off",
"precipitate"); the excited nuclide is as above. Every one of them reads through both our speech
(`tests/test_mathml_shape.py`) and MathCAT (`tests/test_screenreader_shape.py`).

A bare word of capitals is not evidence by itself, because `ON`, `IS`, `SO`, `IN`, `OK`, `PH`,
`NY`, `FBI`, `CPU`, `HIV` and `V_{\text{IN}}` are words and acronyms as often as formulas: a
multi-symbol `mtext` needs a lowercase letter (`NaCl`, `HCl`, `NaOH`), or a count or charge, or a
state, or a coefficient in front of it, or a bracket pair with a count on it (`Ca(OH)_2`, where `OH`
is then a group), or a reaction arrow with such a species somewhere in it; an arrow between two
bare words does not count. An `mi` word that is not upright (`\operatorname{Co}`, `\mathit{Na}`)
is not a symbol. `tests/test_chem_mathml.py` keeps a list of words, acronyms and units that must
convert exactly as before.

A row is chemistry only with evidence: a symbol with a count or a charge, a nuclide prefix, two
or more symbols side by side that spell elements, or a state after `(aq)` (the reading of a row
follows `speech_chem.is_species`, above; this paragraph is the converter's shape). A lone
`\text{H}` (hydrogen or a variable), `\text{No}`, `\text{Pa}` or `\mathrm{d}x` is left as it was.
A count is 2 or more: no formula writes 0 or 1, so `\mathrm{B}_0`, `\mathrm{H_0}` and
`\mathrm{C}_1` are constants; a prefix of a nuclide is numbers (`{}^{14}_{6}`), never a degree
sign (`37\,{}^\circ\mathrm{C}`); and a formula below a letter (the partial pressure
`\mathrm{P}_{\mathrm{H_2}}`) is reshaped but makes no `intent`.

Every spelling of a formula is the same MathML. The converter writes `\mathrm{H}_{2}\mathrm{O}`
as an `mrow` round each letter and round the count (the braces, and the braces
`_rewrite_upright_letters` adds to keep one upright letter upright), `\mathrm{CO}_2` with the
count on the group `CO`, and `\mathrm{H_2O}` inside an `mrow` of its own. Before a row is
checked for evidence, `chem_mathml._ungrouped` takes off a group of one token, reads a script's
base of upright letters that spell symbols all the way (`CO`, `SO`, `NH`, `Na`) as that formula,
and a chemistry group with no bracket inside a chemistry row joins the row; all on copies, so
a row that is not chemistry is left as it was. `\mathrm{H}_2\mathrm{O}`, `\mathrm{H_2O}` and
`\text{H}_2\text{O}` then carry the same `intent` and the same tree (before, only the last two
had `intent`: a reader that follows it heard water in one spelling and letters in the other).
On the 163 LaTeX readings of the w19 fixtures, three more take `intent` (`{}^{12}\mathrm{C}`,
`{}^{235}_{92}\mathrm{U}`, `\mathrm{C_{12}H_{22}O_{11}}`, whose braced counts hid them), 26
change shape only, and neither our reading nor MathCAT's changes on any.
Chemistry beside other math (`rate = k[NO2]^m`, `K_w = [H3O+][OH-]`, `ΔG°`) is reshaped but gets no
`intent`: MathCAT would read the whole expression as one formula, and an `intent` on a part of a
row is ignored. The two `intent` values are the only ones any allowlist accepts, and only on
`math` (`core/mathml_intent.py`; `validate.check_mathml`, `safe_html.sanitize_mathml` and
`web.mathml.sanitize_mathml` refuse anything else in what they are given; the page writer adds
`:unit` to unit tokens itself, docs/mathml-alttext.md; `tests/test_chem_mathml.py`). `intent` does not
change how a formula is spelled aloud ("cap h, sub 2 cap o" either way); it makes MathCAT take the
expression as chemistry, with the state words and arrow phrases that follow.

For all math: `^\circ` after a symbol is the degree sign U+00B0 (U+2218 stays between two things,
`f \circ g`); `\overline` and `\underline` use the macron and the low line, not U+2015, which
Speech Rule Engine reads as "quotation dash". Matrices (`pmatrix`, `bmatrix`, `vmatrix`), `cases`,
`aligned`, `\lim` and `\sum` were already read as matrices, determinants, cases, lines and limits
by both engines (checked, `tests/test_screenreader_shape.py`), so they are unchanged.

The review screen and `alttext` read the new shape the same words as before
(`tests/test_mathml_shape.py`). Review carry compares an equation's LaTeX and display, not its
MathML or reading (`web/carry.py`), so an accepted equation of an earlier upload is still carried
when the MathML is made another way; the fingerprint is the picture's hash and does not change.
A carried accept keeps the new fix's own equation (its MathML shape and reading) and copies only the
decision; an edit is the person's words and is copied whole. The step cache key holds the pipeline
version, so a re-converted file asks again. Where the shape goes: the student file and the review
screen draw an `intent` equation's symbols upright by one CSS rule each (`assemble.py`,
`web/static/app.css`); the EPUB export drops `intent` (it is not in the EPUB 3 MathML schema:
epubcheck 5.4.0 reports RSC-005) and keeps everything else; Canvas and the Common Cartridge
exports carry the MathML as it is.

An upright symbol keeps `mathvariant="normal"` only beside other math (a rate law, an equilibrium
constant), because our own reading (`pipeline/speech_chem.py`) needs it there to tell the `H` of water
from an enthalpy `H`, and Speech Rule Engine says the style aloud ("normal H"). Where `intent` says the
whole equation is chemistry the style is left off, the review screen's reading puts it back
(`speech._restore_upright_symbols`), and the standalone file draws the symbols upright with one rule
(`math[intent] mi { text-transform: none }`). Canvas has no stylesheet, so a Canvas page draws them
italic.

The repair that hangs a script on the group before it (`(a+b)^2`, `[A]_0`) is for every equation, not
only chemistry, and so are the arrow and the element-symbol repairs.

## Accuracy

The low primary score on chemistry (`exact_lenient`) is mostly a scorer artefact: it compares the shape
of the MathML, and a reading that says the same chemistry in another shape is wrong on it. On held-out
sections 0.560 of the equations are right as chemistry, against 0.135 on the primary
([results.md](results.md#earlier-held-out-and-development-results)).

The chemistry scorer is `eval/equations_chem.py` (`exact_chem` in the document task's pairs), a labeled
secondary beside the primary, computed for chemistry gold only. It starts from the symbols stream and
forgives only spelling: upright, italic, `mtext` or bold letters; a long or a short arrow; box-drawing
or plain bars; the two delta characters; a number split in two tokens; a closing parenthesis of the
sentence inside the gold equation. A different count, charge, element, state, coefficient or arrow kind,
a script moved between sub and super, and a missing or extra part are all wrong. "Chemically right" is
`exact_chem` or an earlier rung (stream v2, the symbols scorer). The measurements behind this page are
in git ([history.md](history.md)).

## What does not work yet

- **A reaction with a label over the arrow** (`CaCO₃(s) →Δ CaO(s)`) set as TeX does is one line now;
  a label that is not `∆`, `Δ`, `heat` or `light`, or one that is taller than
  a script, still cuts it, and so does an electron-capture line (`+ e⁻ → ⁷₃Li`) of the authored
  document.
- **Formulas that the PDF set at one size** and **formulas in a table cell** (the cell text is
  flat; docs/tables.md).
- **Three-part arrow labels** and `<=>>`: refused, the picture stays with a decision. A two-part label is read aloud as "right arrow
  with 600 degrees Celsius below and electrolysis above", not as "reacts, with ..., to form".
- **The primary and symbols scorers reward the spelling of the gold**, so a change that is right
  for a reader (the group a bracket's script belongs to, an arrow as an operator) can lower them
  on gold made by the older converter. `eval/equations_chem.py` is the score for chemistry that
  does not ("Accuracy"); the primary stays as registered.
- **The prompt's one `\mathrm` example** (a state symbol with a concentration) is older than the
  `\text` shape the converter now writes, and the table prompt (`models/prompts/table.md`) does
  not teach `\ce`, though `table_step` expands it. A candidate that fixed both (and added states
  with conditions, marks, the excited nuclide, half-reactions, couples and cell notation) was
  re-recorded on the dev sets and did not move chemically right (-0.5 points on 385 gold
  equations), so it is not in the prompts.
- **Real screen readers were not run.** MathCAT and Speech Rule Engine were, built from source
  ("MathML shape"); what NVDA, JAWS and VoiceOver say with their own settings and what VoiceOver
  does with `intent` and `mmultiscripts` is the manual test of docs/mathml-alttext.md and was not
  done.
- **MathCAT reads some nuclear particles as math** (a neutron, proton or positron with prefix
  numbers, an excited `*`), and Speech Rule Engine says "normal" before a one-letter symbol
  beside other math ("MathML shape"; an equation that is all chemistry has no style to say):
  both are in the engines, not in the markup we can change.
