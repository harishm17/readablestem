# ADR 0008: LaTeX source uploads, converted by LaTeXML in a sandbox

| Field | Value |
|---|---|
| Status | **Accepted 2026-11-03** as "build it, sandboxed": the switch is `FEATURE_LATEX_SOURCE`, off by default in code; the sandbox probe had to pass on the deployed image before it was turned on, and **it is on in production since 2026-11-04 13:53 UTC** (see the update at the end) |
| Date | 2026-11-03 |
| Decider | Harish |
| Revisits | the rule that MathML is always rebuilt by this tool and never pasted in (`web/mathml.py`, docs/output.md), for one source of MathML |

## Context

An instructor who writes their materials in LaTeX has the exact equations already. Compiling to a
PDF and reading the equations back from the picture of it (the PDF path) throws that away and
then has to guess it again. LaTeXML (NIST) reads the source and writes the document as XML with
Presentation MathML, the same macros expanded the way the author's own TeX would.

The cost is that a `.tex` file is a program. TeX can read any file the process can read, write
files, start programs (`\write18`), loop for ever and use all memory, and `\catcode` lets a file
build any command from characters, so no scan of the text proves a file harmless. The web service
holds the model API keys and the database address in its environment, in the same container.

## Decision

1. **Accept LaTeX source** (a `.tex` file, or a zip of a project) when `FEATURE_LATEX_SOURCE` is
   on, and convert it with LaTeXML into the document model a PDF becomes, so review, the
   record, the file and every export are the ones a PDF job has.
2. **Run it sandboxed, and only sandboxed.** LaTeXML runs under bubblewrap (`core/sandbox.py`): a
   minimal read-only root with no application and no `/home`, the project read-only, a writable
   output folder of its own per step, no network, a new pid namespace, an empty environment,
   `prlimit` caps on memory, CPU time and file size, a wall-clock limit and an output-bytes
   limit. If the sandbox cannot start there is no unsandboxed run: the job fails with "upload
   the PDF instead". A lint (`source/lint.py`) and the zip rules (`web/archive_intake.py`) refuse
   the plain forms earlier, as defence in depth, and are never the guarantee.
3. **Prove it on the deployed image.** `readablestem ops sandbox-probe` checks the sandbox on the
   machine it runs on (docs/operations.md). If it does not print PASS on Railway, the switch
   stays off; the alternative is a separate service with no secrets, which this ADR does not
   build.
4. **Accept LaTeXML's sanitised MathML.** For a source job only, an equation's MathML is
   LaTeXML's own, passed through the existing allowlist sanitiser (`web/mathml.py`), and its LaTeX
   is the source's own (`alttext`). It is an exception to "MathML is rebuilt, never pasted"
   because it is compiled from the author's source, not guessed from a picture. An equation
   LaTeXML could not read (`ltx_ERROR`, an unknown macro) is a required decision showing the TeX,
   with this tool's own LaTeX conversion as the proposal when that works.
5. **Figures use the ordinary figure step** with the project's own picture (PNG, JPEG, GIF, or
   the first page of a PDF). A figure LaTeXML could not draw (TikZ in the shipped image) is a
   required decision with no picture. EPS and SVG are refused in this release.
6. **Quota:** one page per 3,000 characters of TeX (comments removed) or per figure, whichever
   is larger, counted at upload as an estimate.
7. **Beamer** has its own switch (`FEATURE_BEAMER_SOURCE`, off) and is refused with "upload the
   compiled PDF" without it. The spike (frames become sections with their titles as headings,
   fewer than 5 percent of frames with an unknown command) passed on five decks written for it,
   with a small file of definitions for what LaTeXML's Beamer binding lacks; it has not been run
   on real decks, which is the reason for the separate switch. Overlay steps follow the PDF
   path's slide-deck rule: the last step, plus any step that shows something the last does not.

## Consequences

- The image grows by about 270 MB (`INSTALL_LATEXML`, docs/deploy-railway.md).
- `kpsewhich` is hidden from LaTeXML (`LATEXML_KPSEWHICH` names no program): with TeX Live's base installed,
  LaTeXML otherwise reads raw TeX for packages and failed slowly on `siunitx`. It uses its own bindings and those
  of `source/bindings/`, which are for packages it has no code for.
