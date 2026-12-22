# Third-party notices

## Which license covers which files

`LICENSE` is the plain MIT text. It covers the project's own work, with the exceptions in
this table. This is a plain statement of scope, not legal advice.

| Files | License | Where to read it |
|---|---|---|
| The code, tests, documentation, `deploy/`, `migrations/` and everything not listed below | MIT | `LICENSE` |
| `data/authored/` (documents written for this project: LaTeX and Word sources, their PDFs, gold labels) | MIT | `data/authored/README.md` |
| `data/dev-v2/dev/authored/` and `data/dev-v2/authored/` (the extended development set's documents written for this project: sources, PDFs, gold, the builder), the set's `selection.json`, `README.md`, `SEAL.json`, `summary.md` | MIT | `data/dev-v2/README.md` |
| `data/dev-v2/dev/openstax/`, the OpenStax part of `data/dev-v2/check.sealed.tar.gz` (gold for OpenStax sections and key-terms pages: equations, headings, tables, figure captions and alt text, glossary entries, prose sub- and superscripts, with class labels added) | CC BY 4.0 (OpenStax); the books are live CC BY editions or retired first editions, which are CC BY 4.0 | `data/dev-v2/ATTRIBUTION.md` |
| `data/eval/*.json` (the project's own eval reports: metrics, cost and dataset hashes) | MIT | The reports name OpenStax items by id only |
| `data/openstax-licenses.csv` (a table of each OpenStax book's license, read from OpenStax's public interfaces) | MIT | `docs/decisions/0001-scope.md` |
| `data/gold/` (equations, figure alt text and captions, tables and headings extracted from OpenStax web books) | CC BY 4.0 (OpenStax) | `data/gold/ATTRIBUTION.md`, `data/gold/tables/ATTRIBUTION.md` |
| The precomputed demo page: `src/readablestem/web/demo/{index.html,report.json,source.pdf}` (OpenStax *Physics* 2.3, converted). The app also copies its stored result and source PDF into a signed-in person's list as the sample document (`web/sample.py`), with the attribution on that page | CC BY 4.0 (OpenStax) | Attribution is inside `index.html` and on the sample document's page |
| Test fixtures made from OpenStax content: `tests/fixtures/assemble/golden/demo.html`, `tests/fixtures/assemble/golden/stored_demo_0_2_0.html`, `tests/fixtures/stored/demo-report-0.2.0.json`, `tests/fixtures/sample_latex_predictions.jsonl` (LaTeX of OpenStax equations), `tests/fixtures/tables/table_bench_excerpt.json` (cell text from OpenStax tables) | CC BY 4.0 (OpenStax) | `data/gold/ATTRIBUTION.md` |
| `tests/workflows/corpus/selfmade/`, `tests/workflows/builders/` and the gold for them under `tests/workflows/corpus/gold/` (test documents made for this project, with their sources) | MIT | `tests/workflows/corpus/README.md` |
| `tests/workflows/corpus/public/` (ten pages each of OpenStax *Chemistry*, first edition, and *College Physics*, first edition, unchanged) | CC BY 4.0 (OpenStax); both are retired first editions | `tests/workflows/corpus/README.md` |
| The gold under `tests/workflows/corpus/gold/` for files of MIT OpenCourseWare (CC BY-NC-SA 4.0), arXiv (CC BY 4.0), Wikimedia Commons and OpenStax: block order, roles, character ranges and hashes, with no text of the works beyond 390 characters of chart labels and symbols. The files themselves are fetched by the tests and are not in this repository | MIT for the labels; each work keeps its own license, listed in `tests/workflows/corpus/corpus.json` | `docs/eval.md`, "The test corpus" |
| `proof/bundles/` (recorded proof runs: the printed OpenStax sections as PDFs, a copy of the answer key, model answers, the HTML and Markdown that other systems wrote for those sections) | CC BY 4.0 (OpenStax) for everything derived from OpenStax text and figures, with the attribution in each PDF and in `gold/ATTRIBUTION.md`; the run metadata (`bundle.json`, counts, times, costs) is MIT. The held-out set uses retired first editions, which OpenStax licensed CC BY 4.0 | `proof/bundles/*/gold/ATTRIBUTION.md`, `docs/proof.md` |
| `proof/interim/heldout-2026-10/` (the printed held-out OpenStax sections and what the open parsers wrote for them) | CC BY 4.0 (OpenStax) for everything derived from OpenStax text and figures, attribution in each PDF; the retired first editions are CC BY 4.0 | `docs/proof.md` |
| `proof/PREREGISTRATION*.md`, `proof/PARSERS-PLAN.md`, `proof/DECISION-*.md`, `proof/PREREG*.sha256`, `proof/REGISTERED.md`, `proof/sets/` | MIT | |
| `proof/selection/` (the selection code, its inputs and outputs, and the license table; the section lists and counts are OpenStax metadata) | MIT for the code and logs; CC BY 4.0 (OpenStax) for what is read from OpenStax | `proof/REGISTERED.md` |
| Vendored files under `src/readablestem/pipeline/vendor/` and `src/readablestem/web/static/vendor/` | Their own (table below) | The license files beside them |
| The English word list `src/readablestem/pipeline/data/words-en.txt.gz` (63,849 lower-case words) | SCOWL's permissive notice (Kevin Atkinson; the Moby parts are public domain) | `src/readablestem/pipeline/data/README.md` (source, filter, SHA-256 and the full notice) |
| The outline glyph table `src/readablestem/pipeline/data/outline-glyphs/` (`outline-glyphs.json.gz`, the class audit `classes.txt`, `faces.json`): the glyph outlines of the 55 faces of the MathJax 1.1.1 font archive (the STIX fonts, Copyright 2001-2011 the STI Pub Companies; Copyright 2013 The MathJax Consortium), regrouped into classes as data. A Modified Version of the fonts' outlines | SIL Open Font License 1.1 only (the fonts' own text says its license is based on it). The package's license is `MIT AND OFL-1.1` | The folder's `OFL.txt`, `NOTICE-copyright.txt`, `NOTICE-user-license.txt` and `README.md` (source, SHA-256 of each face, rebuild). The fonts' reserved names are used in no file, face or label name of the table |
| The glyph-name table `src/readablestem/pipeline/data/glyph-names.tsv` (140 names), a changed extract of `glyphtounicode-cmex.tex` (latex-lab, the LaTeX Project; Copyright 2008 Han The Thanh, 2014 Peter Selinger, 2018 Ross Moore) with twelve rows added or replaced by hand | LPPL-1.3c (the notice and the changes are in the file's first lines) | `src/readablestem/pipeline/data/README.md` (source, changes, SHA-256, rebuild) |

All OpenStax material used in this repository is from books that OpenStax publishes under
CC BY 4.0. The license of each book was read from OpenStax's CMS and archive on the dates in
`data/openstax-licenses.csv` and `proof/selection/licenses-2026-10-13.csv` (retired first
editions are CC BY, the current editions of the same books are CC BY-NC-SA); this is a
reading of public metadata, not legal advice. A book's license does not change the credit of
a photograph or figure inside it that OpenStax attributes to a third party (for example a
Flickr credit in a figure caption): those figures keep their own licenses, and the PDFs that
embed them are published here for the evaluation of the tools, with the credits OpenStax gives. Books published under CC BY-NC-SA are not used. ReadableSTEM is not affiliated
with or endorsed by OpenStax. The PDFs under `tests/fixtures/` are built from sources in
the repository (LaTeX, HTML, python-docx or a script) with invented text; the one
OpenStax PDF is the demo's `source.pdf`.

The hosted service links PyMuPDF (AGPL-3.0), so the combined work, when run as a network
service, is offered under the AGPL-3.0 terms through the "Source code" link in every page
footer, and the Terms page says so (`/terms#open-source`). The code in this repository stays MIT. See
`docs/decisions/0003-pdf-library-agpl.md`.

## Third-party packages

This project depends on third-party packages under their own licenses (see `uv.lock` for
exact versions). The ones with obligations beyond attribution are PyMuPDF and its layout
add-on (AGPL-3.0), and psycopg (LGPL-3.0, used unmodified as a dependency):

| Package | License | Notes |
|---|---|---|
| PyMuPDF (`pymupdf`) | AGPL-3.0 (or commercial from Artifex) | Used for PDF parsing and rendering. The hosted app links to this repository's complete source in every page footer. See `docs/decisions/0003-pdf-library-agpl.md`. |
| PyMuPDF Layout (`pymupdf-layout` 1.28.2, Artifex) | AGPL-3.0 (or commercial from Artifex), the same terms as PyMuPDF | Finds table regions (`page.find_tables(union=True, refine=True)` with its ONNX layout models, which ship in the wheel). License of 1.28.2 read from its PyPI metadata, wheel `COPYING` and GitHub `LICENSE` (the PyPI classifier still says "Other/Proprietary"; earlier releases were under other terms). See the 2026-10-09 amendment in `docs/decisions/0003-pdf-library-agpl.md`. |
| psycopg and psycopg-binary 3.3 (the psycopg team) | LGPL-3.0-only | The PostgreSQL driver of the hosted app. Used unmodified and installed from PyPI, not vendored. LGPL-3.0 lets you replace it with another build of the library. Source: https://github.com/psycopg/psycopg. |
| anthropic 1.13 (the Python SDK for the Claude API, Anthropic) | MIT | The client for the Claude models when `MODEL_PROVIDER=anthropic` (`models/anthropic_client.py`); installed from PyPI, not vendored. License of 1.13.0 read from its package metadata. Its dependencies include docstring-parser (MIT) and httpx2 (BSD-3-Clause, the HTTP library the OpenAI client uses too). |
| certifi | MPL-2.0 | Root certificates for HTTPS, pulled in by httpx and by the OpenAI and Anthropic clients. Used unmodified. |
| pgserver | no license metadata | A development dependency only (an embedded PostgreSQL for local tests, `dev` group). It is not installed in the Docker image and not distributed with this project. |
| onnxruntime (Microsoft) | MIT | Runs the layout models and SLANet-plus on the CPU. Pinned to 1.31.x. |
| SLANet-plus model (PaddlePaddle, from PaddleOCR) | Apache-2.0 | Recognizes a table's rows, columns and spans. The ONNX file RapidTable 3.0.2 distributes is downloaded at build time and checked against its SHA-256 (`src/readablestem/pipeline/table_model.py`); it is not in this repository. |
| RapidTable 3.0.2 (RapidAI; code from PaddleOCR's PP-Structure) | Apache-2.0 | The pre- and post-processing around SLANet-plus, vendored with changes as `src/readablestem/pipeline/vendor/rapid_table.py`, with its license (`rapid_table-LICENSE.txt`) and notice (`rapid_table-NOTICE.txt`). Source: https://github.com/RapidAI/RapidTable. |
| NumPy, Pillow, networkx, flatbuffers | BSD-3-Clause (NumPy, networkx), MIT-CMU (Pillow), Apache-2.0 (flatbuffers) | NumPy and Pillow prepare the image for SLANet-plus; networkx (used by the layout add-on) and flatbuffers (by onnxruntime) come in with them. |
| pandoc (John MacFarlane and contributors) | GPL-2.0-or-later | Writes the Word download (`src/readablestem/pipeline/export_docx.py`): it reads the finished HTML and its MathML and writes a `.docx` with Office Math equations. Installed in the Docker image from the Debian package, and only ever run as a separate program (not linked, not modified, not shipped with this repository), so the project's own licenses are not affected. Source: https://github.com/jgm/pandoc. Without it the app offers no Word download. |
| LaTeXML 0.8.8 (NIST, Bruce Miller), TeX Live's base (`texlive-latex-base`) and ImageMagick | Public domain (LaTeXML, as a work of NIST; its Debian copyright file says so), LPPL 1.3c and other free licenses (TeX Live base, per its Debian copyright file), the ImageMagick License (Apache-2.0 style) | Converts an uploaded LaTeX source into HTML with MathML (`src/readablestem/source/`). Installed in the Docker image from the Debian packages only when built with `INSTALL_LATEXML=true`, and only ever run as separate programs inside a sandbox (`src/readablestem/core/sandbox.py`); not linked, not modified, not shipped with this repository. ImageMagick's policy is replaced by `src/readablestem/source/imagemagick-policy.xml`. Sources: https://github.com/brucemiller/LaTeXML, https://tug.org/texlive/, https://imagemagick.org. Without them the app takes no LaTeX source. |
| python-docx 1.2 (Steve Canny) and lxml | MIT (python-docx), BSD-3-Clause (lxml) | A development dependency only (`dev` group): the tests open the Word file with it. Not installed in the Docker image. |
| Docling, MinerU, PyMuPDF4LLM (the parsers compared in `proof/parsers`) | MIT (Docling), the MinerU Open Source License (Apache-2.0 plus extra terms: credit MinerU), AGPL-3.0 (PyMuPDF4LLM) | Used only by `proof/parsers`, a separate uv project with one environment per tool outside this repository. They are not dependencies of the app or of its Docker image. Versions and licenses: `proof/parsers/README.md`. |
| axe-core 4.14.0 (Deque Systems) | MPL-2.0 (bundles MIT-licensed code) | Vendored, unmodified, as `src/readablestem/pipeline/vendor/axe.min.js` with its license files; runs in headless Chromium to check generated HTML. Source: https://github.com/dequelabs/axe-core. Version and checksums: `src/readablestem/pipeline/vendor/README.md`. |
| htmx 2.0.11 (Big Sky Software) | 0BSD | Vendored, unmodified, as `src/readablestem/web/static/vendor/htmx-2.0.11.min.js`; progressive enhancement only (pages work without JavaScript). Version and checksum: `src/readablestem/web/static/vendor/README.md`. |
| Latin Modern Math 1.959 (B. Jackowski, P. Strzelczyk, P. Pianowski, for the TeX Users Groups) | GUST Font License (an instance of the LPPL 1.3c) | Vendored, unmodified, as `scripts/assets/latinmodern-math.otf` (read by the scripts that draw the icons and the landing page's pictures) and, repackaged as WOFF2, as `src/readablestem/web/static/vendor/fonts/latinmodern-math-1.959.woff2`, each with its license, manifest and readme; the WOFF2 file draws proposed equations on the review screen, and is carried, with `GUST-FONT-LICENSE.txt` and `MANIFEST-Latin-Modern-Math.txt` beside it, in the EPUB of a document with math (`pipeline/math_font.py`). Source and checksum: `src/readablestem/web/static/vendor/README.md`. |
| "LM Math Hero" (a subset of Latin Modern Math 1.959, renamed) | GUST Font License (an instance of the LPPL 1.3c) | `src/readablestem/web/static/vendor/fonts/lm-math-hero-1.959.woff2`: the 20 glyphs of the landing page's example equation, made by `scripts/hero_assets.py --font` from the vendored OpenType file; renamed because the license asks that a derived font not keep the name. |
| Source Sans 3, Source Serif 4, Source Code Pro (Adobe, via Fontsource 5.3.1) | SIL Open Font License 1.1 | Vendored, unmodified woff2 files under `src/readablestem/web/static/vendor/fonts/` with the license text; the site's text, headings and code (`static/tokens.css`). Source and versions: `src/readablestem/web/static/vendor/README.md`. |
| py3langid 0.4 (Marco Lui, Adrien Barbaresi) | BSD-3-Clause | A dependency (with its bundled model file, under the same license); detects the language of a document and of passages in another language when the PDF does not say (`pipeline/language.py`). Chosen over lingua-py (Apache-2.0, about 290 MB of models) and fastText's lid.176 (model under CC BY-SA 3.0): docs/layout.md "The text pass". Source: https://github.com/adbar/py3langid. |
| NumPy (NumPy Developers) | BSD-3-Clause (its wheels bundle OpenBLAS and other libraries under BSD-style licenses) | Required by py3langid. |
| MathCAT 0.7.7 (Neil Soiffer, DAISY Consortium), Speech Rule Engine 4.1.5 (Volker Sorge) | MIT (MathCAT), Apache-2.0 (SRE) | Used only by `scripts/speech_oracles/` to hear MathML as NVDA, JAWS, MathJax and ChromeVox do (`docs/eval.md`, "Speech under screen-reader engines"). Built or installed on a developer's machine by `build.sh` into `.local/`; not dependencies of the app or of its Docker image, and not distributed with this project. |

The gold-set data under `data/gold/` is OpenStax content under CC BY 4.0; see
`data/gold/ATTRIBUTION.md`.
