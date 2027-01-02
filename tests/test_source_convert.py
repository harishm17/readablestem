"""LaTeX sources converted end to end with the real LaTeXML in the real sandbox and the fake model
client (no key, no network): the fixtures in tests/fixtures/source/. Skipped where LaTeXML or a
working bubblewrap is missing (docs/development.md, "LaTeX source tests")."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import unescape

import pytest

from readablestem.config import get_settings
from readablestem.core.types import DocumentResult, Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.source import envelope
from readablestem.source.convert import SourceFailed, convert_source
from readablestem.source.support import SUPPORT
from source_support import LOSSES, fixture, loss_upload, make_zip, needs_latexml, png_bytes
from steps_support import NO_FIGURE_DETAILS

pytestmark = needs_latexml


def convert(name: str, extra: dict[str, bytes | str] | None = None, client=None):
    """A fixture as a `.tex` upload, or as a zip when it comes with other files."""
    text = fixture(f"{name}.tex")
    if extra:
        blob = envelope.wrap(
            "zip", f"{name}.zip", f"{name}.tex", make_zip({f"{name}.tex": text, **extra})
        )
    else:
        blob = envelope.wrap("tex", f"{name}.tex", None, text.encode())
    client = client or FakeVisionClient()
    result = convert_source(blob, settings=get_settings(), client=client).result
    # every fixture is read whole: nothing the reader's skip list does not name is left out
    report = result.source_report
    assert report is not None and (report.unread_words, report.unread_pictures) == (0, 0)
    return result


def by_status(result: DocumentResult, kind: Kind) -> dict[Status, int]:
    counts: dict[Status, int] = {}
    for fix in result.fixes:
        if fix.kind is kind:
            counts[fix.status] = counts.get(fix.status, 0) + 1
    return counts


def test_amsmath_gives_exact_equations_with_no_decision():
    result = convert("amsmath")
    assert result.origin == "latex" and result.title == "Equations"
    assert by_status(result, Kind.EQUATION) == {Status.ACCEPTED: 6}
    assert result.stats.required_decisions == 0 and result.stats.model_calls == 0
    latex = [f.equation.latex for f in result.fixes if f.equation]
    assert any("vmatrix" in text for text in latex) and any(r"\int" in text for text in latex)
    assert "<math" in result.html and "<mtable" in result.html  # the matrix and the cases
    assert "web version of a LaTeX source from your course" in result.html
    assert not [c for c in result.html_checks if not c.passed and c.severity == "error"]


def test_mhchem_is_a_decision_with_our_own_reading_as_the_proposal():
    result = convert("mhchem")
    equations = [f for f in result.fixes if f.kind is Kind.EQUATION]
    assert [f.status for f in equations] == [Status.NEEDS_REVIEW, Status.NEEDS_REVIEW]
    assert all(f.review == "required" and f.equation is not None for f in equations)
    assert result.stats.required_decisions == 2
    # the one error, and the line that no compile witness ran (`source_not_compared`)
    assert [n.code for n in result.notices] == ["source_not_compared", "source_error"]


def test_a_bibliography_becomes_a_list_with_no_repeats():
    result = convert("bib")
    items = [e.text for e in result.elements if e.kind is Kind.LIST_ITEM]
    assert items == ["I. Newton, Principia, 1687.", "G. Leibniz, Nova Methodus, 1684."]
    assert result.html.count("Newton") == 1


def test_the_authors_compiled_reference_list_is_the_one_on_the_page():
    """The PDF's order and numbers, not those LaTeXML would make from the `.bib`; the `.bib` when
    the compiled list is older than the text, or LaTeXML cannot read it."""
    main = (
        "\\documentclass{article}\\usepackage[numbers]{natbib}\\begin{document}\n"
        "First \\citep{z}, then \\citep[see][p. 3]{a}.\n"
        "\\bibliographystyle{unsrtnat}\\bibliography{refs}\n\\end{document}\n"
    )
    refs = (
        "@article{a, author={Ada Abel}, title={On sets}, journal={J}, year=1990}\n"
        "@article{z, author={Zoe Zorn}, title={On chains}, journal={J}, year=1935}\n"
    )
    zorn = "\\bibitem[Zorn(1935)]{z}\nZoe Zorn.\n\\newblock On chains, 1935.\n"
    abel = "\\bibitem[Abel(1990)]{a}\nAda Abel.\n\\newblock On sets, 1990.\n"

    def listed(entries: str) -> list[tuple[str | None, str]]:
        compiled = f"\\begin{{thebibliography}}{{2}}\n{entries}\\end{{thebibliography}}\n"
        # a letter that is not UTF-8 in a comment is no reason to leave the list
        listing = "% Andr\u00e9\n".encode("latin-1") + compiled.encode()
        files = {"main.tex": main, "refs.bib": refs, "main.bbl": listing}
        blob = envelope.wrap("zip", "p.zip", None, make_zip(files))
        result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
        items = [e for e in result.elements if e.kind is Kind.LIST_ITEM]
        return [(e.list_marker, e.text or "") for e in items]

    assert listed(zorn + abel) == [
        ("[1]", "Zoe Zorn. On chains, 1935."),
        ("[2]", "Ada Abel. On sets, 1990."),
    ]
    unknown = zorn.replace("On chains", "\\APACtitle{On chains}")
    for entries in (zorn, unknown + abel):
        assert {words.split(" (")[0] for _, words in listed(entries)} == {"A. Abel", "Z. Zorn"}


# What LaTeXML numbers, dates and cites otherwise than the PDF (`source/compat.tex`, `bindings/`).
AS_IN_THE_PDF = {
    "amsmath": (
        "\\documentclass{article}\\usepackage{amsmath}\\begin{document}\n"
        "\\[ a=b \\tag{*}\\label{star} \\] By (\\ref{star}), on \\today.\n\\end{document}\n",
        ["By (*), on DATE."],
        ["(*)"],
    ),
    "caption": (
        "\\documentclass{article}\\usepackage{caption}\\begin{document}\n"
        "\\begin{figure}x\\caption{One}\\end{figure}\n"
        "\\begin{figure}\\ContinuedFloat y\\caption{More of it}\\end{figure}\n"
        "\\begin{figure}z\\caption{Two}\\label{two}\\end{figure}\n"
        "See \\ref{two}.\n\\end{document}\n",
        ["Figure 1: More of it", "Figure 2: Two", "See 2."],
        [],
    ),
    "revtex": (
        "\\documentclass[aps,pra]{revtex4-1}\\begin{document}\n"
        "\\section{One}\\subsection{Two}\\label{two}\n"
        "\\begin{table}\\caption{Data}\\label{data}\\begin{tabular}{l}x\\end{tabular}\\end{table}\n"
        "Smith \\cite{s} in \\ref{two}, \\ref{data} and (\\ref{last}).\n"
        "\\appendix\\section{More}\\begin{equation}a=b\\label{last}\\end{equation}\n"
        "\\begin{thebibliography}{1}\\bibitem[Smith(1960)]{s} On time.\\end{thebibliography}\n"
        "\\end{document}\n",
        ["I One", "A Two", "Table I: Data", "Smith [1] in I A, I and (A1)."],
        ["(A1)"],
    ),
    "revtex with the author's own styles": (
        "\\documentclass[aps,pra]{revtex4-1}\\usepackage{amsmath}\\setcitestyle{authoryear,round}\n"
        "\\numberwithin{equation}{section}\\renewcommand{\\thetable}{\\arabic{table}}\n"
        "\\begin{document}\\section{One}\n"
        "\\begin{table}\\caption{Data}\\label{data}\\begin{tabular}{l}x\\end{tabular}\\end{table}\n"
        "\\citet{s} in \\ref{data} and (\\ref{last}).\n"
        "\\appendix\\section{More}\\begin{equation}a=b\\label{last}\\end{equation}\n"
        "\\begin{thebibliography}{1}\\bibitem[Smith(1960)]{s} On time.\\end{thebibliography}\n"
        "\\end{document}\n",
        ["Table 1: Data", "Smith (1960) in 1 and (A.1)."],
        ["(A.1)"],
    ),
    "revtex 4.2": (
        "\\documentclass[aps,amsmath]{revtex4-2}\\begin{document}\n"
        "\\begin{equation}a=b\\nonumber\\end{equation}\n"
        "\\begin{equation}c=d\\tag{T}\\label{tag}\\end{equation}\n"
        "\\begin{equation}e=f\\label{one}\\end{equation}\n"
        "See \\ref{tag} and \\ref{one}.\n\\end{document}\n",
        ["See T and 1."],
        [None, "(T)", "(1)"],
    ),
    # packages LaTeXML has no code for, with their numbers and titles (`bindings/`)
    "tikz beside a tag": (
        "\\documentclass{article}\\usepackage{amsmath,tikz}\\begin{document}\n"
        "\\[a=b\\tag{T}\\label{t}\\] See \\ref{t}.\n\\end{document}\n",
        ["See T."],
        ["(T)"],
    ),
    "algorithm, algpseudocode": (
        "\\documentclass{article}\\usepackage{algorithm}\\usepackage[noend]{algpseudocode}\n"
        "\\algnewcommand\\Stop{\\textbf{stop}}\\begin{document}\n"
        "\\begin{algorithm}\\begin{algorithmic}[1]\\Require a number\n"
        "\\While{it is large}\\Comment{shrink}\n"
        "\\State halve it\\label{half}\n\nIt gets smaller.\n"
        "\\State look at it\\EndWhile It is small.\n"
        "\\State\\Stop\\\\ \\Call{Show}{.5}\n"
        "\\end{algorithmic}\\caption{Halving}\\label{alg}\\end{algorithm}\n"
        "Line \\ref{half} of Algorithm \\ref{alg}.\n\\end{document}\n",
        [
            "Algorithm 1 Halving",
            "Require: a number",
            "1: while it is large do ▷ shrink",
            "2: halve it",
            "3: look at it It is small.",
            "4: stop",
            "5: Show(.5)",
            "Line 2 of Algorithm 1.",
        ],
        [],
    ),
    "an algorithm in a line of another": (
        "\\documentclass{article}\\usepackage{algpseudocode}\\begin{document}\n"
        "\\begin{algorithmic}\\State One\\\\ Two \\State\n"
        "\\begin{algorithmic}\\State Three\\\\ \\textbf{Four \\\\ five}\\end{algorithmic}\n"
        "\\end{algorithmic}\n\\end{document}\n",
        ["One", "Two", "Three", "Four five"],
        [],
    ),
    "algorithmic": (
        "\\documentclass{article}\\usepackage[Procedure]{algorithm}\n"
        "\\usepackage[noend]{algorithmic}\\begin{document}\n"
        "\\begin{algorithm}\\caption{Halving}\\begin{algorithmic}[1]\\REQUIRE a number\n"
        "\\IF[.5 too]{it is odd}\\STATE add one \\COMMENT{now even}\\ENDIF It is even.\n"
        "\\ENSURE it is even\\label{even}\\STATE halve \\[x\\] once\\label{half}\n"
        "\\end{algorithmic}\\end{algorithm}\nSee \\ref{even} and \\ref{half}.\n\\end{document}\n",
        [
            "Procedure 1 Halving",
            "Require: a number",
            "1: if it is odd then {.5 too}",
            "2: add one {now even} It is even.",
            "See 2 and 3.",
        ],
        [None],
    ),
    "tcolorbox": (
        "\\documentclass{article}\\usepackage[most]{tcolorbox}\n"
        "\\newtcbtheorem[number within=section]{rule}{Rule}{colback=red!5}{ru}\n"
        "\\lstset{frame=none}\\newtcolorbox{hint}[1]{title=Hint: #1}\n"
        "\\begin{document}\\section{One}\n"
        "\\begin{rule}{Signs}{sign}Mind them.\\end{rule}\n"
        "\\begin{hint}{units}Write them. \\tcblower Always.\\end{hint}\n"
        "See \\ref{ru:sign}.\n\\end{document}\n",
        ["Rule 1.1: Signs", "Mind them.", "Hint: units", "Write them.", "Always.", "See 1.1."],
        [],
    ),
    "mdframed": (
        "\\documentclass{article}\\usepackage[nobreak=true]{mdframed}\\newmdtheoremenv{claim}{Claim}\n"
        "\\begin{document}\n\\begin{claim}\\label{c}It holds.\\end{claim}\n"
        "\\begin{mdframed}[frametitle={Note},linewidth=2pt]By \\ref{c}.\\end{mdframed}\n"
        "\\end{document}\n",
        ["Claim 1", "It holds.", "Note", "By 1."],
        [],
    ),
    "csquotes": (
        '\\documentclass{article}\\usepackage[autostyle]{csquotes}\\MakeOuterQuote{"}\n'
        '\\begin{document}\n"One \\enquote{two}", she said, \\enquote{three}.\n\\end{document}\n',
        ["“One \u2018two\u2019”, she said, “three”."],
        [],
    ),
    "elsarticle": (
        "\\documentclass{elsarticle}\\begin{document}\\appendix\\section{More}\\label{more}\n"
        "\\begin{equation}a=b\\label{last}\\end{equation} See \\ref{more} and (\\ref{last}).\n"
        "\\end{document}\n",
        ["See Appendix A and (A.1)."],
        ["(A.1)"],
    ),
    # the bullets of a list are drawn; a mark with a letter or number in it is text
    "marks of lists": (
        "\\documentclass{article}\\begin{document}\n"
        "\\begin{itemize}\\item One\\item[Q2)] Two\\end{itemize}\n"
        "\\fbox{\\parbox{5cm}{\\begin{enumerate}\\item[(i)] Three\\end{enumerate}}}\n"
        "\\begin{thebibliography}{1}\\bibitem{a} Abel.\\bibitem[Bo13]{b} Bohr.\n"
        "\\end{thebibliography} See \\cite{a} and \\cite{b}.\n\\end{document}\n",
        ["Q2) Two", "(i) Three", "[1] Abel.", "[Bo13] Bohr.", "See [1] and [Bo13]."],
        [],
    ),
    "blocks in items": (
        "\\documentclass{article}\\begin{document}\\begin{enumerate}\\item One\n"
        "\\begin{itemize}\\item Two\n\nMore.\n\\[x=1\\]\\item Three\\end{itemize}\n"
        "\\begin{description}\\item[Four] is.\n\nMore.\\end{description}\\item Five\n"
        "\\end{enumerate}\n\\begin{enumerate}\\item Six\\end{enumerate}\\[y=2\\]\n"
        "\\begin{enumerate}\\item Seven\\end{enumerate}\n"
        "\\begin{description}\\item[Eight] is.\n\nMore.\\end{description}\n"
        "\\begin{description}\\item[Nine] is.\\end{description}\\end{document}\n",
        ["More.Five"],
        [None, None],
    ),
    # words that wait for the block they open: a term, then a theorem's title, then a proof's
    "terms and titles in a row": (
        "\\documentclass{article}\\usepackage{amsthm}\\newtheorem{theorem}{Theorem}\n"
        "\\begin{document}\\begin{description}\\item[Compactness] \\begin{theorem}[Tychonoff]\n"
        "\\begin{proof}By nets.\\end{proof}\\end{theorem}\\end{description}\\end{document}\n",
        ["Compactness Theorem 1 (Tychonoff). Proof. By nets."],
        [],
    ),
    # LaTeXML ends the lines of a long formula with `%`; what `\phantom` holds is not printed
    "long formula in a cell, phantoms": (
        "\\documentclass{article}\\begin{document}\\begin{tabular}{ll}a & b\\\\ it is "
        "$" + "\\beta+\\pi+" * 9 + "z$ here & 3.1\\phantom{0} m\\end{tabular}\n\n"
        "Input\\phantom{Output}: none.\\end{document}\n",
        ["it is " + "β+π+" * 9 + "z here", "3.1 m", "Input : none."],
        [],
    ),
    # rows of an `array` in a row are not equations; a label in a row without a number is the
    # next's, but in `gather` the section's
    "rows of equations": (
        "\\documentclass{article}\\usepackage{amsmath}\\begin{document}\\section{One}\n"
        "\\begin{align} a&=\\left(\\begin{array}{c}b\\\\c\\end{array}\\right)\\label{one}\\\\\n"
        "d&=e\\notag\\label{two}\\\\ &=f \\end{align}\n"
        "\\begin{multline}g\\\\=h\\tag{H}\\label{tag}\\end{multline}\n"
        "\\begin{equation}i=j\\label{three}\\end{equation}\n"
        "\\begin{multline*}k\\\\=l\\tag{S}\\end{multline*}\n"
        "\\begin{gather}m\\notag\\label{section}\\\\ n\\label{four}\\end{gather}\n"
        "See \\ref{one}, \\ref{two}, \\ref{tag}, \\ref{three}, "
        "\\ref{section} and \\ref{four}.\n\\end{document}\n",
        ["See 1, 2, H, 3, 1 and 4."],
        ["(1)", None, "(2)", "(H)", "(3)", None, None, "(4)"],
    ),
}


# What stands inside what on the page, the tags without their attributes: a block of an item stays
# in it, and the list goes on after it; a list after a list, or after a display, is one of its own
NESTED = {
    "algorithm, algpseudocode": r"It gets smaller\.</p></li><li><span>3:",
    "blocks in items": (
        r"<ol><li>One<ul><li>Two<p>More\.</p><div>.*?</div></li><li>Three</li></ul>"
        r"<dl><dt>.*?Four.*?</dt><dd>is\.<p>More\.</p></dd></dl></li><li>Five</li></ol>"
        r"\s*<ol><li>Six</li></ol>\s*<div>.*?</div>\s*<ol><li>Seven</li></ol>"
        r"\s*<dl><dt>.*?Eight.*?<p>More\.</p></dd></dl>\s*<dl><dt>.*?Nine"
    ),
}


@pytest.mark.parametrize("name", AS_IN_THE_PDF)
def test_numbers_dates_and_citations_are_those_of_the_pdf(name):
    source, expected, equations = AS_IN_THE_PDF[name]
    blob = envelope.wrap("tex", "main.tex", None, source.encode())
    before = datetime.now(UTC)
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    words = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", result.html)))
    days = {f"{day:%B} {day.day}, {day.year}" for day in (before, datetime.now(UTC))}
    for text in expected:
        assert any(text.replace("DATE", day) in words for day in days), (text, words)
    assert [e.equation_label for e in result.elements if e.kind is Kind.EQUATION] == equations
    assert re.search(NESTED.get(name, ""), re.sub(r"<(\w+)[^>]*>", r"<\1>", result.html))


def test_a_list_for_each_part_and_a_list_numbered_by_hand_keep_their_entries_and_numbers():
    """LaTeXML makes a part's own list only from the `.bib`; a number typed by hand is the one the
    text cites, also where it is not the entry's place."""
    entry = "\\bibitem{}{{{}}} {}.\n"
    compiled = "\\begin{{thebibliography}}{{9}}\n{}\\end{{thebibliography}}\n"

    def listed(files: dict[str, str]) -> list[tuple[str | None, str]]:
        blob = envelope.wrap("zip", "p.zip", None, make_zip(files))
        result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
        items = [e for e in result.elements if e.kind is Kind.LIST_ITEM]
        return [(e.list_marker, (e.text or "").split(" (")[0].rstrip(".")) for e in items]

    parts = (
        "\\documentclass{article}\\usepackage{bibunits}\\begin{document}\nFirst \\cite{a}.\n"
        "\\bibliographystyle{plain}\\bibliography{refs}\n"
        "\\begin{bibunit}[plain]Then \\cite{a}.\n\\putbib[refs]\\end{bibunit}\n\\end{document}\n"
    )
    refs = "@article{a, author={Ada Abel}, title={On sets}, journal={J}, year=1990}\n"
    files = {
        "main.tex": parts,
        "refs.bib": refs,
        "main.bbl": compiled.format("\\bibitem{a} Abel.\n"),
    }
    assert listed(files) == [("[1]", "A. Abel"), ("[1]", "A. Abel")]

    typed = [("[1]", "Abel"), ("[2]", "Bohr"), ("[2b]", "Cantor"), ("[3]", "Dirac")]
    entries = "".join(entry.format(label, name, name) for label, name in typed)
    text = "\\documentclass{article}\\begin{document}\n\\cite{Abel}, \\cite{Bohr}, \\cite{Dirac}.\n"
    assert listed({"main.tex": f"{text}{compiled.format(entries)}\\end{{document}}\n"}) == typed


