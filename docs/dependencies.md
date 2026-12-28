# Dependencies

Written by `scripts/dependency_record.py --write`; do not edit it by hand. A
Python package's license comes from the package's own metadata, and the rest from
`data/dependency_facts.toml`. Versions are in `uv.lock` and the `Dockerfile`. The
test suite fails when this file is out of date, when a locked package has no row,
when a license is neither on the allowed list nor accepted below, when a package
that reads a stranger's bytes names no limits or no hostile-input tests, and when the
`Dockerfile` installs something with neither a version nor a stated rule.

Allowed licenses: 0BSD, Apache-2.0, BSD, BSD-2-Clause, BSD-3-Clause, CC0-1.0, ISC, MIT, MIT-0, MIT-CMU, OFL-1.1, PSF-2.0, Unlicense, Zlib. A program that is only ever run as a child process
and never linked may carry another license.

## What reads a stranger's bytes

| Dependency | Reads | Runs in | Hostile-input tests |
|---|---|---|---|
| `anthropic` | a model's reply | the worker, under the spend guard; a reply is parsed by our own validators before it is used | `tests/test_steps_validate.py` |
| `defusedxml` | XML made from an upload (LaTeXML's output) and MathML a model returned | the worker and the conversion child; entity expansion and external entities are refused by the library | `tests/test_steps_validate.py`, `tests/test_source_escapes.py` |
| `fastapi` | every request | the web process | `tests/test_audit_fuzz.py` |
| `latex2mathml` | LaTeX a model returned | the worker, after the LaTeX allowlist and its limit of 2,000 characters | `tests/test_steps_validate.py` |
| `onnxruntime` | page pictures of an upload, as arrays; the model files are ours, checked by SHA-256 | the conversion child, under its memory and time limits | `tests/test_audit_uploads.py` |
| `openai` | a model's reply | the worker, under the spend guard; a reply is parsed by our own validators before it is used | `tests/test_steps_validate.py` |
| `pillow` | pictures inside an upload | the conversion child; the pixel count of a picture is bounded before it is decoded | `tests/test_audit_uploads.py` |
| `py3langid` | text of an upload | the worker; it reads plain text only | `tests/test_text_language.py` |
| `pymupdf` | every uploaded PDF | the conversion child: a separate process with memory, time and file-size limits, so a file that crashes, hangs or balloons the parser costs that child and nothing else; the probe bounds the annotations a page lists (`core/structure_bound.py`), and the upload moves the structure tree off the catalog so MuPDF never runs a page of a file that has one (`core/structure_move.py`). `pipeline/page_links.py` calls `Page.first_link`, `pymupdf.Link(raw)` and `utils.getLinkDict`, which PyMuPDF does not document as API, and `glyph_boxes.read_text` MuPDF's walk over a text page's blocks and their boxes: they are those of 1.28.2, the pin, and are checked again when it moves | `tests/test_audit_uploads.py`, `tests/workflows/test_wf49_hostile_input.py` |
| `pymupdf-layout` | pages of an uploaded PDF | the conversion child, behind the probe that guards the table step and a second child that makes the detector's own text reading first (`access.hunt_failures`) | `tests/test_audit_uploads.py`, `tests/test_tables_fuzz.py` |
| `python-multipart` | the body of every upload request | the web process, behind the size limits that hold before anything is parsed | `tests/test_audit_uploads.py`, `tests/test_audit_fuzz.py` |
| `latexml` (Debian package) | every uploaded LaTeX project | bubblewrap with no network, a read-only system and prlimit limits (core/sandbox.py); ImageMagick's policy allows PNG, JPEG and GIF only | `tests/test_source_escapes.py`, `tests/test_sandbox.py`, `tests/test_archive_intake.py`, `tests/workflows/test_wf49_hostile_input.py` |
| `libreoffice-impress-nogui` (Debian package) | every uploaded PowerPoint file | a child process with memory, time and output limits and its own empty profile | `tests/test_office_convert.py` |
| `libreoffice-writer-nogui` (Debian package) | every uploaded Word file | a child process with memory, time and output limits and its own empty profile | `tests/test_office_convert.py` |
| `pandoc` (Debian package) | HTML this app wrote; and, for a Word upload, a working copy of the file that source/docx_package.py rebuilt (its parts are limited, its relationships filtered, its pictures replaced, hidden text taken out) | a child process with a time limit; for an upload, the sandbox (core/sandbox.py: no network, a read-only system, pandoc --sandbox) under the lock the LaTeXML conversion takes | `tests/test_export_docx.py`, `tests/test_sandbox_steps.py`, `tests/test_office_convert.py`, `tests/workflows/test_wf49_hostile_input.py` |

## Licenses outside the allowed list

| Package | License | Why it is accepted |
|---|---|---|
| `certifi` | MPL-2.0 | a file of root certificates, used unmodified; MPL-2.0 asks only that changes to its own files be published |
| `pgserver` | not stated | its metadata states no license; a development tool only (an embedded PostgreSQL for local tests), never in the image and never distributed with this project |
| `psycopg` | LGPL-3.0-only | used unmodified as a library installed from the index; LGPL-3.0 lets anyone replace it with another build (THIRD_PARTY_NOTICES.md) |
| `psycopg-binary` | LGPL-3.0-only | the prebuilt psycopg, under the same terms and used the same way |
| `pymupdf` | Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License | ADR 0003 (docs/decisions/0003-pdf-library-agpl.md): used under AGPL-3.0; the hosted app offers its complete source through the link in every page footer |
| `pymupdf-layout` | Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License | ADR 0003 and its amendment of 2026-10-09: the same terms as PyMuPDF, for table proposals only |

## Python packages (`uv.lock`)

80 packages. "Where" is the first of: the image, the development tools,
the browser checks.

| Package | License, as the package states it | Where | Why it is here |
|---|---|---|---|
| `alembic` | MIT | image | database migrations (migrations/) |
| `annotated-doc` | MIT | image | needed by another package |
| `annotated-types` | MIT | image | needed by another package |
| `anthropic` | Apache-2.0 | image | the client for the Claude models (models/anthropic_client.py) |
| `anyio` | MIT | image | needed by another package |
| `authlib` | BSD-3-Clause | image | sign-in with an identity provider (web/auth.py) |
| `certifi` | MPL-2.0 | image | needed by another package |
| `cffi` | MIT-0 | image | needed by another package |
| `click` | BSD-3-Clause | image | needed by another package |
| `colorama` | BSD License | development | needed by another package |
| `cryptography` | Apache-2.0 OR BSD-3-Clause | image | needed by another package |
| `defusedxml` | PSFL | image | every XML parse of the app: MathML, LaTeXML's output, export checks |
| `docstring-parser` | MIT | image | needed by another package |
| `execnet` | MIT | development | needed by another package |
| `fastapi` | MIT | image | the web app's routes |
| `fasteners` | Apache-2.0 | development | needed by another package |
| `flatbuffers` | Apache 2.0 | image | needed by another package |
| `greenlet` | MIT AND PSF-2.0 | browser checks | needed by another package |
| `h11` | MIT | image | needed by another package |
| `httpcore` | BSD-3-Clause | image | needed by another package |
| `httpcore2` | BSD-3-Clause | image | needed by another package |
| `httptools` | MIT | image | needed by another package |
| `httpx` | BSD-3-Clause | image | outgoing HTTP: model transports, the table model download at build, corpus fetchers of the eval tools |
| `httpx2` | BSD-3-Clause | image | needed by another package |
| `httpx2-jsfetch` | BSD-3-Clause | image | needed by another package |
| `idna` | BSD-3-Clause | image | needed by another package |
| `iniconfig` | MIT | development | needed by another package |
| `itsdangerous` | BSD License | image | signed session cookies and tokens (web/app.py) |
| `jinja2` | BSD License | image | the site's templates; autoescape is on |
| `jiter` | MIT | image | needed by another package |
| `joserfc` | BSD-3-Clause | image | needed by another package |
| `latex2mathml` | MIT | image | LaTeX to MathML for equations (pipeline/validate.py) |
| `lxml` | BSD-3-Clause | development | needed by another package |
| `mako` | MIT | image | needed by another package |
| `markupsafe` | BSD-3-Clause | image | escaping of text placed into HTML |
| `networkx` | BSD-3-Clause | image | needed by another package |
| `numpy` | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | image | image arrays for the table models; required by py3langid |
| `onnxruntime` | MIT License | image | runs the layout models and SLANet-plus on the CPU |
| `openai` | Apache-2.0 | image | the client for OpenAI models (models/openai_client.py) |
| `opentelemetry-api` | Apache-2.0 | image | needed by another package |
| `packaging` | Apache-2.0 OR BSD-2-Clause | image | needed by another package |
| `pgserver` | not stated | development | an embedded PostgreSQL for local tests |
| `pillow` | MIT-CMU | image | page and figure pictures: decode, crop, encode |
| `platformdirs` | MIT | development | needed by another package |
| `playwright` | Apache-2.0 | browser checks | headless Chromium for the axe scans, the browser tests and equation rendering in the evals |
| `pluggy` | MIT | development | needed by another package |
| `protobuf` | 3-Clause BSD License | image | needed by another package |
| `psutil` | BSD-3-Clause | development | needed by another package |
| `psycopg` | LGPL-3.0-only | image | the PostgreSQL driver of the hosted app |
| `psycopg-binary` | LGPL-3.0-only | image | needed by another package |
| `py3langid` | BSD-3-Clause | image | the language of a document and of passages in another language (pipeline/language.py) |
| `pycparser` | BSD-3-Clause | image | needed by another package |
| `pydantic` | MIT | image | the data model of results and of model replies |
| `pydantic-core` | MIT | image | needed by another package |
| `pydantic-settings` | MIT | image | settings from the environment |
| `pygments` | BSD-2-Clause | development | needed by another package |
| `pymupdf` | Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License | image | reads PDFs: text, pictures, structure; renders pages |
| `pymupdf-layout` | Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License | image | table proposals only (pipeline/tables.py); ruled out for reading order and as a witness |
| `pytest` | MIT | development | the test runner |
| `pytest-timeout` | MIT | development | a time limit for each test |
| `pytest-xdist` | MIT | development | runs tests in parallel |
| `python-docx` | MIT | development | the tests open the Word export with it; never in the image |
| `python-dotenv` | BSD-3-Clause | image | needed by another package |
| `python-multipart` | Apache-2.0 | image | parses upload forms for the web app |
| `pyyaml` | MIT | image | needed by another package |
| `ruff` | MIT | development | the linter and formatter |
| `sniffio` | MIT OR Apache-2.0 | image | needed by another package |
| `sqlalchemy` | MIT | image | the database layer |
| `starlette` | BSD-3-Clause | image | needed by another package |
| `structlog` | MIT OR Apache-2.0 | image | structured logs with content-free fields |
| `truststore` | MIT | image | needed by another package |
| `ty` | MIT License | development | the type checker |
| `typing-extensions` | PSF-2.0 | image | needed by another package |
| `typing-inspection` | MIT | image | needed by another package |
| `tzdata` | Apache-2.0 | image | needed by another package |
| `uvicorn` | BSD-3-Clause | image | the web server |
| `uvloop` | MIT License | image | needed by another package |
| `vulture` | MIT License | development | finds functions and classes nothing calls (scripts/dead_code.py) |
| `watchfiles` | MIT | image | needed by another package |
| `websockets` | BSD-3-Clause | image | needed by another package |

## What the `Dockerfile` installs

| Dependency | Kind | Version | License | Installed | Why it is here |
|---|---|---|---|---|---|
| `bubblewrap` | Debian package | not fixed: Debian's security updates for trixie: this is the sandbox itself, and a fixed version would hold a security fix back; the build prints what was installed | LGPL-2.0-or-later; only ever run as a child process | INSTALL_LATEXML=true | the sandbox LaTeXML and TeX run in |
| `fonts-crosextra-caladea` | Debian package | not fixed: Debian trixie; a font file, with no code that runs | Apache-2.0 | INSTALL_LIBREOFFICE=true | a font with the metrics of Cambria |
| `fonts-crosextra-carlito` | Debian package | not fixed: Debian trixie; a font file, with no code that runs | OFL-1.1 | INSTALL_LIBREOFFICE=true | a font with the metrics of Calibri, so Word files keep their line breaks |
| `fonts-liberation2` | Debian package | not fixed: Debian trixie; a font file, with no code that runs | OFL-1.1 | INSTALL_LIBREOFFICE=true | fonts with the metrics of Arial, Times New Roman and Courier New |
| `latexml` | Debian package | fixed in the `Dockerfile` | public domain (a work of NIST); TeX Live's base is LPPL-1.3c and other free licenses; ImageMagick's own license; only ever run as a child process | INSTALL_LATEXML=true | converts uploaded LaTeX source to XML and HTML (source/latexml.py); pulls in TeX Live's base, ImageMagick and Perl |
| `libreoffice-impress-nogui` | Debian package | not fixed: Debian's security updates for trixie, as for Writer | MPL-2.0 and others; only ever run as a child process | INSTALL_LIBREOFFICE=true | PowerPoint uploads to a tagged PDF, the same way |
| `libreoffice-writer-nogui` | Debian package | not fixed: Debian's security updates for trixie: LibreOffice reads strangers' files and gets security fixes often, so a fixed version would be out of date within weeks | MPL-2.0 and others; only ever run as a child process | INSTALL_LIBREOFFICE=true | Word uploads to a tagged PDF, headless, in a limited child (web/office_convert.py) |
| `pandoc` | Debian package | fixed in the `Dockerfile` | GPL-2.0-or-later; only ever run as a child process | always | writes the Word download from the finished HTML (pipeline/export_docx.py); reads an uploaded Word file into a tree (source/pandoc.py, source/docx_reader.py) when FEATURE_WORD_SOURCE is on |
| `tini` | Debian package | not fixed: Debian's security updates for trixie; the build prints its version | MIT | always | pid 1 of the container: forwards signals and reaps what a killed sandbox leaves behind |
| `util-linux` | Debian package | not fixed: Debian's security updates for trixie; part of the base system | GPL-2.0-or-later and others; only ever run as a child process | INSTALL_LATEXML=true | prlimit, which sets the limits of a sandboxed child |
| `ghcr.io/astral-sh/uv` | base image | fixed in the `Dockerfile` | Apache-2.0 OR MIT | always | the installer of the build stage; not in the runtime image |
| `python` | base image | fixed in the `Dockerfile` | PSF-2.0 (CPython); Debian's packages under their own free licenses | always | the base image of every stage: Debian trixie (slim) with CPython 3.12 |