- A binding in `source/bindings/` holds the commands of a package that most authors use, and keeps the words, titles,
  numbers and order of the PDF, not the look. It reports its package as not read (`missing_file`), so a command of
  the package that it does not name stops the project as before.
- LaTeXML 0.8.8 in Debian trixie has no `mhchem` binding and, without TeX Live's pictures
  packages, no TikZ. A `tikzpicture` or `tikzcd` is a figure with no picture, which a person describes. One in a formula,
  a `\tikz` in a line, and one that holds a label, a list or a paragraph box or changes a counter stop the
  project. The project's own `.sty` and `.cls` files were not read; since the update of 2026-12-30 below they are,
  when the document needs one.
- A source job has no pages to show beside its decisions, so its review was the list view
  (`/jobs/{id}/review/list`). Since 2026-12-29 the review screen shows such a job without the page beside it.
- Every refusal and failure is a content-free code with a plain message that says what to do.

## Update 2026-11-04

Status: accepted, and in use since 2026-11-04 13:53 UTC: `FEATURE_LATEX_SOURCE` is on in production,
because decision 3's condition is now met (the start-up sandbox probe passes on Railway). `FEATURE_BEAMER_SOURCE`
stays off until real decks have been tried. Bubblewrap cannot start
on Railway. Since this record a second sandbox backend
was added, Landlock with a seccomp filter (`core/landlock_exec.py`, `core/sandbox.py`;
docs/security.md, "Landlock backend"), which the sandbox uses where bubblewrap cannot start; the
probe reports which of its steps fails (`landlock_step`, `landlock_errno`, `can_<call>` on
`/admin/health`). A switch takes effect only while the probe on the deployed image passes, and the sentence in
decision 2 that the sandbox is bubblewrap should be read as "bubblewrap or Landlock". The alternative
named in decision 3 (a separate service with no secrets) is still not built.

## Update 2026-12-22

Decision 7 no longer holds: reading Beamer source and its switch were removed. No real deck was
ever converted with it, and a deck's PDF already converts. Beamer source is always refused with
"upload the compiled PDF".

## Update 2026-12-30

The class and style files of the project itself are read, as TeX and in the same sandbox, when the document would stop
without them (`source/bindings/rstem-own-files.sty.ltxml`). The first run is the one there always was, and the stop
rule (`source.report.stop`) reads it as before, so a document that converts without these files never gets to a second
run. Only when the job would stop, and LaTeXML left out a file of the project, does it run again with those files, in
the time that is left of the same limit and at most twice the first run's time plus 20 seconds. A stop those files
cannot undo (out of time or memory, a file that is not in the upload) gets no second run. If that run does not get to
its end, the job stops with the cause the first one found. Reading the files always is worse: one project of the 162
tried converts only without its file. Ending the first run early, at an error that would stop the job, needs a second
list of such errors, and that list was wrong in two cases a review found.

- A file that fails the scan (`source/lint.py`) is still left out. The rest gives a document nothing it could not do
  before: `\input{own.sty}` was always read.
- A document that uses a `\maketitle` made by the project still stops. LaTeXML keeps its own, so what only the
  project's prints was missing from the page, and nothing said so (the affiliations or the title on 5 of 8 pages).
  The same holds for the other commands and environments LaTeXML keeps when a file defines them again (`\section`,
  `\author`, `\footnote`, `abstract`, `quote`), but not for a heading that only sets its spaces and LaTeX's own fonts.
  Not caught: words in `\@seccntformat`, `\@title` set without `\title`, `\thanks`, `\item`, the hooks of `titling`,
  a `\@maketitle` changed by `\patchcmd`, and an environment LaTeXML knows that a class makes with `\newenvironment`
  or changes with `\let` or in `\AtBeginDocument`; nor `\providecommand`, in a class of its own, of a command LaTeXML
  keeps, and `\newcommand{\chaptername}` in a class made from `article`.
  In the projects looked at they change the layout, and a stop for them would end pages that lack nothing.
- A file that a style file of the project reads with `\input` and that is not in the upload is not named. Most such
  files belong to TeX itself and print nothing (`leqno.clo`, `glyphtounicode`).
- A project class made from `beamer` is still refused.
