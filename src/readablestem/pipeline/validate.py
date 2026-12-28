r"""Deterministic validators run before any model output is trusted.

Each validator returns `Check`s: one per rule, passed or not, so the review screen can
show what a fix passed as well as what it failed. Failures carry a category code
(`Check.code`), never the offending text, so checks can be logged and aggregated after
the document is deleted. Error-level failures block ACCEPTED; warnings only send a fix
to review.

LaTeX (`check_latex`)
    Model LaTeX is untrusted input headed for a converter, so it is checked against an
    allowlist before conversion. latex2mathml never runs TeX, but it does turn some
    commands into attributes (`\href` -> `href`, `\style` -> `style`, `\class` ->
    `class`), silently drops unknown environments, and copies unknown commands into the
    output as literal text. It also drops everything after a bare `%` (a TeX comment),
    takes the next token as the width of `\hspace` when there are no braces, and copies
    the argument of `\text`-like commands into its XML output unescaped, so `<`, `>` or
    `&` there become markup. Codes: `empty`, `too_long`, `unbalanced_braces`,
    `unbalanced_env`, `math_delimiter`, `comment`, `forbidden_command`,
    `unknown_command`, `unsupported_ce` (a `\\ce{...}` the chemistry subset could not write out,
    alone; `pipeline/chem.py`), `unknown_environment`, `bad_argument`, `markup_in_text`.

Conversion (`safe_latex_to_mathml`)
    latex2mathml 3.81.1 renders `aligned` and `gathered` as one flat row with literal
    `&` tokens, and `align`/`split` with the relation glued into the second cell. These
    environments are rewritten to `\begin{array}{rl...}` (right/left alternating
    columns, as many as the widest row needs) before conversion. The result is parsed,
    escaped specials in text (`\%`, `\_`, `\#`, `\$`) are unescaped, the tree is reshaped for
    screen readers (`mathml_shape`: degree sign, overline, labelled arrows; `chem_mathml`:
    element symbols, states, nuclides, `intent` on `math`), and the tree is
    re-serialised only if every element and attribute is on the MathML allowlist, so
    the string handed on is always well-formed, namespaced and safe to insert, even for
    a caller that skips `check_latex` and `check_mathml`.

MathML (`check_mathml`)
    Parsed with defusedxml (no DTDs, no entity expansion). Only presentation elements
    and layout attributes are allowed: no `href`, event handlers, `style`, `class`,
    colours or speech overrides (`arg`; `intent` only on `math`, with the two chemistry values,
    `:chemical-formula` and `:chemical-equation`). Token elements hold text only, and
    `math` appears only at the root. Size and depth are capped, fixed-arity elements
    must have the right number of children, and LaTeX leftovers (`\foo` or `\%` copied
    into a token) are flagged.

Alt text (`check_alt`)
    Rules from common alt-text guidance: short, not "image of ...", not a file name,
    URL or markup, not a placeholder ("N/A", "An image", "Unreadable image" or only
    symbols), and not a copy of the caption (which is read separately). Invisible
    format characters are ignored when judging the text.
"""

from __future__ import annotations

import itertools
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Final, Literal

import defusedxml
import defusedxml.ElementTree as DET
from latex2mathml.converter import convert as _latex2mathml_convert
from latex2mathml.symbols_parser import convert_symbol
from latex2mathml.tokenizer import PATTERN as _LATEX2MATHML_TOKEN

from readablestem.core.latex_groups import group_delimited_scripts
from readablestem.core.mathml_intent import ALIGNMENT_MARK, CASES_MARK, SPAN_MARK, intent_allowed
from readablestem.core.tex_functions import FUNCTION_NAMES
from readablestem.core.types import Check
from readablestem.pipeline.chem import arrows_as_operators, group_element_symbols
from readablestem.pipeline.chem_mathml import shape_chemistry
from readablestem.pipeline.mathml_shape import (
    mark_typed_empty_cells,
    normal_form,
    record_tables,
    shape_general,
)
from readablestem.pipeline.operator_names import (
    NamesLostError,
    flatten_nested_text,
    font_group_spans,
    mark_names,
    restore_names,
    sub_outside_text,
    text_spans,
)

MATHML_NS = "http://www.w3.org/1998/Math/MathML"


class LatexConversionError(ValueError):
    """latex2mathml could not convert the input. The message never contains the LaTeX."""


class UnsafeMathMLError(ValueError):
    """A MathML tree has content outside the allowlist. The message is a category code."""


def _check(name: str, code: str | None, severity: Literal["error", "warning"] = "error") -> Check:
    """A passed check when `code` is None, else a failed one with that category code."""
    return Check(name=name, passed=code is None, severity=severity, code=code)


def has_errors(checks: list[Check]) -> bool:
    """True when any error-level check failed (such a fix can never be ACCEPTED)."""
    return any(not c.passed and c.severity == "error" for c in checks)


# =========================================================================== LaTeX

MAX_LATEX_CHARS = 2000


def _words(*groups: str) -> frozenset[str]:
    """Whitespace-separated names -> set (keeps the long allowlists readable)."""
    return frozenset(word for group in groups for word in group.split())


# Commands that read or write files, run code, redefine macros, change catcodes, or
# become links/styles in the MathML. Any of these means the output is not a plain
# transcription, so it is rejected rather than "cleaned".
FORBIDDEN_COMMANDS = _words(
    """
    input include includeonly InputIfFileExists write immediate openout openin read
    closeout closein newwrite newread
    def gdef edef xdef let futurelet newcommand renewcommand providecommand
    newenvironment renewenvironment DeclareMathOperator DeclareRobustCommand
    catcode csname endcsname expandafter noexpand afterassignment makeatletter makeatother
    href url usepackage RequirePackage documentclass special includegraphics
    loop repeat jobname verb lstinputlisting verbatiminput
    class style cssId htmlClass htmlId htmlStyle htmlData
    """
)

_GREEK = """
    alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda
    mu nu xi omicron pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi
    omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega
    varGamma varDelta varTheta varLambda varXi varPi varSigma varUpsilon varPhi varPsi varOmega
    digamma varkappa
"""
_BINARY_OPERATORS = """
    pm mp times div cdot ast star circ bullet oplus ominus otimes oslash odot cap cup
    setminus wedge vee land lor lnot neg uplus sqcap sqcup dagger ddagger diamond
    triangleleft triangleright
"""
_RELATIONS = """
    leq le geq ge neq ne equiv approx approxeq cong sim simeq propto ll gg lt gt
    leqslant geqslant lesssim gtrsim prec succ preceq succeq subset supset subseteq
    supseteq in ni notin perp parallel mid nmid asymp doteq models vdash dashv
    succsim precsim gtrapprox lessapprox trianglelefteq trianglerighteq coloneqq triangleq
    leqq geqq eqsim backsim intercal colon
"""
# The negated relations the converter writes as one character (`\nleq` is U+2270). `\not` before a
# relation is the same thing, read by `_NOT_ARGUMENT` and joined by `mathml_shape`.
_NEGATED_RELATIONS = """
    nleq ngeq nless ngtr nleqslant ngeqslant nsubseteq nsupseteq nsubseteqq nprec nsucc
    npreceq nsucceq ncong nsim nparallel nshortparallel nshortmid nrightarrow nleftarrow
    nleftrightarrow nRightarrow nLeftarrow nLeftrightarrow nvdash nvDash nVdash
    ntriangleleft ntriangleright ntrianglelefteq ntrianglerighteq napprox nni
"""
_ARROWS = """
    to gets rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow
    longrightarrow longleftarrow longleftrightarrow Longrightarrow Longleftarrow
    Longleftrightarrow mapsto longmapsto uparrow downarrow updownarrow Uparrow Downarrow
    Updownarrow nearrow searrow swarrow nwarrow implies iff impliedby rightleftharpoons
    leftrightharpoons rightharpoonup rightharpoondown leftharpoonup leftharpoondown
    hookrightarrow hookleftarrow rightsquigarrow leadsto
"""
_SYMBOLS = """
    infty partial nabla hbar ell Re Im aleph emptyset varnothing forall exists nexists
    angle measuredangle triangle square degree prime cdots ldots dots vdots ddots
    therefore because top bot imath jmath wp surd backslash checkmark blacksquare Box
    complement S hslash mho smile frown dag ddag
    langle rangle lvert rvert lVert rVert vert Vert lfloor rfloor lceil rceil
    lbrace rbrace lbrack rbrack
"""
_LARGE_OPERATORS = """
    sum prod coprod int iint iiint oint bigcup bigcap bigoplus bigotimes bigodot bigvee
    bigwedge bigsqcup argmax argmin limits nolimits
"""
# The function commands are `core.tex_functions.FUNCTION_NAMES`; these are the other names
# that read as functions (`\bmod` and `\pmod` are the commands for the `mod` it holds).
_FUNCTIONS = "bmod pmod varlimsup varliminf injlim projlim varinjlim varprojlim"
_SPACING = """
    quad qquad enspace thinspace negthinspace medspace negmedspace thickspace
    negthickspace hspace
"""
_SIZING = """
    left right middle big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr Biggl Biggr
    bigm Bigm biggm Biggm
    displaystyle textstyle scriptstyle scriptscriptstyle hline nonumber notag
"""
# What kind of sign the next group is, or how much room it takes: spacing, no ink of its own. The
# group is kept and the command goes before conversion (`_rewrite_spellings`).
_CLASSES = """
    mathbin mathrel mathop mathord mathopen mathclose mathpunct mathinner smash mathstrut
    strut allowbreak ensuremath
"""
# Plain TeX font switches (`{\bf x}`, `\rm d`), written as `\mathbf{x}` before conversion
# (`rewrite_author_fonts`).
_FONT_SWITCHES = "bf rm it sf tt cal"
# Commands taking arguments. Kept separate so the tests can check that latex2mathml
# converts every allowed command with its arguments (tests/test_steps_validate.py).
ONE_ARG_COMMANDS = _words(
    """
    vec hat bar dot ddot tilde overline underline overrightarrow overleftarrow
    overleftrightarrow widehat widetilde check breve acute grave mathring overbrace
    underbrace sqrt boxed cancel xrightarrow xleftarrow dddot
    mathbf mathrm mathit mathcal mathbb mathsf mathtt mathfrak mathscr mathnormal
    boldsymbol bm text textrm textbf textit textsf texttt textnormal textup mbox
    operatorname operatorname* substack mathds mathbbm Bbb pmb frak
    underbracket overbracket underparen overparen wideparen underleftarrow underrightarrow
    xRightarrow xLeftarrow xleftrightarrow xhookrightarrow xmapsto
    bcancel xcancel phantom hphantom vphantom ddddot widecheck
    """
)
TWO_ARG_COMMANDS = _words("frac dfrac tfrac cfrac binom dbinom tbinom overset underset stackrel")
# `\multicolumn{n}{spec}{cell}`: the converter writes it as one cell with `columnspan` n
# (`rewrite_multicolumn`), so latex2mathml never sees the command.
THREE_ARG_COMMANDS = _words("multicolumn")
ENVIRONMENT_COMMANDS = frozenset({"begin", "end"})
SYMBOL_COMMANDS = (
    _words(
        _GREEK,
        _BINARY_OPERATORS,
        _RELATIONS,
        _NEGATED_RELATIONS,
        _ARROWS,
        _SYMBOLS,
        _LARGE_OPERATORS,
        _FUNCTIONS,
    )
    | _words(_SPACING, _SIZING, _CLASSES, _FONT_SWITCHES, "not")
    | FUNCTION_NAMES
)
ALLOWED_COMMANDS = (
    SYMBOL_COMMANDS
    | ONE_ARG_COMMANDS
    | TWO_ARG_COMMANDS
    | THREE_ARG_COMMANDS
    | ENVIRONMENT_COMMANDS
)


