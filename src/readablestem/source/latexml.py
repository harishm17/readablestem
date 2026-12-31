"""Run LaTeXML (`latexml`, then `latexmlpost`) on a project folder, inside the sandbox.

`convert(src, main, out)` mounts `src` read-only at `/work` and `out` writable at `/out`, runs
`latexml` (TeX to XML) and `latexmlpost` (XML to XHTML with Presentation MathML), and leaves
the page at `out/DOC_PATH` and the logs `out/latexml.log` and `out/post.log`. It returns an
`Outcome` (core/sandbox.py); a refused, timed-out or failed run is reported as such and never
raises for what the document contains. Graphics are not converted here (`--nographicimages`,
`--nopictureimages`, `--nomathimages`): the pipeline's own figure step handles images.

Development: LaTeXML is the distribution's `latexml` package (Dockerfile, `INSTALL_LATEXML`).
Where it is not installed, `READABLESTEM_LATEXML_ROOT` may name a folder holding the unpacked
packages (`dpkg -x`, with a `usr/` folder); it is mounted read-only inside the sandbox and
Perl is pointed at it. Production never sets it.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import time
from collections.abc import Mapping
from pathlib import Path

from readablestem.core import sandbox
from readablestem.source import report

DEV_ROOT_VAR = "READABLESTEM_LATEXML_ROOT"
_DEV_MOUNT = "/opt/latexml-root"

# What a conversion may use: a wall-clock cap well under the web request's patience, CPU time, no
# single file over 50 MB, and two numbers that bound the worst case where there is no cgroup:
# at most 4 tasks (LaTeXML is one, perl, and starts none: `_NO_KPSEWHICH`, `_NO_PWD`; under
# bubblewrap the sandbox's init is another) and
# 512 MB of address space each (measured on the fixtures and a 87 KB equation-heavy document of
# about 29 pages, the page limit: it needs between 256 and 384 MB; 192 MB is enough for the small
# fixtures). So 4 x 512 MB = 2 GB for the whole sandbox, which `ops sandbox-probe` prints as
# `sandbox_total_bound_mb` and checks against `SOURCE_SANDBOX_MAX_TOTAL_MB`.
LIMITS = sandbox.Limits(
    wall_s=120,
    cpu_s=120,
    memory_bytes=512 * 1024 * 1024,
    file_bytes=50_000_000,
    out_bytes=200_000_000,
    pids=4,
    group_memory_bytes=768 * 1024 * 1024,
    landlock_pids=2,
)

# LaTeXML finds a package's own TeX with `kpsewhich`. With TeX Live's base installed (the image's
# `texlive-latex-base`) it then reads raw TeX for a package it has a binding for and tries to run
# expl3 under its own interpreter: `\\usepackage{siunitx}` took 72 s and ended in over 100 errors.
# Without `kpsewhich` it uses its own bindings only, as it does where TeX Live is not installed:
# 2 s and the right answer. So LaTeXML is told to look for a program that does not exist
# (`LaTeXML/Util/Pathname.pm` reads the variable, and starts nothing when it finds none).
_NO_KPSEWHICH = {"LATEXML_KPSEWHICH": "no-kpsewhich"}
# The one other program LaTeXML starts is `/bin/pwd`, once a step, through Perl's `Cwd::cwd`.
# `Cwd::getcwd` asks the kernel for the same. Set before LaTeXML is read; the program itself runs
# as it is. With both, LaTeXML starts no process: under a task limit that counts the web app's own
# threads (docs/security.md, "Landlock backend") Perl waits five seconds for each process it is
# refused, and a page picture drawn meanwhile was enough for that.
_NO_PWD = r"-MCwd();BEGIN{no warnings; *Cwd::cwd=\&Cwd::getcwd}"
_PERL = ["/usr/bin/perl", _NO_PWD]

# The exit code of `bindings/rstem-own-files.sty.ltxml`: a class or style file of the project was
# left out and the job would stop. LaTeXML itself ends with 0, or with 1 when it broke.
_OWN_FILES = 77

DOC_NAME = "doc.xhtml"
XML_NAME = "doc.xml"
# Where `convert` leaves them, relative to its `out` folder.
XML_PATH = f"xml/{XML_NAME}"
DOC_PATH = f"html/{DOC_NAME}"


def ran_out_of_memory(out: Path) -> bool:
    """Whether a program's own words say it ran out of memory. Perl at the address-space limit
    prints `Out of memory in perl:util:safesysmalloc` and exits 1, so the sandbox's `over_memory`
    (the group's resident memory) is not set: measured 2026-11-22 on `\\def\\a{x\\a}\\a`, which
    ends so in 23 s. Only the tail of the program's output is read, and only for this one phrase:
    what it says never reaches a page."""
    for name in ("latexml.out", "post.out"):
        try:
            with (out / name).open("rb") as handle:
                handle.seek(0, 2)
                handle.seek(max(0, handle.tell() - 2048))
                if b"Out of memory" in handle.read():
                    return True
        except OSError:
            continue
    return False


def _list_unread(out: Path, project: Path) -> bool:
    """Whether LaTeXML reported an error in a compiled reference list."""
    return any(p.file.endswith(".bbl") for p in report.parse(out, project=project).problems)


def _crashed(out: Path) -> bool:
    """Whether LaTeXML's own program broke on a file (100 errors are no break: they are named)."""
    said = (out / "latexml.out").read_bytes()
    return any(not e.startswith(b"too_many_errors") for e in said.split(b"\nFatal:")[1:])


def _dev_root() -> Path | None:
    value = os.environ.get(DEV_ROOT_VAR)
    if not value:
        return None
    root = Path(value)
    return root if (root / "usr" / "bin" / "latexml").is_file() else None


def installed() -> bool:
    """Whether LaTeXML can be run here (on PATH, or under the development root)."""
    if _dev_root() is not None:
        return True
    return bool(shutil.which("latexml") and shutil.which("latexmlpost"))


def _program(name: str) -> tuple[list[str], dict[str, str], tuple[tuple[Path, str], ...]]:
    """(argv prefix, extra environment, tool mounts) to run program `name` inside: the image's own
    LaTeXML, or the development root's, which is mounted (bubblewrap) or read in place
    (Landlock; `sandbox.where`)."""
    root = _dev_root()
    if root is None:
        return [*_PERL, f"/usr/bin/{name}"], {}, ()
    inside = sandbox.where(root / "usr", f"{_DEV_MOUNT}/usr")
    perl_dirs = [f"{inside}/share/perl5"]
    arch = root / "usr" / "lib"
    for lib in sorted(arch.glob("*/perl5/*")):
        perl_dirs.append(f"{inside}/lib/{lib.relative_to(arch).as_posix()}")
    env = {"PERL5LIB": ":".join(perl_dirs)}
    return [*_PERL, f"{inside}/bin/{name}"], env, ((root / "usr", f"{_DEV_MOUNT}/usr"),)


def _env(extra: dict[str, str]) -> dict[str, str]:
    # No SOURCE_DATE_EPOCH: LaTeXML takes `\today` from it, and the page must not say 1970.
    fixed = {"HOME": "/tmp", "LANG": "C.UTF-8", "TZ": "UTC"}
    return {**fixed, **_NO_KPSEWHICH, **extra}


COMPAT = Path(__file__).with_name("compat.tex")
_COMPAT_MOUNT = "/opt/compat.tex"
# LaTeXML's own kind of definitions, for what TeX's cannot reach: rows of equations, REVTeX 4.2.
BINDINGS = Path(__file__).with_name("bindings")
_BINDINGS_MOUNT = "/opt/bindings"


def convert(
    src: Path,
    main: str,
    out: Path,
    databases: Mapping[str, bytes] | None = None,
) -> sandbox.Outcome:
    """Convert `src/main` (a path relative to `src`, no `..`): the XML at `out/XML_PATH`, then
    the XHTML at `out/DOC_PATH`.

    Each step writes into a folder of its own and the second reads the first's read-only, so
    what a hostile document writes in the first step cannot stand in for the second's answer.
    Raises `sandbox.SandboxUnavailable` when the sandbox cannot start. The two steps share the
    wall-clock budget.

    `databases`: the `.bib` files left out of `src` for the author's compiled reference list, by
    path. When LaTeXML reports an error in that list (commands of a bibliography package it has
    no code for, a `_` typed in a title), they are put back and the first step runs again, so
    that LaTeXML makes the list itself. That is within the same budget: only while half is left."""
    xml_dir, html_dir = out / "xml", out / "html"
    xml_dir.mkdir(parents=True, exist_ok=True)
    html_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    work = sandbox.where(src, "/work")
    ro = ((src, "/work"),)
    xml_out = sandbox.where(xml_dir, "/out")

    prefix, extra, tools = _program("latexml")
    compat_file = sandbox.where(COMPAT, _COMPAT_MOUNT)
    bindings = sandbox.where(BINDINGS, _BINDINGS_MOUNT)
    ro += ((COMPAT, _COMPAT_MOUNT), (BINDINGS, _BINDINGS_MOUNT))

    def first_step(wall_s: int, own_files: str = "") -> sandbox.Outcome:
        (xml_dir / XML_NAME).unlink(missing_ok=True)
        return sandbox.run(
            [
                *prefix, "--nocomments", f"--path={work}", f"--path={bindings}",
                f"--preload={compat_file}",  # what every source lacks (the file's header)
                f"--preload={bindings}/rstem-equations.sty",
                f"--preload={own_files}{bindings}/rstem-own-files.sty",
                f"--destination={xml_out}/{XML_NAME}", f"--log={xml_out}/latexml.log",
                f"{work}/{main}",
            ],
            ro=ro, tools=tools, rw=((xml_dir, "/out"),), env=_env(extra), cwd=work,
            limits=dataclasses.replace(LIMITS, wall_s=wall_s), log=out / "latexml.out",
        )  # fmt: skip

    def left() -> int:
        return LIMITS.wall_s - int(time.monotonic() - started)

    own_files = ""
    first = first_step(LIMITS.wall_s)
    if first.returncode == _OWN_FILES and left() > 0:
        said = (out / "latexml.out").read_bytes()
        own_files = "[read]"
        first = first_step(left(), own_files)
        if first.returncode == _OWN_FILES or _crashed(out):  # the cause is the file, as before
            (out / "latexml.out").write_bytes(said)
            return sandbox.Outcome(1)
    if databases and 2 * left() >= LIMITS.wall_s and _list_unread(out, src):
        for path, content in databases.items():
            (src / path).write_bytes(content)
        first = first_step(left(), own_files)
    # latexml exits 0 for "no obvious problems" and for warnings; 10 or more means fatal.
    if not first.ok or not (xml_dir / XML_NAME).is_file():
        return first if not first.ok else sandbox.Outcome(1)

    prefix, extra, tools = _program("latexmlpost")
    remaining = max(5, LIMITS.wall_s - int(time.monotonic() - started))
    second_limits = dataclasses.replace(LIMITS, wall_s=remaining)
    html_out = sandbox.where(html_dir, "/out")
    xml_in = sandbox.where(xml_dir, "/xml")
    return sandbox.run(
        [
            *prefix, "--format=xhtml", "--omitdoctype", "--pmml",
            "--nomathimages", "--nographicimages", "--nopictureimages", "--nodefaultresources",
            f"--sourcedirectory={work}",
            f"--destination={html_out}/{DOC_NAME}",
            f"--log={html_out}/post.log", f"{xml_in}/{XML_NAME}",
        ],
        ro=(*ro, (xml_dir, "/xml")), tools=tools, rw=((html_dir, "/out"),), env=_env(extra),
        cwd=html_out, limits=second_limits, log=out / "post.out",
    )  # fmt: skip