def test_a_quote_or_quotation_environment_is_a_block_quotation_and_verse_is_not():
    result = convert("quotes")
    roles = {e.text.split(",")[0].split(".")[0]: e.role for e in result.elements if e.text}
    assert roles["A plain paragraph before the quotations"] is None
    assert roles["A short quotation"] == "quote" and roles["Its second paragraph"] == "quote"
    assert roles["Text that goes on after it"] is None
    assert roles["A line of verse and its second line"] is None
    # A verse keeps its line end: on the page it is a line break, not a space between words.
    assert '<p id="p1-e7">A line of verse<br>and its second line</p>' in result.html
    # The student page writes the two paragraphs of the quotation in one `blockquote`.
    quoted = result.html.split("<blockquote>")[2].split("</blockquote>")[0]
    assert "longer quotation" in quoted and "Its second paragraph" in quoted


def test_a_broken_macro_is_a_required_decision_showing_the_tex():
    result = convert("broken_macro")
    statuses = by_status(result, Kind.EQUATION)
    assert statuses == {Status.ACCEPTED: 1, Status.FAILED: 2}
    failed = [
        e for e in result.elements if (f := result.fix_for(e.id)) and f.status is Status.FAILED
    ]
    assert {e.text for e in failed} == {r"\mysterycommand{x}+y", r"\anotherunknown{z}=1"}
    assert result.stats.required_decisions == 2
    assert r"\mysterycommand{x}+y" in result.html  # shown as written, flagged


