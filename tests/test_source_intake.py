"""What an uploaded `.tex` or `.zip` is before anything runs (`readablestem.source.intake`,
`source.lint`, `source.envelope`): the kind, the main file, the lint, the page estimate."""

from __future__ import annotations

import pytest

from readablestem.source import envelope, intake, lint
from source_support import make_zip, png_bytes

ARTICLE = "\\documentclass{article}\n\\begin{document}\nHello $x$.\n\\end{document}\n"


def refusal(filename: str, data: bytes, **kwargs) -> str:
    with pytest.raises(intake.SourceRefused) as raised:
        intake.inspect(filename, data, **kwargs)
    return raised.value.code


def test_kind_follows_the_name_and_the_bytes():
    assert intake.kind_of("a.tex", b"x") == "tex"
    assert intake.kind_of("A.TEX", b"x") == "tex"
    assert intake.kind_of("a.tex", b"%PDF-1.5") is None
    assert intake.kind_of("a.zip", make_zip({"a.tex": "x"})) == "zip"
    assert intake.kind_of("a.zip", b"not a zip") is None
    assert intake.kind_of("a.docx", make_zip({"a.tex": "x"})) is None  # Office files go their way
    assert intake.kind_of("a.pdf", b"%PDF-1.7") is None


def test_a_zip_finds_the_main_file_that_nothing_includes():
    data = make_zip(
        {
            "paper.tex": ARTICLE + "\\input{chapters/one}",
            "chapters/one.tex": "\\section{One}",
            "fig.png": png_bytes(),
        }
    )
    info = intake.inspect("p.zip", data)
    assert info.main == "paper.tex" and info.files == 2


@pytest.mark.parametrize(
    ("body", "taken"),
    [
        ("\\includegraphics{pics/plot}", True),  # plot.svg has its plot.png beside it
        ("\\includegraphics{pics/old}", False),  # only old.eps has that name
        ("\\InputIfFileExists{part.inc}{}{}", False),
        ("\\newcommand{\\code}[1]{\\lstinputlisting{#1.py}}\\code{a}", False),
        ("% \\lstinputlisting{run.py}", True),
    ],
)
def test_a_whole_project_folder_is_taken_unless_its_source_reads_a_file_left_out(body, taken):
    rest = ["LICENSE", ".gitignore", "Makefile", "run.py", "part.inc", "pics/old.eps"]
    files: dict[str, bytes | str] = dict.fromkeys([*rest, "pics/plot.svg"], "x")
    data = make_zip({"main.tex": ARTICLE + body, "pics/plot.png": png_bytes(), **files})
    if taken:
        assert intake.inspect("p.zip", data).files == 1
    else:
        assert refusal("p.zip", data) == "source_unsupported_file"


def test_no_document_is_no_main_file():
    assert refusal("p.zip", make_zip({"a.tex": "\\section{x}"})) == "source_no_main"
    assert refusal("a.tex", b"") == "source_no_main"
    assert refusal("a.tex", b"\x00\x01binary") == "source_no_main"
    commented = "% \\documentclass{article}\n% \\begin{document}\n"
    assert refusal("a.tex", commented.encode()) == "source_no_main"


@pytest.mark.parametrize(
    ("preamble", "code"),
    [
        ("\\documentclass[aspectratio=169]{beamer}", "source_beamer"),
        ("\\documentclass[addpoints]{exam}", "source_unsupported_class"),
        (
            "\\documentclass{article}\n\\usepackage[autostyle]{csquotes}",
            "source_unsupported_package",
        ),
    ],
    ids=["beamer", "exam", "csquotes"],
)
def test_a_source_this_tool_does_not_read_yet_is_refused(preamble, code):
    source = f"{preamble}\n\\begin{{document}}\\end{{document}}"
    assert refusal("a.tex", source.encode()) == code
    assert refusal("a.zip", make_zip({"main.tex": source})) == code
    # A class read as an article, one on no list, and a package named only in a comment go on
    # to LaTeXML (whose report stops them if errors follow).
    for other in (
        "\\documentclass{scrartcl}",
        "\\documentclass{tufte-handout}\n%\\usepackage{csquotes}",
    ):
        assert intake.inspect("a.tex", f"{other}\n\\begin{{document}}\\end{{document}}".encode())


@pytest.mark.parametrize(
    ("snippet", "code"),
    [
        ("\\immediate\\write18{id}", "source_unsafe"),
        ("\\openout3=/tmp/x", "source_unsafe"),
        ("\\input{|ls}", "source_unsafe"),
        ("\\directlua{os.execute('id')}", "source_unsafe"),
        ("\\input{/etc/passwd}", "source_unsafe"),
        ("\\input{https://example.org/x}", "source_unsafe"),
        ("\\usepackage{shellesc}", "source_unsafe"),
    ],
)
def test_the_lint_refuses_the_plain_forms(snippet, code):
    source = f"\\documentclass{{article}}\n\\begin{{document}}{snippet}\\end{{document}}"
    assert refusal("a.tex", source.encode()) == code
    assert refusal("p.zip", make_zip({"main.tex": source})) == code


def test_the_lint_reads_every_text_file_of_a_zip_that_is_read():
    data = make_zip({"main.tex": ARTICLE, "chapter.tex": "\\immediate\\write18{id}"})
    assert refusal("p.zip", data) == "source_unsafe"
    # A journal's class holds `\openout` as it comes: the upload is not refused for it (the
    # conversion leaves the file out and reads the document with LaTeXML's binding), unless a
    # file names it in an input command.
    own = {"elsarticle.cls": "\\newwrite\\w\\immediate\\openout\\w=\\jobname.spl"}
    use = ARTICLE.replace("{article}", "{elsarticle}")
    assert intake.inspect("p.zip", make_zip({"main.tex": use, **own})).main == "main.tex"
    named = use.replace("\\begin{document}", "\\input{elsarticle.cls}\n\\begin{document}")
    assert refusal("p.zip", make_zip({"main.tex": named, **own})) == "source_unsafe"


@pytest.mark.parametrize(
    "snippet",
    [
        "% \\write18{commented out}",
        "100\\% sure \\input{chapter}",
        "\\bibliography{/Users/me/papers/refs}",  # the author's own machine: the .bbl is read
    ],
)
def test_ordinary_documents_pass_the_lint(snippet):
    assert lint.problem(snippet) is None


def test_the_envelope_round_trips_and_refuses_anything_else():
    blob = envelope.wrap("zip", "Ünï.zip", "main.tex", b"PK\x03\x04data\nmore")
    assert envelope.is_envelope(blob) and not envelope.is_envelope(b"%PDF-1.7")
    assert envelope.unwrap(blob) == ("zip", "main.tex", b"PK\x03\x04data\nmore")
    assert envelope.unwrap(envelope.wrap("tex", "a.tex", None, b"x"))[1] is None
    for bad in (
        b"%PDF-1.7",
        envelope.MAGIC + b"{not json}\nx",
        envelope.MAGIC + b'{"kind":"exe"}\n',
    ):
        with pytest.raises(envelope.EnvelopeError):
            envelope.unwrap(bad)
