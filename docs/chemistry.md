# Chemistry

How formulas, ions, reactions and nuclides are written as MathML, checked and read aloud. It is the
weakest area of the converter ("Accuracy"), so check a change here on real chemistry pages.

A formula is handled as maths: `CO₂` in a sentence is a small inline equation. A listener can step into
it and hear its parts, and it goes through the same checks and exports as any equation.

## From LaTeX to a formula

1. The model writes a formula as ordinary LaTeX or as mhchem, `\ce{SO4^2-}`. The converter to MathML does not know `\ce`, so
   `equation_step.read_latex` writes it out first (`chem.convert_ce_commands`): `\text{SO}_4^{2-}`.
   **All LaTeX from a model or a person goes through `read_latex`**: equations, table cells, the page
   reader's answer and a reviewer's edit.
2. `validate.safe_latex_to_mathml` makes the MathML and `chem_mathml.shape_chemistry` gives it the shape
   screen readers know ("MathML shape").
3. `chem_check.py` compares the species with the PDF's own characters, where it has any.

`\ce` is supported in part: species with counts and charges, states, coefficients, simple arrows with up to two
labels, bonds and nuclides. The list is in the docstring of `pipeline/chem.py`. Anything else, such as `<=>>`, is **refused and
never guessed**: the LaTeX check fails with `unsupported_ce`, the equation stays a picture and a person is
asked. In the review screen's edit box the message says to write it as ordinary LaTeX, and nothing is saved.

## What counts as chemistry

`chem_mathml.has_evidence` decides this for a row of an expression, and it is the only place that does. The page's MathML and our
speech both use its answer. If you add a rule elsewhere, the review screen will read aloud something else than the
student's screen reader.

It errs on the side of maths, because calling maths chemistry changes what is said: `\mathrm{V}(s)` is a
function of s and not a solid, `\mathrm{Re}_2` may be a Reynolds number, and a lone upright H or N is left alone.

## MathML shape

MathCAT (used by NVDA and JAWS) finds chemistry by the structure of the MathML, so the structure decides what a student hears.

| Part | Written as | Why |
|---|---|---|
| Element symbol | one `mi` each | Otherwise a formula is read as a word |
| Count or charge | on the symbol or bracket it belongs to | Otherwise "a plus" for the charge of `Na⁺` |
| State | three tokens, `(` `aq` `)` | MathCAT does not recognise `(aq)` in one token |
| Nuclide | `mmultiscripts` | Read as "carbon 14" |
| Reaction arrow | `mo` | Read as an arrow and not as a letter |
| An expression that is all chemistry | `intent` on `math`: `:chemical-formula` or `:chemical-equation` | Tells MathCAT that it is chemistry |

Upright symbols have `mathvariant="normal"` only beside other maths. Speech Rule Engine says "normal H" for it, so it is left
off where `intent` is set, and the page's stylesheet draws those symbols upright. Canvas has no such
stylesheet and shows them in italics.

## Reading it aloud

`speech_chem.py` makes the words for the review screen and Listen.

| Page | Spoken |
|---|---|
| H₂O | H 2 O |
| SO₄²⁻ | S O 4 charge 2 minus |
| 2 H₂ + O₂ ⇌ 2 H₂O | 2, H 2 plus O 2 is in equilibrium with 2, H 2 O |
| Ag⁺(aq) + Cl⁻(aq) → AgCl(s) | A g plus aqueous, plus C l minus aqueous, reacts to form A g C l solid |
| [H₃O⁺] = [OH⁻] | open bracket H 3 O plus close bracket equals open bracket O H minus close bracket |
| ¹⁴₆C | carbon 14, atomic number 6 |

- **Only what is printed is said.** SO₄²⁻ is never "sulfate" and a bracket is never "concentration of": a reviewer
  must hear what is on the page to notice an error in it.
- **Things that differ must sound different.** "Charge" stands before a number, and a coefficient is
  followed by a pause, so neither is heard as a count.
- **A line is a bond only where an atom has one to give** (`chem_valence.py`): "single bond" in CH₃–CH₃, "hyphen" between two whole
  molecules, and the printed sign where the page does not settle it.

## Hearing what a screen reader says

```bash
scripts/speech_oracles/build.sh        # once: MathCAT from source and Speech Rule Engine, in .local/
uv run python scripts/screenreader_speech.py '<math>...</math>'
```

`tests/test_screenreader_shape.py` runs both engines and needs that build. The rest is in `tests/test_chem_*.py`
and `tests/test_speech_chem*.py`. Real screen readers with their own settings have not been tried
([device-checks.md](device-checks.md), check D5).

## Accuracy

On held-out textbook sections, 0.560 of the equations were right as chemistry, against 0.135 on the primary score, which
compares the shape of the MathML and marks a right formula in another shape as wrong
([results.md](results.md#earlier-held-out-and-development-results)). On the newer fresh5 set 0.333 were right (41 of 123,
[eval-equation-fresh5.md](eval-equation-fresh5.md)).

## What does not work yet

- Arrows with three labels, `<=>>`, and conditions with an unlisted unit are refused.
- An arrow with two labels is read "right arrow with … above and … below" and not as a reaction.
- A bond written with `\ce` (`\ce{CH3-CH3}`) is said "hyphen"; the same bond in ordinary LaTeX is "single bond".
- MathCAT reads a neutron, proton or positron with its numbers, and an excited nuclide (`*`), as maths.
- Speech Rule Engine says "normal" before a one-letter symbol beside other maths.