def test_figures_from_the_project_go_through_the_figure_step():
    name = "rich_figure"

    def figure(request):
        return {
            "figure_type": "chart",
            "decorative": False,
            "alt": "A red box",
            "confidence": 0.95,
            **NO_FIGURE_DETAILS,
        }

    client = FakeVisionClient(responders={"figure": figure})
    result = convert(name, extra={"fig1.png": png_bytes()}, client=client)
    figures = [f for f in result.fixes if f.kind is Kind.FIGURE]
    assert len(figures) == 1
    assert [r.step for r in client.requests] == ["figure"]  # one picture, one request
    assert figures[0].status in {Status.ACCEPTED, Status.NEEDS_REVIEW}
    assert "data:image/png;base64" in result.html  # the project's picture is in the file


def test_a_project_that_is_not_latex_fails_with_a_plain_code():
    blob = envelope.wrap(
        "tex", "a.tex", None, b"\\documentclass{article}\n\\begin{document}\\end{document}"
    )
    with pytest.raises(SourceFailed) as raised:
        convert_source(blob, settings=get_settings(), client=FakeVisionClient())
    assert raised.value.code in {"source_unreadable", "source_failed"}


def test_a_package_file_of_the_upload_that_fails_the_lint_is_not_given_to_latexml():
    # LaTeXML's `algorithm` binding loads the raw file of that name when the project holds one
    # (a paper that comes with its own copy). A file that fails the lint, as a journal's class
    # with its `\openout` does, is left out of the project: the upload converts, without it.
    own = "\\newwrite\\w\\immediate\\openout\\w=\\jobname.spl\n\\AtBeginDocument{Smuggled words.}\n"
    main = (
        "\\documentclass{article}\n\\usepackage{algorithm}\n"
        "\\begin{document}\nHello $x$.\n\\end{document}\n"
    )
    files = {"main.tex": main, "algorithm.sty": own}
    blob = envelope.wrap("zip", "p.zip", "main.tex", make_zip(files))
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    assert "Hello" in result.html and "Smuggled" not in result.html