@lru_cache(maxsize=1024)
def is_allowed_command(name: str) -> bool:
    """One of `ALLOWED_COMMANDS`, or a symbol command: any that the converter's table (LaTeX's,
    `amssymb`'s and `unicode-math`'s symbols) writes as one printed character. An accent is a
    character there too, but one that needs a letter."""
    if name in ALLOWED_COMMANDS or name in FORBIDDEN_COMMANDS:
        return name in ALLOWED_COMMANDS
    code = convert_symbol(f"\\{name}")
    return code is not None and unicodedata.category(chr(int(code, 16)))[0] not in "MZC"


# Control symbols: backslash + one non-letter (spacing, escaped specials, line break).
ALLOWED_CONTROL_SYMBOLS = _words(r", ; : ! > \ { } | % & # _ $") | {" "}

ALLOWED_ENVIRONMENTS = _words(
    "array matrix smallmatrix pmatrix bmatrix Bmatrix vmatrix Vmatrix cases dcases",
    "aligned align align* gathered split",
)

# Commands whose argument latex2mathml copies verbatim into an <mtext> (its tokenizer
# takes `\text{...}` up to the first `}` as raw text, and its serialiser then unescapes
# `&lt;`, `&gt;` and `&amp;` across the whole output). `<`, `>` or `&` in that argument
# would become markup, so check_latex refuses them (`markup_in_text`).
TEXT_MODE_COMMANDS = _words("text textrm textbf textit textsf texttt textnormal textup mbox")
_TEXT_ARGUMENT = re.compile(r"\s*\{([^}]*)\}")
_TEXT_MARKUP = frozenset("<>&")

# latex2mathml takes the next token as `\hspace`'s width, so `x \hspace y` silently
# swallows the `y`. Only a braced, non-negative dimension is allowed.
_HSPACE_ARGUMENT = re.compile(
    r"\s*\{\s*\d+(?:\.\d+)?\s*(?:em|ex|pt|mm|cm|in|pc|bp|dd|cc|sp|mu)\s*\}"
)

# `\not` strikes the relation that follows it. Anything else after it (a letter, a brace, the end)
# is a slash through nothing, which the converter writes as a stray solidus.
_NEGATABLE = _words(_RELATIONS, _ARROWS)
_NOT_ARGUMENT = re.compile(r"\s*(?:[=<>]|\\([A-Za-z]+))")

_ENV_NAME = re.compile(r"\s*\{\s*([A-Za-z]+\*?)\s*\}")


def _tokens(latex: str) -> Iterator[tuple[str, str, int]]:
    """Yield (kind, value, end) for the characters that matter to the checks.

    kind is "word" (\\name), "symbol" (\\ + one character), "open"/"close" (unescaped
    braces), "amp" (&), "dollar" ($) or "percent" (an unescaped %, which starts a TeX
    comment). Everything else is skipped.
    """
    i, n = 0, len(latex)
    while i < n:
        ch = latex[i]
        if ch == "\\":
            j = i + 1
            while j < n and latex[j].isascii() and latex[j].isalpha():
                j += 1
            if j > i + 1:
                if j < n and latex[j] == "*" and latex[i + 1 : j] == "operatorname":
                    j += 1
                yield "word", latex[i + 1 : j], j
                i = j
            elif j < n:
                yield "symbol", latex[j], j + 1
                i = j + 1
            else:
                yield "symbol", "", n  # a lone trailing backslash
                i = n
            continue
        kind = {"{": "open", "}": "close", "&": "amp", "$": "dollar", "%": "percent"}.get(ch)
        if kind:
            yield kind, ch, i + 1
        i += 1


def escape_percent_signs(latex: str) -> str:
    r"""Turn every unescaped `%` into `\%`.

    In a one-equation transcription a bare `%` is always a percent sign, never a
    comment, but latex2mathml (like TeX) drops everything after it on the line. Used by
    the equation step on model output; `check_latex` still rejects a bare `%` from any
    other caller (code `comment`).
    """
    cuts = [end - 1 for kind, _, end in _tokens(latex) if kind == "percent"]
    if not cuts:
        return latex
    parts, pos = [], 0
    for cut in cuts:
        parts += [latex[pos:cut], "\\%"]
        pos = cut + 1
    parts.append(latex[pos:])
    return "".join(parts)


def _environment_name(latex: str, end: int) -> str | None:
    """Name in `{...}` right after \\begin / \\end (ending at `end`), or None."""
    match = _ENV_NAME.match(latex, end)
    return match.group(1) if match else None


def _text_argument(latex: str, end: int) -> str:
    """What latex2mathml copies verbatim for a text command ending at `end`: the braced
    argument up to the first `}`, or else the next non-space character."""
    match = _TEXT_ARGUMENT.match(latex, end)
    if match:
        return match.group(1)
    rest = latex[end:].lstrip()
    return rest[:1]


# What prints nothing: a text command with nothing in its argument, spacing, the style and
# numbering switches, grouping braces, alignment marks, line breaks and white space.
_EMPTY_TEXT = re.compile(rf"\\(?:{'|'.join(sorted(TEXT_MODE_COMMANDS))})\s*\{{\s*\}}")
_ANY_TEXT = re.compile(rf"\\(?:{'|'.join(sorted(TEXT_MODE_COMMANDS))})\s*\{{([^{{}}]*)\}}")
_PRINTS_NOTHING = re.compile(
    r"\\hspace\s*\{[^{}]*\}"
    r"|\\(?:quad|qquad|enspace|thinspace|negthinspace|medspace|negmedspace|thickspace"
    r"|negthickspace|displaystyle|textstyle|nonumber|notag|hline)(?![A-Za-z])"
    r"|\\[,;:! ]|\\\\|(?<!\\)[{}&~]|\s"
)


def prints_nothing(latex: str) -> bool:
    r"""Nothing printable is left once spacing, grouping braces and empty text arguments are
    taken out (`{}`, `\text{}`, `\quad`): the reading has nothing to show or say."""
    return not _PRINTS_NOTHING.sub("", _EMPTY_TEXT.sub("", latex))


# A sentence written as maths letters: letters, spaces and sentence marks only, two words of three
# letters or more (`I cannot read this image`). One word (`ABC`, `n!`) is a name or a product.
_PROSE = re.compile(r"[A-Za-z][A-Za-z\s.,;:?]*")
_LONG_WORD = re.compile(r"[A-Za-z]{3,}")


def words_only(latex: str) -> bool:
    r"""Everything the LaTeX prints is a sentence with no maths token: inside text arguments
    (`\text{I cannot read this}`) or in maths letters (`I cannot read this`). An author may write
    that in a formula; a model's reading of an equation that is only a sentence is no reading of
    it. A name, a formula or a relation in words is one (`\text{NaCl}`, `\text{force = mass}`)."""
    if prints_nothing(latex):
        return False
    rest = _ANY_TEXT.sub("", latex)
    if not _PRINTS_NOTHING.sub("", rest):
        said = " ".join(m.group(1) for m in _ANY_TEXT.finditer(latex)).strip()
        return bool(_PROSE.fullmatch(said)) and len(said.split()) >= 3
    rest = rest.strip()
    return bool(_PROSE.fullmatch(rest)) and len(_LONG_WORD.findall(rest)) >= 2


# A control character (C0 but the newline) in LaTeX is a backslash a JSON string ate: `\frac`
# written with one backslash decodes to a form feed and `rac`, `\theta` to a tab and `heta`,
# `\beta` to a backspace and `eta`. The letters left convert as a product of variables, so such
# LaTeX is refused (`check_latex`) and never cleaned or stripped. LaTeX from a file or typed by a
# person has no JSON in between: its tabs and line ends are white space (`tex_white_space`).
_CONTROL_CHARACTER = re.compile(r"[\x00-\x09\x0b-\x1f]")
_TEX_SPACE = str.maketrans({"\t": " ", "\f": " ", "\v": " "})


def has_control_character(latex: str) -> bool:
    """True when the LaTeX holds a control character other than a newline."""
    return _CONTROL_CHARACTER.search(latex) is not None


def tex_white_space(latex: str) -> str:
    """LaTeX from a file or typed by a person with TeX's white space as plain spaces: a CR or
    CRLF line end (a browser sends a text box's lines with CRLF) a newline, a tab, form feed or
    vertical tab a space. Only for LaTeX no JSON string carried: in a model's answer these are
    lost backslashes (`has_control_character`)."""
    return latex.replace("\r\n", "\n").replace("\r", "\n").translate(_TEX_SPACE)


