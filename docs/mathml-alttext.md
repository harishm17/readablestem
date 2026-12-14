# MathML `alttext` from the stored speech (T2-24)

Status: built, **off by default** (`MATHML_ALTTEXT=false`). Do not switch it on for users
until a person has run the manual test below and recorded the result at the end of this
page.

## What the switch does

Each converted equation already has a plain-English reading, made by
`pipeline/speech.py` and stored on the fix (`EquationFix.speech`). The review screen shows
it. The downloaded HTML keeps MathML only, so a screen reader voices the math itself.

With `MATHML_ALTTEXT=true`, `assemble.render_html` also writes that stored reading as the
`alttext` attribute of the equation's `<math>`:

```html
<math display="block" alttext="x equals y squared">...</math>
```

Only the attribute is added. The MathML inside is unchanged, there is no `aria-label`
(that would hide the structure, see the `speech.py` docstring), and nothing is written
when an equation has no stored reading or the reading is longer than 300 characters (a
cut-short reading would mislead more than none). The text is escaped like every other
attribute. The pipeline and the review screen's re-render both read the setting, so a
downloaded file and a re-rendered one agree.

## Why it is off

`alttext` is a fallback label, and screen readers disagree about when it wins over the
math structure:

- Readers that voice the MathML (NVDA with MathCAT, JAWS with its math reader, VoiceOver
  in Safari) may ignore it, in which case it is harmless.
- Some readers, and some browsers' accessibility trees, use `alttext` as the whole name
  of the equation. Then the reader hears our sentence and cannot step through the
  equation (exploration, navigation by fraction or root, braille math). That is a loss for
  the users who need the structure most.
- Where the math does not render at all (old browsers, some LMS viewers), `alttext` is the
  only thing a reader gets. That is the gain.

Which of these happens is a property of the reader and its settings, so it has to be
checked, not assumed. Our readings are also not yet reviewed by a math-fluent screen-reader
user (T2-23 improved matrices, cases, nuclides and units).

## The principle: a word only when the expression itself says it