OWN_STYLE = (
    "\\newtheorem{claim}{Claim}\n\\newcommand{\\course}{Waves and Optics}\n"
    "\\newcommand{\\speed}{v}\n"
)


@pytest.mark.parametrize(
    ("files", "end"),
    [
        (
            {
                "main.tex": "\\documentclass{article}\n\\usepackage{header}\n\\begin{document}\n"
                "Notes for \\course.\n\\begin{claim}Light bends.\\end{claim}\n\\end{document}\n",
                "header.sty": OWN_STYLE,
            },
            "read",
        ),
        (  # a heading that only sets its spaces and fonts loses nothing
            {
                "main.tex": "\\documentclass{lecture}\n\\begin{document}\n"
                "\\section{Notes for \\course.}\n"
                "\\begin{claim}Light bends.\\end{claim}\n\\end{document}\n",
                "lecture.cls": "\\LoadClass{article}\n\\renewcommand\\section{\\@startsection"
                "{section}{1}{\\z@}{-3ex}{1ex}{\\normalfont\\large}}\n" + OWN_STYLE,
            },
            "read",
        ),
        (  # a command that only a formula uses stays the question it always was
            {
                "main.tex": "\\documentclass{article}\n\\usepackage{header}\n\\begin{document}\n"
                "The speed is $\\speed$.\n\\end{document}\n",
                "header.sty": OWN_STYLE,
            },
            "asked",
        ),
        (  # so does the first one of a row, which LaTeXML reads before it begins the formula
            {
                "main.tex": "\\documentclass{article}\n\\usepackage{amsmath,header}\n"
                "\\begin{document}\n\\begin{align}\\speed &= 1\\end{align}\n\\end{document}\n",
                "header.sty": OWN_STYLE + "\\fancylayout\n",
            },
            "asked",
        ),
        (  # slides are refused, also when the project's own class makes them
            {
                "main.tex": "\\documentclass{lecture}\n\\begin{document}\n"
                "Notes for \\course.\n\\end{document}\n",
                "lecture.cls": "\\LoadClass{beamer}\n" + OWN_STYLE,
            },
            "source_unsupported_class",
        ),
        (  # what only the project's own `\\maketitle` prints would be missing without a word
            {
                "main.tex": "\\documentclass{lecture}\n\\title{Waves}\n"
                "\\affiliation{Harbour College}\n\\begin{document}\n\\maketitle\n"
                "Notes for \\course.\n\\end{document}\n",
                "lecture.cls": "\\newcommand{\\affiliation}[1]{\\gdef\\@aff{#1}}\n"
                "\\newcommand{\\maketitle}{\\@title\\par\\@aff}\n" + OWN_STYLE,
            },
            "source_unsupported_class",
        ),
        (  # also when it is made inside a group
            {
                "main.tex": "\\documentclass{lecture}\n\\title{Waves}\n\\begin{document}\n"
                "\\maketitle\nNotes for \\course.\n\\end{document}\n",
                "lecture.cls": "\\LoadClass{article}\n"
                "{\\gdef\\maketitle{\\@title\\par Harbour College}}\n" + OWN_STYLE,
            },
            "source_unsupported_class",
        ),
        (  # a heading whose style prints a word through a command of the project
            {
                "main.tex": "\\documentclass{lecture}\n\\begin{document}\n"
                "\\section{Waves}\nNotes for \\course.\n\\end{document}\n",
                "lecture.cls": "\\LoadClass{article}\n\\newcommand\\prefix{Lecture }\n"
                "\\renewcommand\\section{\\@startsection{section}{1}{\\z@}{-3ex}{1ex}"
                "{\\large\\prefix}}\n" + OWN_STYLE,
            },
            "source_unsupported_class",
        ),
        (  # the same for an environment, a heading or an author line LaTeXML has its own of
            {
                "main.tex": "\\documentclass{lecture}\n\\begin{document}\n"
                "Notes for \\course.\n\\begin{quote}Light bends.\\end{quote}\n\\end{document}\n",
                "lecture.cls": "\\LoadClass{article}\n"
                "\\renewenvironment{quote}{Not proved: }{}\n" + OWN_STYLE,
            },
            "source_unsupported_class",
        ),
    ],
    ids=[
        "commands_in_the_text",
        "a_heading_of_its_own",
        "a_command_in_a_formula",
        "a_command_that_opens_a_row",
        "slides",
        "a_title_page_of_its_own",
        "a_title_page_made_in_a_group",
        "a_heading_that_prints_a_word",
        "a_quote_of_its_own",
    ],
)
def test_the_projects_own_style_file_is_read_when_the_job_would_stop_without_it(files, end):
    blob = envelope.wrap("zip", "p.zip", "main.tex", make_zip(files))
    if end.startswith("source_"):
        with pytest.raises(SourceFailed) as raised:
            convert_source(blob, settings=get_settings(), client=FakeVisionClient())
        assert (raised.value.code, raised.value.detail["class"]) == (end, "lecture")
        return
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    assert any(fix.review == "required" for fix in result.fixes) is (end == "asked")
    if end == "read":
        text = " ".join(re.sub(r"<[^>]+>", "", result.html).split())
        assert (
            "Notes for Waves and Optics." in text and "Claim 1" in text and "Light bends." in text
        )