def check_latex(latex: str) -> list[Check]:
    """Allowed commands only, balanced braces/environments, no file or shell commands,
    no comments, and nothing in a text argument that would become markup. LaTeX that prints
    nothing (`prints_nothing`) is empty. A control character (`has_control_character`) fails
    beside the other checks, never in place of them: a markup breakout written with tabs is still
    named as one."""
    control = _check(
        "latex.no_control_characters", "control_character" if has_control_character(latex) else None
    )
    if prints_nothing(latex):
        return [_check("latex.not_empty", "empty"), *([] if control.passed else [control])]
    checks = [
        _check("latex.not_empty", None),
        _check("latex.length", "too_long" if len(latex) > MAX_LATEX_CHARS else None),
        control,
    ]
    depth = 0
    braces_ok = True
    env_stack: list[str] = []
    env_code: str | None = None
    unknown_ce = forbidden = unknown = unknown_env = dollar = comment = bad_argument = markup = (
        False
    )
    latex = _rewrite_strikes(latex)
    for kind, value, end in _tokens(latex):
        if kind == "open":
            depth += 1
        elif kind == "close":
            depth -= 1
            braces_ok = braces_ok and depth >= 0
        elif kind == "dollar":
            dollar = True
        elif kind == "percent":
            comment = True
        elif kind == "symbol":
            unknown = unknown or value not in ALLOWED_CONTROL_SYMBOLS
        elif kind == "word":
            if value in FORBIDDEN_COMMANDS:
                forbidden = True
            elif value == "ce":
                unknown_ce = True  # a \ce that `chem.expand_ce` could not write out
            elif not is_allowed_command(value):
                unknown = True
            elif value in TEXT_MODE_COMMANDS:
                # (`\\&` is the printed sign, which the conversion keeps)
                words = _text_argument(latex, end).replace(r"\&", "")
                markup = markup or bool(_TEXT_MARKUP.intersection(words))
            elif value == "hspace":
                bad_argument = bad_argument or not _HSPACE_ARGUMENT.match(latex, end)
            elif value == "not":
                after = _NOT_ARGUMENT.match(latex, end)
                bad_argument = (
                    bad_argument
                    or not after
                    or bool(after.group(1) and after.group(1) not in _NEGATABLE)
                )
            elif value in ENVIRONMENT_COMMANDS:
                name = _environment_name(latex, end)
                if name is None:
                    env_code = "unbalanced_env"
                    continue
                if name not in ALLOWED_ENVIRONMENTS:
                    unknown_env = True
                if value == "begin":
                    env_stack.append(name)
                elif not env_stack or env_stack.pop() != name:
                    env_code = "unbalanced_env"
    if env_stack:
        env_code = "unbalanced_env"
    # A font switch the rewrite cannot write as a command (`\bf \frac{a}{b}`) is one the
    # converter drops without a word: a vector would come out a scalar.
    unknown = unknown or bool(re.search(_FONT_SWITCH, rewrite_author_fonts(latex)))
    unknown_code = "unknown_command" if unknown else "unsupported_ce" if unknown_ce else None
    checks += [
        _check("latex.balanced_braces", None if braces_ok and depth == 0 else "unbalanced_braces"),
        _check("latex.balanced_environments", env_code),
        _check("latex.no_math_delimiters", "math_delimiter" if dollar else None),
        _check("latex.no_comments", "comment" if comment else None),
        _check("latex.no_forbidden_commands", "forbidden_command" if forbidden else None),
        _check("latex.allowed_commands", unknown_code),
        _check("latex.allowed_environments", "unknown_environment" if unknown_env else None),
        _check("latex.command_arguments", "bad_argument" if bad_argument else None),
        _check("latex.plain_text_arguments", "markup_in_text" if markup else None),
    ]
    return checks


# ====================================================================== conversion


def _find_environment_end(latex: str, start: int) -> tuple[int, int] | None:
    """Span (start, end) of the \\end{...} closing the environment whose body starts at
    `start`, honouring nesting. None when it is never closed."""
    depth = 1
    for kind, value, end in _tokens(latex[start:]):
        if kind != "word" or value not in ENVIRONMENT_COMMANDS:
            continue
        depth += 1 if value == "begin" else -1
        if depth == 0:
            match = _ENV_NAME.match(latex, start + end)
            stop = match.end() if match else start + end
            return start + end - len("\\end"), stop
    return None


def _max_columns(body: str) -> int:
    """Widest row of an alignment body: top-level `&` count + 1.

    Ampersands and row breaks inside braces or nested environments (an inner `array`)
    belong to those groups, so they are not counted.
    """
    widest = cells = 1
    depth = 0
    for kind, value, _ in _tokens(body):
        if kind == "open":
            depth += 1
        elif kind == "close":
            depth -= 1
        elif kind == "word" and value in ENVIRONMENT_COMMANDS:
            depth += 1 if value == "begin" else -1
        elif depth == 0 and kind == "amp":
            cells += 1
            widest = max(widest, cells)
        elif depth == 0 and kind == "symbol" and value == "\\":
            cells = 1
    return widest


_HLINE = re.compile(r"\\hline(?![A-Za-z])")


@dataclass
class _Frame:
    """An open group in `_row_groups`: `kind` is `rows` (an environment or `\\substack` with
    rows and cells), `other` (any other environment), `brace` or `spec` (an `array`'s columns)."""

    kind: str
    body: int = 0  # where the body starts
    breaks: list[tuple[int, int]] = field(default_factory=list)  # the `\\` of the body
    amps: list[int] = field(default_factory=list)
    index: int = -1  # the place of a `rows` group among the groups, by where it opens
    environment: bool = False  # closed by `\end`, not by `}`


def _row_groups(latex: str) -> tuple[list[int], list[int]]:
    r"""The constructs of `latex` with rows and cells (an environment of `ALLOWED_ENVIRONMENTS`,
    `\substack`): the number of rows of each, in the order they open, and where a `{}` goes to
    give an empty last cell something to hold.

    latex2mathml drops a row whose last cell is empty (`3&` before `\end{pmatrix}`, a `\\`, or
    `\end{cases}`) and says nothing; a `{}` after the `&` that ends a row keeps it. A row is what
    stands between two `\\`, as TeX reads it; what follows the last `\\` counts only when it is
    not empty (or `\hline`). Braces and nested constructs keep their own rows and cells."""
    rows: list[int] = []
    frames: list[_Frame] = []
    inserts: list[int] = []
    skip = comment = -1
    columns = substack = False

    def finish(frame: _Frame, body_end: int) -> None:
        starts = [frame.body, *(end for _, end in frame.breaks)]
        stops = [*(begin for begin, _ in frame.breaks), body_end]
        count = 0
        for start, stop in zip(starts, stops, strict=True):
            amps = [p for p in frame.amps if start <= p < stop]
            blank = not amps and not _HLINE.sub("", latex[start:stop]).strip()
            count += 0 if blank and stop == body_end else 1
            if amps and not latex[amps[-1] + 1 : stop].strip():
                inserts.append(amps[-1] + 1)
        rows[frame.index] = count

    for kind, value, end in _tokens(latex):
        if end <= max(skip, comment):
            continue
        top = frames[-1] if frames else None
        if kind == "percent":
            comment = latex.find("\n", end)
            if comment < 0:
                break
        elif kind == "word" and value in ENVIRONMENT_COMMANDS:
            match = _ENV_NAME.match(latex, end)
            skip = match.end() if match else end
            if value == "begin":
                name = match.group(1) if match else ""
                frame = _Frame("other", body=skip, environment=True)
                if name in ALLOWED_ENVIRONMENTS:
                    frame.kind, frame.index = "rows", len(rows)
                    rows.append(0)
                    columns = name == "array"
                frames.append(frame)
            else:
                while frames and not frames[-1].environment:
                    frames.pop()
                if frames:
                    done = frames.pop()
                    if done.kind == "rows":
                        finish(done, end - len("\\end"))
        elif kind == "word" and value == "substack":
            substack = True
        elif kind == "open":
            if columns:  # the column spec of an `array` is not a cell
                frames.append(_Frame("spec"))
                columns = False
            elif substack:
                frames.append(_Frame("rows", body=end, index=len(rows)))
                rows.append(0)
                substack = False
            else:
                frames.append(_Frame("brace"))
        elif kind == "close" and top is not None and not top.environment:
            frames.pop()
            if top.kind == "spec" and frames:
                frames[-1].body = end
            elif top.kind == "rows":
                finish(top, end - 1)
        elif kind == "amp" and top is not None and top.kind == "rows":
            top.amps.append(end - 1)
        elif kind == "symbol" and value == "\\" and top is not None and top.kind == "rows":
            top.breaks.append((end - 2, end))
    return rows, sorted(inserts)


def fill_empty_last_cells(latex: str) -> str:
    r"""`latex` with `{}` after an `&` that ends a row (`\begin{pmatrix}1&2\\3&\end{pmatrix}`), in
    every environment and `\substack`, so the converter keeps the row."""
    for index in reversed(_row_groups(latex)[1]):
        latex = latex[:index] + "{}" + latex[index:]
    return latex


def mathml_row_counts(root: ET.Element) -> list[int]:
    """The number of rows of each `mtable`, in document order."""
    return [
        sum(_local_name(row.tag) in {"mtr", "mlabeledtr"} for row in table)
        for table in root.iter()
        if _local_name(table.tag) == "mtable"
    ]


_ALIGN_BEGIN = re.compile(r"\\begin\s*\{\s*(aligned|align\*?|split|gathered)\s*\}(\s*\[[tcb]\])?")


# Standard operator names that latex2mathml does not know and would copy through as `\\name`.
_OPERATOR_NAMES = re.compile(r"(?<!\\)((?:\\\\)*)\\(arg)(?![A-Za-z])")


def _rewrite_operator_names(latex: str) -> str:
    r"""`\arg` -> `\operatorname{arg}` (the converter has no `\arg`), outside text."""
    return sub_outside_text(_OPERATOR_NAMES, r"\1\\operatorname{\2}", latex)