The speech says an interpreting word (a function, a unit, an element, "the concentration of",
"cases", a name as a word) only when the expression itself makes that reading unambiguous.
Otherwise it reads the symbols as written ("cap F", "R e", "A B"). A spelled reading is safe, a
confident wrong word is the worst result, so a rule that would interpret on weaker evidence is
narrowed or deleted. What counts as the expression's own evidence: a group right after a
function name; a number and a space (or a decimal) before a unit word of two letters or more; a
species by itself (a counted formula, two or more element symbols that spell elements, a
charge, anything after `(aq)`: `speech_chem.is_species`, the one test the states, the arrow, "the
concentration of" and the chemistry row all ask; docs/chemistry.md) for chemistry; the author's
`cases` environment for cases; a joined
upright token that is a function name, a unit or a lowercase word. A lone `(s)` after a letter, a bare
`(x)` after an element name, one upright capital after a variable and a joined token of capitals
(`AB`, `HA`, `CPI`) are not evidence.

## Shape for screen readers

What a student's reader says depends on the MathML as much as on `alttext`, and `alttext` is off
by default, so the shape the converter writes is the main thing (pipeline 0.5.2; the details and
the measurements are in docs/chemistry.md, "MathML shape"):

- Chemistry is one `mi` per element symbol with its count or charge on it, a state as
  `(` `aq` `)`, a nuclide as `mmultiscripts`, an arrow as `mo`, and `intent=":chemical-formula"` or
  `":chemical-equation"` on `<math>` when the whole equation is chemistry. MathCAT (NVDA, JAWS) then
  says "aqueous" and "reacts to form"; the only `intent` values accepted anywhere are those two.
- `^\circ` is the degree sign U+00B0 (read "degrees"), not the ring operator that Speech Rule
  Engine reads "composed with"; `\overline` and `\underline` are read "bar".
- Matrices, determinants, `cases`, aligned lines, limits and sums are `mtable`, `munder` and `msub`
  elements that MathCAT and Speech Rule Engine already read as rows, columns and limits.

One normal form, `pipeline/mathml_shape.normal_form`, is applied by the LaTeX writer, by the page
writer (`safe_html.sanitize_mathml`, so MathML stored earlier is also written clean) and to the
LaTeXML source MathML at ingest:

- A function name is one identifier, `<mi>`: `sin`, `cos`, `max`, `det`, `gcd` and `lim` are one
  `mi`, never `s` `⁢` `i` `⁢` `n`, which a reader spells; the limits of `\max_x` and `\lim_{x\to 0}`
  stay a script on that `mi`. `Pr` is one name like the others: `\Pr`, `\operatorname{Pr}` and
  `\mathrm{Pr}` are `<mi>Pr</mi>` and are read "probability". An italic run `Pr` stays two letters
  (the Prandtl number is not the probability).
- A name that is not a standard function is marked by the reading, not guessed by the
  converter: the reading prompts (`models/prompts/`, each prompt that asks for LaTeX) tell the
  model to write an upright, bold or sans-serif name as `\operatorname{...}` and a word, label or
  unit as `\text{...}`, and italic letters stay separate symbols unless the page plainly writes a word.
- `\operatorname{...}`, `\operatorname*{...}` and a name inside or around a weight command
  (`\mathbf{\operatorname{rref}}`) are one `mi`, the same as a TeX function name; spacing commands
  and inner fonts in the argument are dropped, hyphens and digits stay (`SHA-256`,
  `NFA-to-GNFA`), and the weight is not kept (`pipeline/operator_names`, written around
  latex2mathml, whose own tokenizer takes letters only and wrote an empty `mo` for the rest).
- The pass reads a command only where latex2mathml does: `\operatorname` after an even run of
  backslashes (`\\operatorname{rank}` is a line break and letters, as in TeX); nothing inside the
  arguments the library takes as text (`\text`, `\textrm`, `\mbox`, `\hbox`, `\tag`, ...), inside
  `\verb` or in a comment; and a name is put back only into the `<mo>` the library wrote for
  `\operatorname`. If a marked name does not come back exactly once, or the placeholder
  (`qzxjkvwq` and the number of the name in letters, a run of consonants no reading writes by
  chance) is left anywhere in the output, the writer raises `LatexConversionError` instead of
  showing it.
- An argument that is not a name (`\operatorname{log_2}`) is set as upright maths. An empty
  `mo`, `mi` or `mn` is a failed check (`mathml.structure`, `empty_token`), except what is
  empty on purpose: a null delimiter (`\left.` and `\right.`, an `mo` with `fence` or `stretchy`),
  the empty base of a script (`{}^{14}C`, `x'`), and a token that is only no-break spaces.
- A name of two letters or more that the converter finds as `<mo>` (LaTeXML or a stored page) is
  written as `<mi>` too, so the speech, the comparison with a gold MathML and the scorers see
  one form (`core.mathchars.is_name_text`). A single letter stays an operator (`<mo>T</mo>` in
  `A^T`, `<mo>d</mo>` in a differential), and so do the words that join two things
  (`WORD_OPERATORS`: `mod`, `and`, `or`, `xor`, `not`, `if`, `iff`, `in`, `choose`,
  `otherwise`), which are one list for the normal form, the scorers and the speech.
- An upright word is one token: `\mathrm{Hz}`, `\text{min}`, `\operatorname{rank}` and a stored
  `<mi>` per letter are one multi-letter upright `<mi>`, on the page and in the speech (the
  speech runs the same normal form on any MathML it reads: a stored reading, a table's, Listen's,
  a book's), so the alt text and the page say the same about a name.
- A name applied to an argument carries the function application, the invisible operator
  U+2061 (`<mo>&#x2061;</mo>`), right after it, decided once on the MathML as given
  (`mathml_shape.applies_to_argument`). A name written as an operator (`\min`, `\det`,
  `\operatorname{...}`, `<mo>min</mo>`) is applied when an operand or a group follows
  (`2\min x`); a name written as letters (`\mathrm{min}`, `<mi>min</mi>`, an upright name of
  TeX's list, `core.tex_functions`) only when a group follows it closely: a bracket, `\left(`,
  `|x|`, `\|x\|`, an `mfenced`, a script on a group. A space before the group, or a number and a
  space before the name, says what the letters say: `5\,\mathrm{min}\,(\text{approx})` is "5
  minutes (approx)", `2\mathrm{min}(a,b)` is "2 minimum open parenthesis ...". A name that is
  also an element (`Pr`, `Re`) keeps its function marker and its word unless the row has
  chemistry evidence other than the name itself and its own brackets
  (`\mathrm{Pr}(\mathrm{NO}_3)_3`: the element, no function application on the page;
  `\mathrm{Pr}(s)` and `\Pr(A)+\Pr(B)`: the function), and a name the markup writes as letters
  with no group after it is spelled (`\mathrm{Re}` alone is "R e"). The speech never reads a marked name as a unit. The scorers drop the
  marker with the other invisible operators (`eval.equations.normalize`, which keeps it only
  with `for_speech=True`). Speech Rule Engine reads it as a function application: ClearSpeak says
  "of" between the name and its group (`rank A` is "rank of A"), MathSpeak says nothing for it.
- A unit written upright after a quantity is a unit, whole: the token is the unit when it is one
  (`\mathrm{mol}`, `\mathrm{Hz}`; "Fe" is never an F and an e), and it never ends inside
  letters typed together (`2\,\mathrm{CO}` is "2, C O", not two coulombs and an O, while
  `2\,\mathrm{C}` and `500\,\mathrm{MW}` are units). A quantity is a number
  (`2\,\mathrm{h}`), a number times a constant (`2\pi\,\mathrm{rad}`) or a variable after a
  space when the token is a unit word of two letters or more (`n\,\mathrm{mol}`; one letter
  after a variable is a letter: `n\,\mathrm{F}\,E` is "n cap F cap E"), and a spaced run after a
  decimal reads whole (`9.8\,\mathrm{N/kg}`); a measurement over a unit is one measurement
  (`\frac{2\,\mathrm{m}}{\mathrm{s}}` is "2 meters per second"); a thin space between units is
  a product (`kg\,m/s^2`). A token that is an element symbol too (`C`, `H`, `K`, `S`, `Pa`,
  `Cd`) is the unit when a space separates it from the number (`2\,\mathrm{C}` is two
  coulombs) and the element when it is tight against a whole number (`2\mathrm{C}` is two
  carbon); a pure element (`Fe`, `Na`, `Mg`) is never a unit. A script on a name that takes
  limits is said (`\max^2 f`: "the maximum squared of f").
- A degree sign before a scale is one unit: `25\,^\circ\mathrm{C}` and `98.6^\circ F` are the
  number and `<mi mathvariant="normal">°C</mi>`, which MathCAT says "25 degrees celsius" (it
  said "cap c pre super degrees": the converter writes the degree as a script on an empty base
  or a space). A degree on an empty base with no scale after it goes onto the number before it
  (`30\,^\circ` is "30 degrees"); an isotope's empty base (`{}^{12}\mathrm{C}`) is not touched.
- Nothing in a quantity is a function: after a number, a space and unit or species words, an
  upright token before a bracket gets an invisible times U+2062 (`<mo>&#x2062;</mo>`), so
  `4.7\,\mathrm{g}\,\mathrm{K}\left(\frac{1\,\mathrm{mol}}{39.10\,\mathrm{g}}\right)` is "cap k
  times" and not "cap k of" (`mathml_shape.mark_quantity_products`). A function name keeps its
  application (`f(x)`, `\max(a,b)`, `5\,\mathrm{min}(a,b)` are unchanged), and letters an
  invisible times parts are not joined into one name (`m⁢s` is metres times seconds, not
  milliseconds). Letters are joined only in a row: a script's base and its subscript are two
  places, so `\mathrm{K_a}` and `\mathit{v_x}` keep their subscript ("cap K sub a"; before,
  `<msub><mi>Ka</mi></msub>`, a script with no subscript, read "K a").
- What the speech reads as a unit is marked for the reader: the page writer
  (`safe_html.sanitize_mathml`) runs our own reading once and writes `intent=":unit"` on each
  token whose unit name it said (`speech.unit_tokens`), so MathCAT says "metres seconds to the
  negative 2 power" and "kilo-grams" where it said "m s" and "kg"; a token our reading says as
  a letter is not marked (the `K` of "0.12 moles K", potassium, which MathCAT would call
  kelvins, and the letter of `5\,\mathrm{J/kg\ K}`). The mark is the writer's
  own: `:unit` in stored or model MathML is refused like any intent other than the chemistry
  two, and the EPUB drops every `intent` in maths (epubcheck refuses the attribute).
- A row is chemistry only with evidence: two or more species, a reaction arrow between species,
  `(aq)` or two state symbols after species (one `(s)`, `(l)` or `(g)` is not
  evidence), a charge, `\ce`, or the chemistry intent. One upright capital
  with a script (`\mathrm{C}_1 e^x + \mathrm{C}_2`, `\mathrm{B}_0`, `\mathrm{H}_0`) is a
  constant and one upright `e` with a power (`3\mathrm{e}^{i\pi}`) is Euler's number, each read as
  the capital with its subscript or the letter. "The concentration of" is decided once for an
  expression: when any bracket holds a species, or a delta stands before a bracket of a formula
  (`\Delta[\mathrm{NO}]/\Delta t`), or two or more brackets each hold only an upright formula (a run
  of capitals, a letter with a count: `k[\mathrm{NO}]^2[\mathrm{O}_2]`), every bracketed upright
  letter or formula in it is a concentration (`[A][B]/[C]`), otherwise none is; a bracket round a
  charged letter, a count or a formula counts (`K_a=[\mathrm{H}^+][\mathrm{A}^-]/[\mathrm{HA}]`: all
  three are concentrations). A two-letter element symbol with a count of two or more is a formula
  (`\mathrm{Cl}_2`) unless it names a dimensionless group (`\mathrm{Re}_2` keeps "sub"). Capitals in
  an `mtext` that spell element symbols (`NO`, `CO`) are said as letters.
- TeX's function names are one list, `core.tex_functions` (the 32 names the LaTeX kernel defines,
  the ten of them that take limits, and the one name added, `mod`). The speech tables, the
  name pass, the canonical form, the layout's maths words, the slide text rule, the allowed
  command list and the scorers' name patterns read it or derive from it, and each says what it
  adds or leaves out.
- A cell the writer left empty in the LaTeX carries `data-typed-empty="true"` on its `mtd`,
  only in a table where an entry is what an empty cell is: the matrix family, an `array` of two
  or more columns, a one-column `array` inside fences (a vector), `cases`
  (`mathml_shape.mark_typed_empty_cells`, written only by the LaTeX converter; kept by
  `serialize_mathml`, the sanitisers and, for the speech, `normalize`). A `data-*` attribute is a
  global attribute of MathML Core, so no renderer or screen reader reads it. The speech says
  "blank" for a marked cell and counts it (`row 1: a, blank`; "the 3 by 1 column matrix; row 1:
  1; row 2: blank; row 3: 3"). An empty line of `gathered`, of a one-column `array` that is not
  fenced and of `aligned` is spacing, as is the space after a row break (`\\[2pt]`, never read).
  An unmarked empty cell (book MathML puts an empty column after every entry) is said only
  inside a column that has an entry; a column or a row of them is layout spacing. A typed cell
  is never guessed away (a trailing `&` is read as the blank it typed), and bars round a table
  that is not square make a matrix (`\begin{vmatrix}1&2&3\\4&5&6\end{vmatrix}` is "the 2 by 3
  matrix"). A `\multicolumn{n}{spec}{x}` is one cell with `columnspan` n. Braces around a table
  are a matrix fence (`Bmatrix`). A lone `{` is cases when the writer wrote `cases`: the
  converter records the environment (`data-cases="true"`, from `mathml_shape.record_tables`),
  and a `cases` whose rows are aligned equations (`x+y&=1`) is a system. A brace drawn round any
  other table (`\left\{\begin{array}...\right.`) is a system when aligned; cases when every row
  is a value (no relation-class operator, no condition word: `|x|`, `\sum` and a text are values)
  and a typed condition (a relation or a word such as "if" or "otherwise" after it);
  a matrix when every cell holds a plain value; otherwise read as written ("brace, row 1: ..."),
  never "matrix" and never "cases". A condition gets "if" only when it states one, and a cell that starts with a relation
  (`\in A`) goes on with the value; a `cases`
  cell of plain values is read as written. An augmented matrix says its bar where the
  column changes ("row 1: 1, 0, vertical line, 5"); a bar in a ruled or value table
  (`\begin{array}{c|c}`, `\hline`) is not said.
- Every `mtable` the converter writes carries `data-aligned-rows`, "true" for the rows of one
  equation and "false" otherwise, from the environment it rewrote (`aligned`, `align`, `split`,
  `gathered`, an `array` set up as `a & = & b`): the speech reads it and never decides it. MathML
  with no record (a book's, stored before it) is guessed once, in the normal form
  (`mathml_shape._guess_aligned`): the whole equation with its columns aligned, or a cell that
  begins with a relation. The rows of an equation have no marked empty cells: an empty one is
  alignment.
- `\Big.`, `\bigl.`, `\Bigr.` and `\middle.` are the null delimiter `\left.` is: an empty
  fence, drawn and read as nothing (the converter wrote a period).
- A table has as many rows as the LaTeX wrote. latex2mathml drops the last row when its final
  cell is empty (`\begin{pmatrix}1&2\\3&\end{pmatrix}`); the writer puts `{}` in such a cell
  first, and `check_mathml(mathml, latex)` fails a table with fewer rows than the LaTeX
  (`lost_row`).
  `\mathrm{Cov}` and `\mathbf{LUx}` stay one `mi` per letter, because TeX does not say whether
  they are a name; the equation checks name that case (`check_equation.md`, `verifier.py`): the
  same name written as plain letters or in `\mathrm` is a name written as separate letters, and
  `\text` against `\mathrm` on a plain word is ignored.
- Digits are never styled: no `𝟏𝟎` and no `mathvariant="bold"` on `mn` (the double-struck digit
  symbol stays).
- A converter attribute that no engine or MathML Core uses is dropped (`mathvariant` on `mo`).
- A prime is an operator in the superscript, `<msup><mi>f</mi><mo>′</mo></msup>`, not an `mi`.
- Every table carries `data-aligned-rows` ("true" for the rows of one equation, "false" for a
  matrix, a ruled table, an array of entries), so the page and the alt text agree on what a table is.

The stored speech of a document made before this is not rewritten; the page's MathML is.

Both engines are run offline by `scripts/screenreader_speech.py` (`docs/eval.md`, "Speech under
screen-reader engines"). That is not a listening test: VoiceOver is not covered, and the
engines' settings are the defaults. Add chemistry to the manual test below: a formula with a
charge (SO4 2-), a reaction with states, and a nuclide; record whether the reader says "aqueous"
and "super 14, sub 6, C" or letters and "(aq)".

## Manual test with NVDA + MathCAT

You need a Windows machine (or VM) with the current NVDA, the MathCAT add-on, and Firefox
and Chrome. Test files are made with the two settings; the same PDF both times.

1. Make two copies of one conversion that has these equations: a fraction, a power, a
   square root, a sum with limits, a 2 by 2 matrix, a piecewise definition (cases), a
   nuclide such as carbon 14, and a number with a unit (5 m/s). One run with
   `MATHML_ALTTEXT=false`, one with `true`. (Offline test runs with `FAKE_MODELS` have
   placeholder equations; use a real conversion or `tests/fixtures`.)
2. Install NVDA, then the MathCAT add-on. In NVDA settings, Math: make sure the math
   reader is MathCAT, speech style ClearSpeak, verbosity Medium. Write down the NVDA and
   MathCAT versions.
3. Open the `false` copy in Firefox. With the browse cursor, move onto each equation.
   Note what NVDA says (this is the baseline). Press NVDA+Alt+Down arrow to enter math
   navigation and check you can step into the parts (numerator, denominator, matrix
   cells).
4. Open the `true` copy and repeat step 3 on the same equations.
5. For each equation, record:
   - what NVDA says without `alttext`, and with it;
   - whether it reads our sentence or its own reading (they should match the baseline);
   - whether you can still enter math navigation and step through the parts;
   - whether braille output (if you have a display or the braille viewer) still shows math
     braille and not our sentence.
6. Repeat 3-5 in Chrome.
7. Optional, if you have them: JAWS in Chrome/Edge, VoiceOver in Safari on macOS or
   iOS, TalkBack with a MathML-capable browser. Same equations, same questions.

### Decision rule

Turn it on by default only if, in NVDA + MathCAT on both browsers:

- the spoken reading with `alttext` is the same as without it (alttext ignored), or
  clearly better where the math does not render; and
- math navigation still works with it on; and
- none of the equations reads worse than the baseline.

If any reader replaces the structure with the sentence and removes navigation, leave it
off, or offer it only as an option per download ("add text labels to equations") with
that warning. Do not decide from one reader.

## Result log

| Date | Tester | NVDA / MathCAT / browser | Result | Decision |
|---|---|---|---|---|
| | | | not yet tested | off |