def test_a_figure_or_table_turned_sideways_has_its_caption():
    main = (
        "\\documentclass{article}\\usepackage{rotating,graphicx}\\begin{document}\n"
        "\\begin{sidewaysfigure}\\includegraphics{fig1}\\caption{Growth}\\end{sidewaysfigure}\n"
        "\\begin{sidewaystable}\\caption{Masses}\\begin{tabular}{l}x\\end{tabular}"
        "\\end{sidewaystable}\n\\end{document}\n"
    )
    blob = envelope.wrap(
        "zip", "p.zip", "main.tex", make_zip({"main.tex": main, "fig1.png": png_bytes()})
    )
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    figure, table = result.elements
    assert (figure.caption, table.table.caption) == ("Growth", "Masses")
    assert result.source_report.unread_words == 0


def test_a_float_with_two_captions_has_both_each_at_its_own_picture():
    picture = "\\includegraphics{fig1}"
    floats = "".join(
        f"\\begin{{figure}}{picture}\\caption{{First {n}}}{picture * (n - 1)}"
        f"\\caption{{Last {n}}}\\label{{f{n}}}\\end{{figure}}\nSee \\ref{{f{n}}}.\n\n"
        for n in (1, 2, 3)
    )
    main = (
        "\\documentclass{article}\\usepackage{graphicx}\\begin{document}\n"
        f"{floats}\\end{{document}}\n"
    )
    blob = envelope.wrap(
        "zip", "p.zip", "main.tex", make_zip({"main.tex": main, "fig1.png": png_bytes()})
    )
    elements = convert_source(
        blob, settings=get_settings(), client=FakeVisionClient()
    ).result.elements
    read = [(e.kind, (e.printed or "").strip(), e.caption or e.text) for e in elements]
    figure, line = Kind.FIGURE, Kind.PARAGRAPH
    assert read == [
        (figure, "Figure 2:", "Last 1"),
        (line, "Figure 1:", "First 1"),  # one picture: the other caption is a line of text
        (line, "", "See 2."),
        (figure, "Figure 3:", "First 2"),
        (figure, "Figure 4:", "Last 2"),
        (line, "", "See 4."),
        (figure, "Figure 5:", "First 3"),
        (figure, "Figure 6:", "Last 3"),
        (figure, "", None),
        (line, "", "See 6."),
    ]
    by_id = {e.id: e for e in elements}
    led = [by_id[link.target_id].caption for e in elements for link in e.links]
    assert led == ["Last 1", "Last 2", "Last 3"]