# Spellings the converter does not know, written the way it does: `\dag` (copied through as
# text), `\mathds{1}` (the indicator, which lost its double-struck style) and `\&` (an `<mi>&</mi>`,
# which the checks cannot tell from a stray cell mark; as text it is the printed sign). A
# delimiter in the middle (`\bigm|`) is one of its size, and `_CLASSES` print nothing.
_SPELLINGS = {
    "dag": r"\dagger", "ddag": r"\ddagger", "&": r"\text{\&}",
    "mathds": r"\mathbb", "mathbbm": r"\mathbb", "Bbb": r"\mathbb", "frak": r"\mathfrak",
    "pmb": r"\boldsymbol", "wideparen": r"\overparen",
    "bigm": r"\big", "Bigm": r"\Big", "biggm": r"\bigg", "Biggm": r"\Bigg",
    **dict.fromkeys(_CLASSES.split(), ""),
}  # fmt: skip
_SPELLING = re.compile(
    rf"(?<!\\)((?:\\\\)*)\\(?:({'|'.join(k for k in _SPELLINGS if k != '&')})(?![A-Za-z])|(&))"
)
_ENVIRONMENT_SPELLING = re.compile(r"(\\(?:begin|end)\s*\{\s*)(?:small(matrix)|d(cases))(?=\s*\})")
# `\not` is TeX's stroke through whatever follows. Through a relation it negates it, through one
# letter it is notation (Feynman's slash), and a group it crosses out is `\cancel`'s.
_ONE_LETTER = (
    r"(?:\\(?:math[a-z]+|bm|boldsymbol)\s*\{\s*(?:\\[A-Za-z]+|[A-Za-z])\s*\}|\\[A-Za-z]+|[A-Za-z])"
)
_STRIKE = re.compile(
    rf"\\not(?![A-Za-z])\s*(?:\{{(?=\s*+{_ONE_LETTER}\s*+\}}|[^{{}}]++\}})"
    rf"\s*({_ONE_LETTER}(?=\s*+\}})|[^{{}}\s]++(?:\s++[^{{}}\s]++)*+|\s)\s*+\}}|({_ONE_LETTER}))"
)
_LETTER_COMMANDS = _words(_GREEK, "partial nabla hbar ell")


# A fraction set as a raised and a lowered number (`{}^1/_2`, `3^1/_2`): on a letter or a bracket
# the raised part is that one's own script (`\mathbb{Z}^n/_H`).
_RAISED_SLASH = re.compile(
    r"(?:\{\s*\}\s*|(?<![\w_^])(\d+)\s*|^\s*)\^\s*(?:\{([^{}]+)\}|(\w))\s*/\s*_\s*(?:\{([^{}]+)\}|(\w))"
)
# Bold digits with a prime or a transpose after them are symbols side by side, not a number: a
# number has neither (`\mathbf{11}'` is the vector of ones times its transpose).
_BOLD_DIGITS = re.compile(
    r"\\(mathbf|boldsymbol|bm)\s*\{\s*(\d{2,})\s*\}"
    r"(?=\s*(?:'|\^\s*\{?\s*(?:\\(?:prime|top|intercal)(?![A-Za-z])|(?:\\math\w+\s*\{\s*)?[tT]\b)))"
)


# `\mathop{\arg\min}`, `\mathop{\mathrm{arg\,max}}`, `\mathop{\rm rank}`: nothing but names
_SPACED = r"[A-Za-z]+(?:(?:\s|~|\\[,;: ])+[A-Za-z]+)*"
# A number typed with bare commas between its thousands (`30,000`). A space after the comma
# (`11, 000`) is a list's, and so are three-digit strings of 0 and 1 (`100,010,001`).
_THOUSANDS = re.compile(
    r"(?<![\d.,])(?![01]{3},(?=[01]*1)[01]{3}(?!\d))[1-9]\d{0,2},0\d\d(?:,\d{3})*(?!\d|,\d)"
)
_MATHOP_NAME = re.compile(
    r"\\mathop\s*\{((?:\s|~|\\[,;:! ]|\\(?:min|max|lim|sup|inf)(?![A-Za-z])"
    rf"|\\(?:mathrm|text|operatorname)\s*\{{\s*{_SPACED}\s*\}})+"
    rf"|\s*(?:\\rm(?![A-Za-z]))?\s*[A-Za-z]{_SPACED}\s*)\}}(\s*\\(?:no)?limits(?![A-Za-z]))?"
)


_END_SPACE = re.compile(r"(?<!\\)((?:\\\\)*)\\\s*$")


def without_end_space(latex: str) -> str:
    r"""`5\ ` -> `5`: the space before the end, whose backslash is left alone when the formula is
    trimmed, sets nothing. A backslash that is the whole formula is the printed sign."""
    return r"\backslash" if latex.strip() == "\\" else _END_SPACE.sub(r"\1", latex).rstrip()


def _rewrite_strikes(latex: str) -> str:
    r"""`\not{=}` -> `\not =`, `\not{a+b}` -> `\cancel{a+b}`, `\not p` and `\not{\partial}` ->
    `\cancel{\cancel{p}}`, as `\slashed{p}` is (`mathml_shape` records the slash), `\not\exists` ->
    `\nexists`, outside text. A command that is no letter is left for the checks to refuse."""

    def one(match: re.Match[str]) -> str:
        struck = match[1] or match[2]
        if struck in {"=", "<", ">"} or struck[1:] in _NEGATABLE:
            return f"\\not {struck} "
        if not re.fullmatch(_ONE_LETTER, struck):
            return f"\\cancel{{{struck}}}"
        letter = struck[0] != "\\" or struck[-1] == "}" or struck[1:] in _LETTER_COMMANDS
        return f"\\cancel{{\\cancel{{{struck}}}}}" if letter else match[0]

    latex = re.sub(r"\\not\s*\\exists(?![A-Za-z])", r"\\nexists", latex)
    slashed = sub_outside_text(_SLASHED, r"\\cancel{\\cancel{\1\2}}", latex)
    return sub_outside_text(_STRIKE, one, slashed)


_GROUP = r"\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}"
_SLASHED = re.compile(rf"\\slashed\s*(?:{_GROUP}|(\\[A-Za-z]+|(?<=\s)[A-Za-z]))")
_LIMIT = rf"\s*([_^])\s*(?:{_GROUP}|(\\[A-Za-z]+|\w))"
# (a group that is a script or the argument of a command is no sign of its own)
_LIMITS = re.compile(
    rf"(?:\\mathop\s*|(?<![\w*^\}}\]])(?<![_^\}}\]]\s)){_GROUP}\s*\\limits(?![A-Za-z]){_LIMIT}(?:{_LIMIT})?"
)


def _mathop_name(match: re.Match[str]) -> str:
    r"""One operator with the group's name; a group of spaces is a space, and two operators
    (`\min\max`) stay two."""
    if len(re.findall(r"\\(?:min|max|sup|inf)(?![A-Za-z])", match[1])) > 1:
        return match[0]
    inside = re.sub(r"\\(?:mathrm|text|operatorname|rm)(?![A-Za-z])|\\[,;:! ]|~", " ", match[1])
    names = " ".join(re.findall("[A-Za-z]+", inside))
    return rf"\operatorname*{{{names}}}{match[2] or ''}" if names else " "


def _over_and_under(match: re.Match[str]) -> str:
    written = match[1]
    if re.fullmatch(r"\\[A-Za-z]+", written.strip()):  # (`\mathop{\sum}\limits_{i}`)
        return written.strip() + match[0][match.end(1) - match.start() + 1 :]
    for sign, group, one in (match.groups()[1:4], match.groups()[4:7]):
        if sign:
            command = "overset" if sign == "^" else "underset"
            written = rf"\{command}{{{group or one}}}{{{written}}}"
    return written


def _rewrite_spellings(latex: str) -> str:
    r"""`\dag` -> `\dagger`, `\mathds` -> `\mathbb`, `\&` -> `\text{\&}`, outside text, and
    `\mathbf{11}'` -> `\mathbf{1}\mathbf{1}'`."""
    latex = _ENVIRONMENT_SPELLING.sub(r"\1\2\3", _rewrite_strikes(latex))
    # (`\mathop{\mathrm{argmax}}\limits_x` is `\operatorname*{argmax}_x`; the converter takes
    # `\limits` after a command only)
    latex = _MATHOP_NAME.sub(_mathop_name, latex)
    latex = _LIMITS.sub(_over_and_under, latex)
    latex = re.sub(r"\}\s*\\(?:no)?limits(?![A-Za-z])", "}", latex)
    latex = re.sub(r"\\smash\s*\[[tb]\]", r"\\smash", latex)
    latex = sub_outside_text(_RAISED_SLASH, r"\1\\tfrac{\2\3}{\4\5}", latex)
    latex = sub_outside_text(_THOUSANDS, lambda m: m[0].replace(",", "{,}"), latex)
    latex = _BOLD_DIGITS.sub(lambda m: "".join(f"\\{m[1]}{{{d}}}" for d in m[2]), latex)
    return sub_outside_text(
        _SPELLING, lambda m: m.group(1) + _SPELLINGS[m.group(2) or m.group(3)], latex
    )


# `x != y` (code's "not equal") and `n! = 6` (a factorial) give the same MathML, two `<mo>`s, and
# in TeX the space between them means nothing. Who wrote the LaTeX decides:
# - an author's (a `.tex` or Word file) is TeX: always a factorial and an equals sign. The source
#   readers say so once, in the spelling they keep (`author_factorials`), so every later
#   conversion of that LaTeX, a reviewer's edit of it included, reads it the same way;
# - a model's answer and what a reviewer types may copy the `!=` of printed code: with a space or
#   nothing before it, it is one sign (`_group_not_equal`), joined into one `<mo>!=</mo>` after
#   conversion (`_join_not_equal`).
_NOT_EQUAL = re.compile(r"(?:^|(?<=\s))!=")
# A `!` that is not part of a `!=`. Not factorials: the space `\!`, `\exists!`, and a `!` set
# against what follows it and not what is before it (code's `!p`).
_BANG = re.compile(r"\\n?exists\s*!|\\!|(?:^|(?<=[\s({\[&|=,]))!(?=[\w(])|(?P<factorial>!)(?!=)")