# ------------------------------------------------------------------ what LaTeXML reported


@pytest.mark.parametrize(
    "name",
    [
        "self_calling_macro",
        "missing_package",
        "algorithm_unknown_block",
        "tcolorbox_unknown_command",
        "tcolorbox_words_in_an_option",
        "mdframed_unknown_command",
        "tikz_figure",
        "tikz_plot",
        "tikz_diagram",
        "tikz_in_a_line",
        "tikz_counter_in_a_drawing",
        "tikz_global_in_a_drawing",
        "algorithm_list",
        "algorithm_step_set_in_by_hand",
        "csquotes_unknown_command",
        "csquotes_words_around_a_quotation",
        "csquotes_other_language",
        "listings_package",
        "named_colours",
        "cell_picture",
        "cell_formula",
        "class_before_syntax",
        "latin_1",
        "latin_1_verbatim",
        "options_below",
    ],
)
def test_the_report_names_what_latexml_said(name):
    """Each source that would lose content stops with the names for the job page (SW42.2), or
    converts with what it holds read and its decisions required (SW42.4), never leaving
    anything unread."""
    row = LOSSES[name]
    data, filename = loss_upload(name)
    kind = "zip" if filename.endswith(".zip") else "tex"
    blob = envelope.wrap(kind, filename, "main.tex" if kind == "zip" else None, data)
    if row.code is not None:
        with pytest.raises(SourceFailed) as raised:
            convert_source(blob, settings=get_settings(), client=FakeVisionClient())
        assert raised.value.code == row.code and raised.value.detail
        items = raised.value.detail["items"]
        named = [item for item in items if item["name"] == row.shown]
        detail = raised.value.detail
        assert named or row.shown in (detail.get("package"), detail.get("class"))
        if name == "self_calling_macro":
            assert named and named[0]["file"] == "main.tex"
        return
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    assert row.shown in result.html
    assert sum(1 for e in result.elements if e.kind is Kind.FIGURE) == row.figures
    if row.decision is not None:
        assert any(
            f.review == "required"
            and row.decision in (f.reason, *(c.code for c in f.checks if not c.passed))
            for f in result.fixes
        )
    assert result.source_report is not None
    assert (result.source_report.unread_words, result.source_report.unread_pictures) == (0, 0)


# The constructs of the reader probe (SW42.4): (preamble, body), each body with a marker word.
CONSTRUCTS: dict[str, tuple[str, str]] = {
    "abstract": ("", "\\begin{abstract}Abstract ZQabstract words.\\end{abstract}"),
    "verbatim": ("", "\\begin{verbatim}\ncode ZQverbatim line\n\\end{verbatim}"),
    "centered_picture": (
        "\\usepackage{graphicx}",
        "\\begin{center}\\includegraphics{c1.png}\\end{center}",
    ),
}


def construct(name: str) -> str:
    preamble, body = CONSTRUCTS[name]
    head = f"\\documentclass{{article}}\n{preamble}\n"
    if name == "thanks":
        return (
            head + "\\title{T\\thanks{Thanks ZQthanks}}\\author{A. Writer ZQauthor}\\date{Fall "
            "ZQdate}\\begin{document}\\maketitle Text.\\end{document}\n"
        )
    if name == "toc":
        return (
            head + "\\begin{document}\\tableofcontents\\section{First ZQtoc}Text.\\end{document}\n"
        )
    if name == "title_only":
        return (
            head + "\\title{Title ZQtitleonly}\\begin{document}\\maketitle Text.\\end{document}\n"
        )
    return head + "\\begin{document}\n\\section{S}Lead.\n\n" + body + "\n\\end{document}\n"


@pytest.mark.parametrize("name", ["abstract", "centered_picture", "verbatim"])
def test_every_construct_is_read_or_said(name):
    """Whatever the source holds is in the result, or the job says it is not (SW42.4): each
    marker word is in the result or there is a required notice, and each picture asked for is
    a figure (a `picture` drawing is one)."""
    import json
    import re

    text = construct(name)
    pictures = re.findall(r"\\includegraphics(?:\[[^]]*\])?\{([^}]+)\}", text)
    files = {f: png_bytes(colour=(40 + 20 * i, 30, 30)) for i, f in enumerate(pictures)}
    if files:
        blob = envelope.wrap("zip", "probe.zip", "main.tex", make_zip({"main.tex": text, **files}))
    else:
        blob = envelope.wrap("tex", "probe.tex", None, text.encode())
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    everything = json.dumps(result.model_dump(mode="json"), ensure_ascii=False)
    lost = [m for m in sorted(set(re.findall(r"ZQ[a-z]+", text))) if m not in everything]
    assert not lost or any(n.review == "required" for n in result.notices)
    asked = len(pictures) + text.count("\\begin{picture}")
    assert sum(1 for e in result.elements if e.kind is Kind.FIGURE) == asked