def author_factorials(latex: str) -> str:
    r"""LaTeX an author wrote, with the `!=` that could be taken for "not equal" (`n != 6`)
    spelled as what TeX sets, a factorial and an equals sign (`n ! = 6`)."""
    return sub_outside_text(_NOT_EQUAL, "! =", latex)


def _group_not_equal(latex: str) -> str:
    r"""`x != y` -> `x {!=} y`, outside text, in a model's or a reviewer's LaTeX; `n! = 6` and
    `n!=6` stay a factorial, and so does every `!=` of an expression that has another factorial
    (`n != n(n-1)!`).

    What is left is a guess: `n != 6` alone may be a factorial with a space TeX ignores. Nothing in
    the expression says which, and "not equal" is taken because a reading keeps the spaces of
    printed code (`while x != 0`), while a factorial is written against its operand."""
    spans = text_spans(latex)
    if any(
        m["factorial"] and not any(start <= m.start() < end for start, end in spans)
        for m in _BANG.finditer(latex)
    ):
        return latex
    return sub_outside_text(_NOT_EQUAL, "{!=}", latex)


def _join_not_equal(root: ET.Element) -> None:
    """Join a grouped `!` `=` pair (`_group_not_equal`) into one `<mo>!=</mo>`."""
    for row in root.iter():
        kids = list(row)
        if (
            _local_name(row.tag) == "mrow"
            and len(kids) == 2
            and all(_local_name(k.tag) == "mo" for k in kids)
            and [(k.text or "").strip() for k in kids] == ["!", "="]
        ):
            row.remove(kids[1])
            row.tag = kids[0].tag
            row.attrib = dict(kids[0].attrib)
            row.text = "!="
            row.remove(kids[0])


# `\textbf{F}` in maths is set as text, which drops the bold that marks a vector. One letter is
# the vector (`m\textbf{a}`), so it is `\mathbf`; a word stays text.
_BOLD_LETTER = re.compile(r"(?<!\\)((?:\\\\)*)\\textbf\s*\{\s*([A-Za-z])\s*\}")


def _rewrite_bold_letters(latex: str) -> str:
    r"""`\textbf{F}` -> `\mathbf{F}` for one letter, outside text (`\text{\textbf{F}}` stays)."""
    return sub_outside_text(_BOLD_LETTER, r"\1\\mathbf{\2}", latex)


# latex2mathml writes `\mathrm{h}` (one letter in braces) as a plain `<mi>h</mi>`: the upright
# style is lost, and an upright `h` (hours), `s`, `m` or `d` is then an italic variable. Without
# the braces it keeps `mathvariant="normal"`, so the letter gets a group of its own
# (`\mathrm{h}e` is not `\mathrm he`).
_UPRIGHT_LETTER = re.compile(r"(?<!\\)((?:\\\\)*)\\mathrm\s*\{\s*([A-Za-z])\s*\}")


def _rewrite_upright_letters(latex: str) -> str:
    r"""`\mathrm{h}` -> `{\mathrm h}` for one letter, outside text, so it stays upright."""
    return sub_outside_text(_UPRIGHT_LETTER, r"\1{\\mathrm \2}", latex)


# `\\[2pt]`, `\\[0.5ex]`, `\\[\baselineskip]`: the optional space after a row break. TeX draws
# it as space between the rows and says nothing; latex2mathml would write it as the text
# "[2pt]" after the break.
_ROW_SPACE = re.compile(
    r"(?<!\\)((?:\\\\)*)\\\\\s*\[\s*+-?+[\d.]*+\s*+(?:pt|bp|mm|cm|in|em|ex|mu|pc|dd|cc|sp|\\[A-Za-z]+)\s*\]"
)


# latex2mathml copies a delimiter command that follows a `\big`-family size through as text
# (`\bigl\langle` gives `<mo>\langle</mo>`); after `\left` it converts. The delimiter is written
# as its character, which the size takes as it takes `(`. A brace cannot be (a bare `{` opens a
# group), so `\bigl\{` loses its size and keeps the brace.
_SIZED_DELIMITER = re.compile(
    r"(?<!\\)((?:\\\\)*)(\\(?:big|Big|bigg|Bigg)[lr]?)\s*\\"
    r"(\{|\}|\||(?:lbrace|rbrace|langle|rangle|lvert|rvert|lVert|rVert|vert|Vert"
    r"|lfloor|rfloor|lceil|rceil|lbrack|rbrack|backslash"
    r"|uparrow|downarrow|updownarrow|Uparrow|Downarrow|Updownarrow)(?![A-Za-z]))"
)
_DELIMITER_CHARACTER: Final = {
    "|": "‖", "langle": "⟨", "rangle": "⟩", "lvert": "|", "rvert": "|",
    "vert": "|", "lVert": "‖", "rVert": "‖", "Vert": "‖", "lfloor": "⌊",
    "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉", "lbrack": "[", "rbrack": "]",
    "uparrow": "↑", "downarrow": "↓", "updownarrow": "↕",
    "Uparrow": "⇑", "Downarrow": "⇓", "Updownarrow": "⇕",
}  # fmt: skip
# (a backslash as a character would start a command)
_BRACE: Final = {
    "{": r"\{", "}": r"\}", "lbrace": r"\{", "rbrace": r"\}", "backslash": r"\backslash ",
}  # fmt: skip


def _rewrite_sized_delimiters(latex: str) -> str:
    r"""`\bigl\langle` -> `\bigl⟨`, `\Bigr\}` -> `\}`, outside text (see `_SIZED_DELIMITER`)."""

    def one(match: re.Match[str]) -> str:
        lead, size, name = match.groups()
        if name in _BRACE:
            return f"{lead}{_BRACE[name]}"
        return f"{lead}{size}{_DELIMITER_CHARACTER[name]}"

    return sub_outside_text(_SIZED_DELIMITER, one, latex)


def strip_row_spacing(latex: str) -> str:
    r"""`a\\[2pt] b` -> `a\\ b`: the space after a row break is layout, not content."""
    return sub_outside_text(_ROW_SPACE, r"\1\\\\", latex)


def _brace_group(latex: str, start: int) -> tuple[str, int] | None:
    """The `{...}` group that starts at `start` (spaces skipped): its body and where it ends."""
    i = start
    while i < len(latex) and latex[i].isspace():
        i += 1
    if i >= len(latex) or latex[i] != "{":
        return None
    depth, begin = 0, i + 1
    while i < len(latex):
        ch = latex[i]
        if ch == "\\":
            i += 2
            continue
        depth += (ch == "{") - (ch == "}")
        i += 1
        if depth == 0:
            return latex[begin : i - 1], i
    return None


_MULTICOLUMN = re.compile(r"(?<!\\)((?:\\\\)*)\\multicolumn(?![A-Za-z])")


def rewrite_multicolumn(latex: str) -> str:
    r"""`\multicolumn{2}{c}{x}` -> `\text{<mark 2c>}{x}`: one cell that spans two columns, centered.
    The mark is taken out of the MathML and becomes `columnspan` and `columnalign`
    (`mathml_shape.record_tables`). A `\multicolumn` that is not three groups is left alone."""
    out: list[str] = []
    pos = 0
    while (match := _MULTICOLUMN.search(latex, pos)) is not None:
        groups: list[str] = []
        end = match.end()
        for _ in range(3):
            found = _brace_group(latex, end)
            if found is None:
                break
            groups.append(found[0])
            end = found[1]
        if len(groups) != 3 or not groups[0].strip().isdecimal():
            out.append(latex[pos : match.end()])
            pos = match.end()
            continue
        letter = next((c for c in groups[1] if c in "clr"), "c")
        out += [latex[pos : match.end() - len("\\multicolumn")]]
        out.append(f"\\text{{{SPAN_MARK}{int(groups[0])}{letter}}}{{{groups[2]}}}")
        pos = end
    out.append(latex[pos:])
    return "".join(out)


_TEXT_FONT_SWITCH = re.compile(
    r"(?<!\\)((?:\\\\)*)\\(?:textrm|textnormal|textup|text|mbox)\s*\{\s*\\(bf|it|rm|sf|tt)"
    r"(?![A-Za-z])\s*+([^{}]*)\}"
)
_TEXT_FONT = {"bf": "textbf", "it": "textit", "rm": "text", "sf": "textsf", "tt": "texttt"}
_UNDERLINED_SPACE = re.compile(r"(?<!\\)((?:\\\\)*)\\underline\s*\{\s*(?:~|\\ )\s*\}")
# A plain TeX switch in maths runs to the end of its group or cell, or to the next switch:
# `{\bf x}`, `{\rm d}x`, `\rm dx`, `\bf u & \bf v \\`.
_FONT_SWITCH = r"\\(?:bf|it|rm|sf|tt|cal)(?![A-Za-z])"
_SWITCH_END = rf"(?:\}}|(?<!\\)&|\\\\|\\end(?![A-Za-z])|{_FONT_SWITCH}|$)"
# What it holds is read word by word up to there.
_MATH_FONT_SWITCH = re.compile(
    r"(?<!\\)((?:\\\\)*)\\(bf|it|rm|sf|tt|cal)(?![A-Za-z])\s*+"
    rf"((?:(?!{_SWITCH_END})[^{{}}\s]|\s++(?!{_SWITCH_END}))*+)\s*+(?={_SWITCH_END})"
)
_MATH_FONT = {
    "bf": "mathbf", "it": "mathit", "rm": "mathrm", "sf": "mathsf", "tt": "mathtt",
    "cal": "mathcal",
}  # fmt: skip


def _font_group(match: re.Match[str]) -> str:
    r"""`\textrm{\bf div}` as `\textbf{div}`; a switch with nothing after it is dropped."""
    body = match.group(3)
    if not body.strip():
        return match.group(1)
    return f"{match.group(1)}\\{_TEXT_FONT[match.group(2)]}{{{body}}}"


def _math_font(match: re.Match[str]) -> str:
    r"""`{\bf x}` as `{\mathbf{x}}`; a switch with nothing after it is dropped."""
    body = match.group(3)
    return f"{match.group(1)}\\{_MATH_FONT[match.group(2)]}{{{body}}}" if body else match.group(1)