PLACES = r"""
\documentclass{article}\usepackage{amsmath,hyperref,graphicx}\newtheorem{thm}{Theorem}
\title{Waves}\author{Ada $\frac{a+1}{b}$ Writer \\ \href{https://example.org/u}{Her place}}
\begin{document}\maketitle
\begin{description}
\item[Speed $\frac{a+1}{b}$] is \href{https://example.org/d}{a ratio}.
\begin{equation}z=1\end{equation}
\begin{itemize}\item nested\end{itemize}
\begin{tabular}{ll}A & 90\end{tabular}
\item with no term.
\end{description}
\begin{thm}[Bound $\frac{a+1}{b}$, \href{https://example.org/t}{source}] Holds.\end{thm}
\begin{thm}\begin{equation}y=2\end{equation}\end{thm}
\begin{enumerate}\item Solve \begin{equation}x=3\end{equation} for $x$.\end{enumerate}
\section{On $\frac{a+1}{b}$}
See\footnote{Note $\frac{a+1}{b}$, \href{https://example.org/n}{here}.} it.
\begin{table}\caption{Rates $\frac{a+1}{b}$, \href{https://example.org/r}{there}}
\begin{tabular}{l}A \\ \href{https://example.org/w}{\includegraphics{f.png}}\end{tabular}\end{table}
\begin{figure}\includegraphics{f.png}
\caption{Plot $\frac{a+1}{b}$, \href{https://example.org/p}{again}}\end{figure}
\end{document}
"""


def test_a_formula_a_link_and_a_block_keep_their_structure_wherever_they_stand():
    project = make_zip({"main.tex": PLACES.strip().encode(), "f.png": png_bytes()})
    blob = envelope.wrap("zip", "places.zip", "main.tex", project)
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    latex = {f.element_id: f.equation.latex for f in result.fixes if f.equation is not None}

    def shown(element) -> str:
        text = element.text or element.caption_marked or latex.get(element.id, "")
        for equation in result.elements:
            text = text.replace(f"\u27e6{equation.id}\u27e7", f"${latex.get(equation.id)}$")
        return f"{element.kind.value}: {text}"

    bar = r"$\frac{a+1}{b}$"
    assert [shown(e) for e in result.elements if e.display != "inline"] == [
        "heading: Waves",
        f"paragraph: Ada {bar} Writer Her place",
        f"paragraph: Speed {bar} is a ratio.",
        "equation: z=1",
        "list_item: nested",
        "table: ",
        "paragraph: with no term.",
        f"paragraph: Theorem 1 (Bound {bar}, source) Holds.",
        "paragraph: Theorem 2",
        "equation: y=2",  # after the title it belongs to
        "list_item: Solve",
        "equation: x=3",  # in the order of the source
        "paragraph: for $x$.",
        f"heading: On {bar}",
        f"paragraph: See (note: Note {bar}, here.) it.",
        "table: ",
        "figure: ",  # the picture of the table's linked cell
        f"figure: Plot {bar}, again",
    ]
    assert result.html.count("<mfrac>") == 7  # the six above and the table's caption
    captions = [e.table.caption if e.table else e.caption for e in result.elements]
    assert sum("a plus 1 over b" in (caption or "") for caption in captions) == 2
    for place in "udtnrpw":
        assert f'href="https://example.org/{place}"' in result.html
    assert "[Uncaptioned image]" not in result.html  # (LaTeXML's words for a linked picture)
    assert re.search(r"<dt[^>]*><strong>Speed <math", result.html)


# ------------------------------------------------------------ classes and packages (WS18.1)


PLAIN = {
    **{c: f"\\documentclass[11pt,a4paper]{{{c}}}" for c in sorted(SUPPORT.classes.plain)},
    **{p: f"\\documentclass{{article}}\\usepackage{{{p}}}" for p in sorted(SUPPORT.packages.plain)},
    # `hyperref` is loaded by `bookmark` alone, as in many preambles.
    "bookmark": "\\documentclass{article}\\usepackage{bookmark}\\bookmarksetup{open,depth=2}"
    "\\hypersetup{colorlinks=true}",
}


@pytest.mark.parametrize("name", ["scrbook", "babel", "bookmark"])
def test_what_is_read_without_a_binding_converts_with_no_error(name):
    """Each class read as an article, and each package read without its binding, stays on
    `SUPPORT`'s `plain` list only while a document of it converts with nothing lost: no error,
    no error node, and no missing file but its own binding."""
    preamble = PLAIN[name]
    text = (
        f"{preamble}\n\\begin{{document}}\\title{{Notes}}\\author{{A. Teacher}}\\maketitle\n"
        "\\section{Waves}Plain text and $a+b$.\n\\begin{itemize}\\item First.\\item Second."
        "\\end{itemize}\n\\begin{equation}E = mc^2\\end{equation}\n\\end{document}\n"
    )
    blob = envelope.wrap("tex", "notes.tex", None, text.encode())
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    report = result.source_report
    assert report is not None
    assert not report.problems and not report.marks and not report.figures
    assert report.log_errors == 0 and report.error_nodes == 0
    assert {p.name for p in report.missing} <= {name}
    assert "Waves" in result.html and "Second." in result.html


def links_of(result: DocumentResult, element_id: str) -> list[tuple[str, str, str | None]]:
    element = next(e for e in result.elements if e.id == element_id)
    return [
        (k.kind, (element.text or "")[k.start : k.end], k.href or k.target_id)
        for k in element.links
    ]


def test_addresses_typed_in_the_text_and_references_by_number_are_linked_like_a_pdfs():
    tex = (
        "\\documentclass{article}\\usepackage{amsmath,hyperref}\n\\begin{document}\n"
        "\\section{Kinematics}\n"
        "Mail a@b.org or see www.example.org and \\href{https://example.org/h}{the page}.\n"
        "See Section 1, Equation (1), Table 1 and Figure 1, and $x=3$ in Table~\\ref{tab:d}.\n"
        "\\begin{equation}v=v_0+at\\end{equation}\n"
        "\\begin{table}\\caption{Data from \\href{https://example.org/t}{the lab}, "
        "see Section~\\ref{sec:next}}"
        "\\label{tab:d}\\begin{tabular}{lc}\\href{https://example.org/c}{A}&\\ref{sec:next}\\\\\\end{tabular}"
        "\\end{table}\n\\begin{figure}\\caption{Setup of Table~\\ref{tab:d}}\\end{figure}\n"
        "\\section{Next}\\label{sec:next}Back to Section 1.\n\\end{document}\n"
    )
    blob = envelope.wrap("tex", "refs.tex", None, tex.encode())
    result = convert_source(blob, settings=get_settings(), client=FakeVisionClient()).result
    by_kind = {e.kind: e.id for e in result.elements if e.display != "inline"}
    heading, body = result.elements[0].id, result.elements[1].id
    equation, table, last = by_kind[Kind.EQUATION], by_kind[Kind.TABLE], result.elements[-1].id
    assert links_of(result, body) == [
        ("typed", "a@b.org", "mailto:a@b.org"),
        ("typed", "www.example.org", "https://www.example.org"),
        ("uri", "the page", "https://example.org/h"),  # the file's own link, as it was
        ("crossref", "Section 1", heading),
        ("crossref", "Equation (1)", equation),
        ("crossref", "Table 1", table),
        ("crossref", "Figure 1", by_kind[Kind.FIGURE]),
        ("internal", "Table 1", table),  # the file's own \ref: exact, widened to its word
    ]
    assert links_of(result, last) == [("crossref", "Section 1", heading)]
    # a table's cells keep the links they hold: an address, and a reference to a heading
    cells = next(e for e in result.elements if e.table).table.cells
    next_heading = next(e.id for e in result.elements if e.text == "Next")
    assert [(c.text[k.start : k.end], k.href or k.target_id) for c in cells for k in c.links] == [
        ("A", "https://example.org/c"),
        ("2", next_heading),
    ]
    assert 'href="https://example.org/c"' in result.html
    # and so do a table's and a figure's captions (`caption_links`, beside the plain `caption`)
    grid = next(e for e in result.elements if e.table).table
    figure = next(e for e in result.elements if e.kind is Kind.FIGURE)
    assert [(grid.caption[k.start : k.end], k.href or k.target_id) for k in grid.caption_links] == [
        ("the lab", "https://example.org/t"),
        ("2", next_heading),
    ]
    assert [(figure.caption[k.start : k.end], k.target_id) for k in figure.caption_links] == [
        ("1", table)
    ]
    assert f'<a href="#{next_heading}">2</a></caption>' in result.html
    assert f'<a href="#{table}">1</a></figcaption>' in result.html
    # a heading and a caption open with their number, as in the PDF: the text names them by it
    assert ">2 Next</h" in result.html
    assert ">Table 1: Data from <a" in result.html and ">Figure 1: Setup of Table" in result.html
    for target in (heading, equation, table):  # every link goes to a place in the file
        assert f'href="#{target}"' in result.html and f'id="{target}"' in result.html
    # the count the job page keeps ("links kept of N in the file") is the file's own: the \href
    # and the \ref, not the typed addresses and the numbers that were guessed
    assert sum(k.kind in ("uri", "internal") for e in result.elements for k in e.links) == 2


def test_bold_italic_and_code_the_source_states_are_runs_and_colour_is_counted():
    result = convert("emphasis")
    paragraph = next(e for e in result.elements if (e.text or "").startswith("Do not"))
    assert [((paragraph.text or "")[r.start : r.end], r.kind) for r in paragraph.runs] == [
        ("not", "strong"),
        ("twice slowly", "emphasis"),
        ("slowly", "strong"),
        ("make test", "code"),
        ("ls -l", "code"),
    ]
    theorem = next(e for e in result.elements if "bounded" in (e.text or ""))
    assert [(theorem.text or "")[r.start : r.end] for r in theorem.runs] == ["sequence"]
    items = [e for e in result.elements if e.kind is Kind.LIST_ITEM]
    assert [(items[0].text or "")[r.start : r.end] for r in items[0].runs] == ["calculator"]
    assert items[1].runs == []  # a block set whole in one style makes no run
    # a run that held the colon a term loses, or the space a paragraph loses, ends with the words
    term = next(e for e in result.elements if (e.text or "").startswith("Mean rate"))
    assert [(term.text or "")[r.start : r.end] for r in term.runs] == ["rate", "an end"]
    table = next(e for e in result.elements if e.table)
    assert [c.text[r.start : r.end] for c in table.table.cells for r in c.runs] == ["closed"]
    assert "<strong>closed</strong> book" in result.html
    # colour is counted, not kept: the notice says how many passages
    assert [(n.code, n.count) for n in result.notices if n.code == "colour_used"] == [
        ("colour_used", 1)
    ]


def test_a_second_conversion_waits_for_the_first_and_gives_up_as_a_timeout(monkeypatch):
    from readablestem.core import sandbox
    from readablestem.source import convert

    monkeypatch.setattr(convert, "GATE_WAIT_S", 0.3)
    # (the holder waits long: other test workers convert under the same lock)
    blob = envelope.wrap("tex", "a.tex", None, fixture("emphasis.tex").encode())
    with sandbox.exclusive(convert.GATE_NAME, 300), pytest.raises(SourceFailed) as raised:
        convert_source(blob, settings=get_settings(), client=FakeVisionClient())
    assert raised.value.code == "timeout"


@pytest.mark.parametrize(
    ("step", "said", "code"),
    [
        ("", "Out of memory in perl:util:safesysmalloc\n", "source_timeout"),
        (
            "",
            "Fatal:recursion:\\a Token \\a expands into itself!\n\tat main.tex; line 3",
            "source_loop",
        ),
        ("", "", "source_failed"),
        ("fork", "", "source_busy"),  # no room to start LaTeXML
    ],
)
def test_a_full_machine_is_the_cause_only_if_latexml_did_not_start(monkeypatch, step, said, code):
    # `busy`: the user's tasks were at the limit at some moment of a run that then failed.
    from readablestem.core import sandbox
    from readablestem.source import latexml

    def failed(project, main, out, databases, **_second_run):
        out.mkdir(exist_ok=True)
        (out / "latexml.out").write_text(said, encoding="utf-8")
        return sandbox.Outcome(1, busy=True, step=step)

    monkeypatch.setattr(latexml, "convert", failed)
    blob = envelope.wrap("tex", "a.tex", None, fixture("emphasis.tex").encode())
    with pytest.raises(SourceFailed) as raised:
        convert_source(blob, settings=get_settings(), client=FakeVisionClient())
    assert raised.value.code == code
    out_of_memory = {"limit": "memory"} if "memory" in said else None
    assert code == "source_loop" or raised.value.detail == out_of_memory