def rewrite_author_fonts(latex: str) -> str:
    r"""Author spellings latex2mathml sets wrongly, written the way it sets right:
    `\textrm{\bf div}` -> `\textbf{div}` and `\mbox{\it ab}` -> `\textit{ab}` (a font switch
    opening a text command came out as the literal text `\bf div`); and `\underline{~}`, the
    printed underscore of `fdm\underline{~}2d`, -> `\_` where it is text or in a font group
    (`\texttt{fdm\underline{~}2d}` broke the text around it; `\mathrm{max\underline{~}iter}` is
    the name as printed). In maths it is left to the converter, which draws an underlined space:
    the speech says "blank" for it (`speech._blank_at`) unless it is glued to a letter or digit on
    both sides. Like the other rewrites, a command inside another's text stays as written
    (`sub_outside_text`) and an escaped backslash (`a \\underline{~}`) is not a command. A
    one-letter `\mathrm` is `_rewrite_upright_letters`'. A plain TeX switch in maths (`{\bf x}`,
    `\rm dx`) is written as the command for the rest of its group (`{\mathbf{x}}`,
    `\mathrm{dx}`), the spelling the other rewrites read."""
    latex = sub_outside_text(_MATH_FONT_SWITCH, _math_font, latex)
    printed = text_spans(latex) + font_group_spans(latex)

    def underscore(match: re.Match[str]) -> str:
        if any(start <= match.start() < end for start, end in printed):
            return f"{match.group(1)}\\_"
        return match.group(0)

    s = _UNDERLINED_SPACE.sub(underscore, latex)
    return sub_outside_text(_TEXT_FONT_SWITCH, _font_group, s)


_SCRIPT_ARITY = {"msub": 2, "msup": 2, "msubsup": 3, "munder": 2, "mover": 2, "munderover": 3}


def _group_script_bases(root: ET.Element) -> None:
    r"""A script element holding more children than base and scripts gets its base back as one
    `mrow`: latex2mathml writes `\begin{pmatrix}…\end{pmatrix}^{-1}` as an `msup` of `(`, the
    table, `)` and the script, which browsers draw as a broken fragment."""
    for node in list(root.iter()):
        arity = _SCRIPT_ARITY.get(_local_name(node.tag))
        if arity is None or len(node) <= arity:
            continue
        kids = list(node)
        cut = len(kids) - arity + 1
        base = ET.Element(f"{{{MATHML_NS}}}mrow")
        base.extend(kids[:cut])
        for kid in kids[:cut]:
            node.remove(kid)
        node.insert(0, base)


def rewrite_alignment_environments(latex: str) -> str:
    r"""`aligned`/`align`/`align*`/`split`/`gathered` -> `\begin{array}{rl...}`.

    Columns alternate right/left (the amsmath alignment convention), as many as the
    widest row has cells; `gathered` rows are centred. Unclosed environments are left
    alone for `check_latex` and the converter to reject. The first cell carries
    `ALIGNMENT_MARK`, the record that these are the rows of one equation and not an entry table
    (`mathml_shape.record_tables`): the decision is made here, where the environment is known.
    """
    parts: list[str] = []
    pos = 0
    while (match := _ALIGN_BEGIN.search(latex, pos)) is not None:
        closing = _find_environment_end(latex, match.end())
        if closing is None:
            break
        body = rewrite_alignment_environments(latex[match.end() : closing[0]])  # nested
        columns = _max_columns(body)
        if match.group(1) == "gathered":
            spec = "c" * columns
        else:
            spec = "".join("r" if i % 2 == 0 else "l" for i in range(columns))
        mark = f"\\text{{{ALIGNMENT_MARK}}}"
        parts += [
            latex[pos : match.start()],
            f"\\begin{{array}}{{{spec}}}{mark}{body}\\end{{array}}",
        ]
        pos = closing[1]
    parts.append(latex[pos:])
    return "".join(parts)


_CASES_BEGIN = re.compile(r"\\begin\{cases\}")


def mark_cases_environments(latex: str) -> str:
    r"""`\begin{cases}` with `CASES_MARK` in its first cell: the record that the writer made a
    definition by cases (`mathml_shape.record_tables`), made here, where the environment is
    known, so the speech never decides it from the cells."""
    return _CASES_BEGIN.sub(lambda m: f"{m.group(0)}\\text{{{CASES_MARK}}}", latex)


_SERIALIZE_MAX_DEPTH = 200


def _escape_xml(text: str, *, attribute: bool = False) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace('"', "&quot;") if attribute else text


def _local_name(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def serialize_mathml(root: ET.Element) -> str:
    """Serialise a parsed MathML tree: local tag names, one xmlns on the root, escaped
    text and attributes. Used so downstream code only ever sees re-serialised output.

    Refuses (UnsafeMathMLError, message = category code) any tree that is not safe to
    insert into HTML: an element or attribute outside the allowlist, markup inside a
    token element (an <mtext> child is parsed as HTML by browsers), a nested <math>, or
    nesting too deep for this recursive walk.
    """
    if tree_depth(root) > _SERIALIZE_MAX_DEPTH:
        raise UnsafeMathMLError("too_deep")
    code = _allowlist_code(root)
    if code is not None:
        raise UnsafeMathMLError(code)

    def walk(elem: ET.Element, is_root: bool) -> str:
        tag = _local_name(elem.tag)
        attrs = "".join(
            f' {_local_name(k)}="{_escape_xml(v, attribute=True)}"' for k, v in elem.attrib.items()
        )
        if is_root:
            attrs = f' xmlns="{MATHML_NS}"' + attrs
        inner = _escape_xml(elem.text or "") + "".join(
            walk(child, False) + _escape_xml(child.tail or "") for child in elem
        )
        return f"<{tag}{attrs}>{inner}</{tag}>"

    return walk(root, True)


def _parse_xml(text: str) -> ET.Element:
    """defusedxml parse: DTDs, entity declarations and external references refused."""
    return DET.fromstring(text, forbid_dtd=True, forbid_entities=True, forbid_external=True)


# Spans latex2mathml copies into its output verbatim (named groups of its own tokenizer,
# so they match what this converter version does): text-command arguments and \verb.
_RAW_TEXT_GROUPS = ("text_content", "verb_content")


def _escape_raw_text(latex: str) -> str:
    """XML-escape `&`, `<` and `>` in the spans latex2mathml copies verbatim.

    Its serialiser unescapes `&lt;`, `&gt;` and `&amp;` across the whole output, so
    `\\text{</mtext><mphantom>...}` would otherwise become real elements. Escaped once
    here, they survive that step as entities and parse back to literal text.
    """
    parts: list[str] = []
    pos = 0
    for match in _LATEX2MATHML_TOKEN.finditer(latex):
        for group in _RAW_TEXT_GROUPS:
            start, end = match.span(group)
            if start < 0 or start == end:
                continue
            raw = latex[start:end]
            parts += [latex[pos:start], _escape_xml(raw)]
            pos = end
    parts.append(latex[pos:])
    return "".join(parts)


# latex2mathml copies text-mode arguments verbatim, so `\text{25\% yield}` would keep
# its backslash. These escapes mean the bare character in text mode, as in TeX.
_TEXT_ESCAPE = re.compile(r"\\([%#_$&])")


def _unescape_text_specials(root: ET.Element) -> None:
    for elem in root.iter():
        if _local_name(elem.tag) == "mtext" and elem.text:
            elem.text = _TEXT_ESCAPE.sub(r"\1", elem.text)


def safe_latex_to_mathml(latex: str, display: str = "block") -> str:
    """LaTeX -> MathML via latex2mathml, with the array/aligned workaround.

    Returns MathML with a `<math>` root in the MathML namespace and `display` set,
    re-serialised from an allowlisted tree (see `serialize_mathml`), so the output is
    safe to insert into HTML even when the input skipped `check_latex`: markup inside
    `\\text{...}` stays literal text. Raises `LatexConversionError` (content-free
    message) when conversion fails or the converter's output falls outside the
    allowlist (for example an `href` from `\\href`).
    """
    if display not in ("block", "inline"):
        raise ValueError("display must be 'block' or 'inline'")
    if len(latex) > MAX_LATEX_CHARS:  # same limit as check_latex; bounds the work below
        raise LatexConversionError("input too long")
    try:
        marked, names = mark_names(
            _group_not_equal(_rewrite_spellings(_rewrite_operator_names(latex)))
        )
        source = _escape_raw_text(
            group_delimited_scripts(
                rewrite_alignment_environments(
                    mark_cases_environments(
                        fill_empty_last_cells(
                            rewrite_multicolumn(
                                strip_row_spacing(
                                    _rewrite_upright_letters(
                                        _rewrite_bold_letters(
                                            rewrite_author_fonts(
                                                flatten_nested_text(
                                                    _rewrite_sized_delimiters(marked)
                                                )
                                            )
                                        )
                                    )
                                )
                            )
                        )
                    )
                )
            )
        )
        raw = _latex2mathml_convert(source, display=display)
    except Exception as exc:  # latex2mathml raises many exception types
        raise LatexConversionError(f"latex2mathml failed ({type(exc).__name__})") from None
    try:
        root = _parse_xml(raw)
    except (ET.ParseError, defusedxml.DefusedXmlException) as exc:
        raise LatexConversionError(f"converter output unparsable ({type(exc).__name__})") from None
    if _local_name(root.tag) != "math":
        wrapper = ET.Element(f"{{{MATHML_NS}}}math")
        wrapper.append(root)
        root = wrapper
    root.set("display", display)
    _unescape_text_specials(root)
    _join_not_equal(root)
    try:
        restore_names(root, names)
    except NamesLostError:  # a name did not come back once, or a placeholder is left
        raise LatexConversionError("a marked name was not written back") from None
    record_tables(root)
    _group_script_bases(root)
    group_element_symbols(root)
    arrows_as_operators(root)
    shape_general(root)
    shape_chemistry(root)
    normal_form(root)
    mark_typed_empty_cells(root)
    try:
        return serialize_mathml(root)
    except UnsafeMathMLError as exc:
        raise LatexConversionError(f"converter output refused ({exc})") from None


# ========================================================================== MathML

MAX_MATHML_CHARS = 100_000
MAX_MATHML_ELEMENTS = 5_000
MAX_MATHML_DEPTH = 64  # a 10-level continued fraction is ~40

# MathML Core plus the presentation elements common in textbook MathML (mfenced,
# menclose, mlabeledtr, alignment marks). No maction (scripted toggles) and no mglyph
# (loads an image from a URL).
ALLOWED_ELEMENTS = _words(
    """
    math semantics annotation annotation-xml mrow mi mn mo mtext ms mspace msub msup
    msubsup munder mover munderover mmultiscripts mprescripts none mfrac msqrt mroot
    mstyle mpadded mphantom menclose mfenced merror mtable mtr mtd mlabeledtr
    maligngroup malignmark
    """
)
# Layout attributes only. Deliberately absent: href, src, style, class, id, event
# handlers, mathcolor/mathbackground (could hide content), xlink:*, and arg (a MathML 4
# speech override: a screen reader would say something other than what sighted readers
# and the reviewer see). `intent` is accepted on the root only, for exactly two values, the
# chemistry ones `chem_mathml` writes (`core.mathml_intent`); see `_attribute_code`.
ALLOWED_ATTRIBUTES = _words(
    """
    display displaystyle scriptlevel mathvariant mathsize dir fence form stretchy
    symmetric largeop movablelimits accent accentunder separator separators lspace rspace
    minsize maxsize linethickness numalign denomalign bevelled width height depth voffset
    linebreak notation columnalign rowalign columnspacing rowspacing columnlines rowlines
    columnwidth frame framespacing equalrows equalcolumns rowspan columnspan open close
    encoding fontstyle fontweight data-aligned-rows data-cases data-slashed
    data-typed-empty
    """
)
# Allowed on the root <math> only (OpenStax sets alttext there; it is the fallback text
# when MathML is not rendered).
ROOT_ONLY_ATTRIBUTES = frozenset({"alttext"})
_UNSAFE_ATTRIBUTE_NAMES = re.compile(r"^(on.*|href|src|style|class|id|xlink:.*|xmlns:.*)$", re.I)
_UNSAFE_VALUE = re.compile(r"javascript:|vbscript:|data:|url\s*\(|expression\s*\(|[<>]", re.I)

# Elements with a fixed number of children; a mismatch is broken output (e.g. a
# `\frac{a}` with a missing argument converts to a one-child mfrac).
FIXED_ARITY = {
    "mfrac": 2,
    "mroot": 2,
    "msub": 2,
    "msup": 2,
    "msubsup": 3,
    "munder": 2,
    "mover": 2,
    "munderover": 3,
}
_TOKEN_ELEMENTS = frozenset({"mi", "mn", "mo", "mtext", "ms"})
# The only element MathML allows inside a token (mglyph is not on the allowlist).
_TOKEN_CHILDREN = frozenset({"malignmark"})
# A backslash followed by a command name or by any other non-alphanumeric character
# (`\%`, `\_`, `\{`, `\,`, `\\`): LaTeX the converter copied through as text. A token
# that is only a backslash (`\backslash`) is not a leftover.
_LATEX_LEFTOVER = re.compile(r"\\(?:[A-Za-z]+|[^A-Za-z0-9])")


def tree_depth(root: ET.Element) -> int:
    """Nesting depth, computed without recursion (input may be adversarially deep)."""
    deepest = 0
    stack = [(root, 1)]
    while stack:
        elem, depth = stack.pop()
        deepest = max(deepest, depth)
        stack.extend((child, depth + 1) for child in elem)
    return deepest


def _attribute_code(elem: ET.Element, *, is_root: bool) -> str | None:
    code = None
    for key, value in elem.attrib.items():
        name = _local_name(key)
        if name == "intent" and not key.startswith("{"):
            if not (is_root and intent_allowed(value)):  # the `math` element, two values
                return "unsafe_attribute"
            continue
        if (
            key.startswith("{")
            or _UNSAFE_ATTRIBUTE_NAMES.match(name)
            or _UNSAFE_VALUE.search(value)
        ):
            return "unsafe_attribute"
        if name not in ALLOWED_ATTRIBUTES and not (is_root and name in ROOT_ONLY_ATTRIBUTES):
            code = "unknown_attribute"
    return code


def _tree_codes(root: ET.Element) -> dict[str, str | None]:
    """Allowlist failures by check name (None = passed). Shared by `check_mathml` and
    `serialize_mathml`, so what is checked is exactly what is safe to serialise."""
    element_code = attribute_code = token_code = None
    if _local_name(root.tag) != "math":
        root_code = "wrong_root"
    elif root.tag != f"{{{MATHML_NS}}}math":
        root_code = "missing_namespace"
    else:
        root_code = None
    for elem in root.iter():
        name = _local_name(elem.tag)
        if not str(elem.tag).startswith(f"{{{MATHML_NS}}}") or name not in ALLOWED_ELEMENTS:
            element_code = "unknown_element"
        if name == "math" and elem is not root and root_code is None:
            root_code = "nested_math"
        if name in _TOKEN_ELEMENTS and any(
            _local_name(child.tag) not in _TOKEN_CHILDREN for child in elem
        ):
            token_code = "markup_in_token"
        code = _attribute_code(elem, is_root=elem is root)
        if code == "unsafe_attribute" or (code and attribute_code is None):
            attribute_code = code
    return {
        "mathml.root": root_code,
        "mathml.known_elements": element_code,
        "mathml.safe_attributes": attribute_code,
        "mathml.token_content": token_code,
    }


def _allowlist_code(root: ET.Element) -> str | None:
    """The first allowlist failure code for a tree, or None when it is safe to serialise."""
    return next((code for code in _tree_codes(root).values() if code), None)


def _blank(elem: ET.Element) -> bool:
    """No text anywhere under `elem`: `\\frac{}{x}` leaves an empty row where the top goes."""
    return not "".join(elem.itertext()).strip()


_SCRIPT_ELEMENTS = frozenset({"msub", "msup", "msubsup"})
_MATHML_SPACE = " \t\n\r"  # the whitespace MathML collapses; a no-break space is not among it
_OVER_UNDER_ELEMENTS = frozenset({"munder", "mover", "munderover"})


def _has_empty_argument(elem: ET.Element, name: str) -> bool:
    """A fraction with an empty part, a root with an empty radicand or index, a script that
    holds nothing, a base with nothing under it, or a limit left empty (`\\sum_{i}^{}`). Not
    flagged: an empty base that carries scripts (`{}^{14}C`, the nuclide and index notation),
    and an arrow with a label on one side only (`\\xrightarrow[x]{}`)."""
    kids = list(elem)
    if name in {"mfrac", "mroot"}:
        return any(_blank(kid) for kid in kids)
    if name == "msqrt":
        return _blank(elem)
    if name in _SCRIPT_ELEMENTS:
        return any(_blank(kid) for kid in kids[1:])
    if name in _OVER_UNDER_ELEMENTS:
        empty = [_blank(kid) for kid in kids[1:]]
        if _is_line_to_fill(kids[0], kids[1:]):
            return False
        return _blank(kids[0]) or all(empty) or (any(empty) and not _is_arrow(kids[0]))
    return False


def _is_line_to_fill(base: ET.Element, marks: list[ET.Element]) -> bool:
    """An underlined space (`\\underline{\\hspace{2cm}}`): the line a student writes on, which
    the speech calls a blank."""
    space = any(_local_name(e.tag) == "mspace" or "\u00a0" in (e.text or "") for e in base.iter())
    under = [(mark.text, mark.get("accent")) for mark in marks]
    return space and _blank(base) and under == [("_", "true")]


def _is_arrow(elem: ET.Element) -> bool:
    """One character of the arrows blocks: the base `\\xrightarrow` stretches over its label."""
    text = "".join(elem.itertext()).strip()
    return len(text) == 1 and (0x2190 <= ord(text) <= 0x21FF or 0x27F0 <= ord(text) <= 0x27FF)


def _is_empty_token(elem: ET.Element, name: str, script_base: bool) -> bool:
    """An identifier, number or operator that holds nothing: what a command the converter did
    not take leaves behind (`\\operatorname` with an argument it could not read was an empty
    `mo` and the argument as letters). Empty on purpose, so not flagged: a fence or stretchy
    `mo` (the null delimiter of `\\left.` and `\\right.`, as in `\\left\\{ ... \\right.`, which
    draws nothing); the empty `mi` base of a script (`'`, `^2` and `_a` leave `<mi></mi>` where
    the base would be, as `_has_empty_argument` also allows; an empty `mo` or `mn` base is not
    that: `\\operatorname*{}_x f` leaves one); a token of no-break spaces (MathML collapses only
    the ASCII whitespace). `mtext` may hold a space, so it is not checked."""
    if name not in {"mi", "mn", "mo"} or len(elem) or (elem.text or "").strip(_MATHML_SPACE):
        return False
    if script_base and name == "mi":
        return False
    return not (name == "mo" and "true" in (elem.get("fence"), elem.get("stretchy")))


def _is_leftover(elem: ET.Element, name: str) -> bool:
    """Unconverted LaTeX: `\\cmd` text in a token, an merror, a stray `&` cell mark or a brace
    that closes nothing (a printed one is an operator)."""
    if name == "merror":
        return True
    if name not in _TOKEN_ELEMENTS:
        return False
    text = "".join(elem.itertext())
    return bool(_LATEX_LEFTOVER.search(text)) or (name == "mi" and text.strip() in {"&", "{", "}"})


def check_mathml(mathml: str, latex: str | None = None) -> list[Check]:
    """Well-formed (defusedxml), <math> root in the MathML namespace, known elements and
    attributes only, text-only tokens, sane structure, no LaTeX leftovers. With the `latex`
    the MathML was made from: every table has as many rows as the LaTeX wrote (`lost_row`;
    latex2mathml loses a row without a word, `fill_empty_last_cells` is the fix for the one
    case known, this the net for any other)."""
    if len(mathml) > MAX_MATHML_CHARS:
        return [_check("mathml.size", "too_large")]
    try:
        root = _parse_xml(mathml)
    except defusedxml.DefusedXmlException:
        return [_check("mathml.size", None), _check("mathml.well_formed", "forbidden_xml")]
    except ET.ParseError:
        return [_check("mathml.size", None), _check("mathml.well_formed", "not_well_formed")]

    elements = list(root.iter())
    tree = _tree_codes(root)
    arity_code = leftover_code = None
    bases = {id(e[0]) for e in elements if _local_name(e.tag) in _SCRIPT_ELEMENTS and len(e)}
    for elem in elements:
        name = _local_name(elem.tag)
        if name in FIXED_ARITY and len(elem) != FIXED_ARITY[name]:
            arity_code = "bad_arity"
        elif _is_empty_token(elem, name, id(elem) in bases):
            arity_code = arity_code or "empty_token"
        elif len(elem) and _has_empty_argument(elem, name):
            arity_code = arity_code or "empty_argument"
        if _is_leftover(elem, name):
            leftover_code = "unconverted_command"
    if latex is not None and _row_groups(latex)[0] != mathml_row_counts(root):
        arity_code = arity_code or "lost_row"
    too_large = len(elements) > MAX_MATHML_ELEMENTS
    return [
        _check("mathml.size", "too_large" if too_large else None),
        _check("mathml.well_formed", None),
        *(_check(name, code) for name, code in tree.items()),
        _check("mathml.depth", "too_deep" if tree_depth(root) > MAX_MATHML_DEPTH else None),
        _check("mathml.structure", arity_code),
        _check("mathml.converted", leftover_code),
    ]


# ======================================================================== alt text

ALT_MAX_CHARS = 300

_REDUNDANT_PREFIX = re.compile(
    r"^\s*(an?\s+|the\s+)?(image|picture|graphic|photo|photograph)\s+of\b", re.I
)
# Picture and document extensions that make alt text a file name ("diagram.png").
_FILE_EXTENSIONS = frozenset(
    {"png", "jpg", "jpeg", "gif", "svg", "bmp", "tif", "tiff", "webp", "heic"}
    | {"pdf", "eps", "emf", "wmf", "ai", "psd"}
)
# A run of name characters and dots: one pass over the text, no backtracking.
_NAME_RUN = re.compile(r"[\w.\-]+")
_LETTERS = re.compile(r"[A-Za-z]+")


def _has_file_name(text: str) -> bool:
    """A name, a dot, then a picture or document extension that ends there ("fig-2.PNG",
    "scan.jpeg, page 3"). Read token by token instead of with one pattern, so a long run
    of name characters costs linear time (CodeQL py/polynomial-redos)."""
    for run in _NAME_RUN.finditer(text):
        parts = run.group(0).split(".")
        for stem, after in itertools.pairwise(parts):
            letters = _LETTERS.match(after)
            named = any(c.isalnum() or c == "_" for c in stem)  # not "-" alone, as before
            if not named or letters is None or letters.group(0).lower() not in _FILE_EXTENSIONS:
                continue
            rest = after[letters.end() :]
            if not rest or not (rest[0].isalnum() or rest[0] == "_"):
                return True
    return False


# Single-token camera, scan and export names: IMG_2041, DSC0042, figure_3_2, scan-0001.
_CAMERA_PREFIXES = tuple(
    re.compile(p, re.I)
    for p in (
        *("img", "dsc", "dscn", "dcim", "pxl", "image", "fig", "figure"),
        *("scan", "screenshot", "pic", "photo"),
    )
)


def _word(c: str) -> bool:
    return c.isalnum() or c == "_"  # what `\w` matches


def _is_file_stem(text: str) -> bool:
    """A camera, scan or export name (a prefix, separators, a digit, then name characters:
    "IMG_2041", "scan-0001") or two words joined by "_" ("figure_3"). Plain string tests,
    the same answers as the pattern `^(prefix)[\\W_]*\\d[\\w\\-]*$|^\\w+_\\w+$` they replace,
    in linear time (that pattern was quadratic on "a_a_a_..." , CodeQL py/polynomial-redos)."""
    body = text[:-1] if text.endswith("\n") else text  # `$` also matched before a final newline
    if body and all(_word(c) for c in body) and "_" in body[1:-1]:
        return True
    for prefix in _CAMERA_PREFIXES:
        found = prefix.match(text)
        if found is None:
            continue
        if found.end() > len(body):
            continue
        rest, i = body[found.end() :], 0
        while i < len(rest) and not rest[i].isalnum():  # `[\W_]*`
            i += 1
        # `\d`, then `[\w\-]*` to the end
        digit = i < len(rest) and rest[i].isdecimal()
        if digit and all(_word(c) or c == "-" for c in rest[i + 1 :]):
            return True
    return False


# URLs, script URLs, data URIs, HTML tags or entities, Markdown links, LaTeX commands. A tag's
# body is `[^<>]*`: a failed match stops at the next "<", so many "<a" with no ">" stay linear.
_URL_OR_MARKUP = re.compile(
    r"https?://|\bwww\.|\b(?:javascript|vbscript):|\bdata:[a-z]+/[a-z]|</?[A-Za-z!][^<>]*>"
    r"|&#?\w+;|\]\(|\\[A-Za-z]+",
    re.I,
)
# Words that name the medium or say nothing about the content. Alt text made only of
# these ("Image", "An image", "Unreadable image", "No alt text", "N/A", "Not available")
# tells a student nothing about the figure.
PLACEHOLDER_WORDS = _words(
    """
    a an the this that here of for is no not none n na nil
    image images img picture pic photo photograph figure fig graph chart diagram graphic
    illustration drawing icon logo screenshot alt alttext text description caption
    placeholder untitled undefined null unknown unreadable illegible unavailable available
    missing todo tbd blank empty spacer insert
    """
)
# Alt text needs at least this many letters or digits to say anything ("." and "📈" do not).
ALT_MIN_ALNUM = 2
# A bare label such as "Figure 2.3" (compared after punctuation is removed: "figure 2 3").
_PLACEHOLDER_LABEL = re.compile(
    r"^(figure|fig|image|chart|graph|diagram|table|photo|picture)[\d\s]*[a-z]?$"
)
_FIGURE_LABEL = re.compile(r"^\s*(figure|fig\.?)\s*[\w]+([.\-]\w+)*\s*[:.]?\s+", re.I)
# Characters a screen reader does not voice that are not Unicode category Cf: Hangul
# fillers and the blank braille pattern.
_INVISIBLE_FILLERS = frozenset("ᅟᅠㅤﾠ⠀")


# Bidirectional embeddings, overrides and isolates (U+202A-202E, U+2066-2069). They
# reorder what is displayed without changing what a screen reader speaks, so a reviewer
# could approve one text while students hear another ("Trojan Source").
_BIDI_CONTROLS = re.compile("[\u202a-\u202e\u2066-\u2069]")


def clean_alt(alt: str) -> str:
    """The alt text to store: the visible text `check_alt` judges (format characters such
    as bidi controls and zero-width spaces removed, whitespace collapsed), so what is
    stored and rendered is exactly what was validated."""
    return _visible(alt)


def without_picture_lead(alt: str) -> str:
    """A model's alt text without a leading "An image of": a screen reader has already said
    that it is one. Only for the tool's own words; a person's are checked, never changed."""
    rest = _REDUNDANT_PREFIX.sub("", alt, count=1).lstrip()
    return rest[:1].upper() + rest[1:] if rest and rest != alt else alt


def strip_invisible(text: str) -> str:
    """Text without invisible format characters (zero-width space, invisible separators,
    BOM, bidi marks: category Cf) or filler characters; spaces and line breaks stay."""
    return "".join(
        ch for ch in text if unicodedata.category(ch) != "Cf" and ch not in _INVISIBLE_FILLERS
    )


def _visible(text: str) -> str:
    """Text without invisible format characters (zero-width space, invisible separators,
    BOM, bidi marks: category Cf) or filler characters, whitespace collapsed."""
    return " ".join(strip_invisible(text).split())


def _plain(text: str) -> str:
    """Lowercase, punctuation removed, whitespace collapsed (for fuzzy comparisons)."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(" " if unicodedata.category(ch).startswith(("P", "S")) else ch for ch in text)
    return " ".join(text.split())


def _without_figure_label(text: str) -> str:
    return _FIGURE_LABEL.sub("", text, count=1)


def _is_placeholder(text: str, plain: str) -> bool:
    if sum(ch.isalnum() for ch in text) < ALT_MIN_ALNUM:
        return True  # only punctuation, symbols or emoji
    return all(word in PLACEHOLDER_WORDS for word in plain.split()) or bool(
        _PLACEHOLDER_LABEL.match(plain)
    )


def check_alt(alt: str, *, decorative: bool, caption: str | None = None) -> list[Check]:
    """Length, no 'image of', no file names, no URLs/markup, not a placeholder, not a
    caption copy. Judged on the visible text (invisible format characters removed), so
    store `clean_alt(alt)`. Bidi controls are an error on their own: text that still has
    them was not cleaned, and would display differently from how it is spoken."""
    text = _visible(alt)
    if decorative:
        return [_check("alt.decorative", "decorative_with_text" if text else None)]
    if not text:
        return [_check("alt.not_empty", "empty")]
    plain = _plain(text)
    is_filename = _has_file_name(text) or (" " not in text and _is_file_stem(text))
    is_placeholder = _is_placeholder(text, plain)
    is_caption_copy = bool(caption and caption.strip()) and _plain(
        _without_figure_label(text)
    ) == _plain(_without_figure_label(caption or ""))
    return [
        _check("alt.not_empty", None),
        _check("alt.length", "too_long" if len(text) > ALT_MAX_CHARS else None),
        _check(
            "alt.no_redundant_prefix",
            "redundant_prefix" if _REDUNDANT_PREFIX.match(text) else None,
            "warning",
        ),
        _check("alt.not_filename", "filename" if is_filename else None),
        _check("alt.no_url_or_markup", "url_or_markup" if _URL_OR_MARKUP.search(text) else None),
        _check("alt.not_placeholder", "placeholder" if is_placeholder else None),
        _check("alt.not_caption_copy", "caption_copy" if is_caption_copy else None, "warning"),
        _check("alt.no_bidi_controls", "bidi_control" if _BIDI_CONTROLS.search(alt) else None),
    ]
