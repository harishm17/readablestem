# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
- Instructors (faculty, lecturers, TAs) at universities who hold a STEM course PDF (notes, slides, problem sets) and need to post an accessible web page in their course.
- Accessibility and disability-services staff, and procurement reviewers, who read the public pages to decide whether to pilot the tool. They read documents carefully and know WCAG.
- Students who open the converted page, many with a screen reader. The converted page is a separate output, not the site chrome.

## Product Purpose
ReadableSTEM assists instructors who need to turn a STEM course PDF into an accessible web page. It reads the PDF, rebuilds equations as MathML a screen reader can speak, restores headings and lists, writes short alt text for figures, and returns one self-contained HTML file. A review screen asks about what its checks doubt, and the instructor can edit anything there. It assists; it does not certify.

## Positioning
The converted output and the review step are shown, not claimed: the site shows a real equation from a PDF beside the same equation on the page it became, with what a screen reader says for each. Results are published with sample sizes, including where a general chatbot does better.

## Operating Context
- Live at readablestem.com as a free beta (Python, FastAPI, server-rendered Jinja templates, plain CSS (tokens, app, controls), htmx; deployed on Railway). Sign-in with Google (or Microsoft for set-up universities).
- Public pages: landing, /demo (a stored conversion of OpenStax Physics 2.3), /demo/listen, /demo/compare (pages of it beside the PDF), /limits (accuracy and limits), /pricing, /help (reviewing, posting, LaTeX source), /guides (ADA Title II, choosing a tool), /for-accessibility-offices, /security, privacy, terms, status, sign-in. App pages: My documents with the upload form, choosing the pages of a large file, the batch page, the job page, review (one decision at a time, and the list), accepting many, Symbols, Listen, the review record, sharing, courses, account, admin.
- The look, the words for things and the page patterns are in `DESIGN.md`; how each screen works is in `docs/web.md`.
- Strict Content-Security-Policy: no inline scripts, no outside requests, fonts and scripts self-hosted. Converted student documents are separate files and are sandboxed.

## Capabilities and Constraints
- Input is a PDF (Word and PowerPoint are first turned into PDFs where the server has LibreOffice); output is one HTML file, plus a Canvas zip, Common Cartridge, Word and EPUB downloads.
- Scanned and handwritten pages are read by a model only when the instructor checks "Convert scanned or handwritten pages"; every block it writes is a review item.
- Not a compliance checker, not a general OCR engine, not a general PDF-to-Markdown converter. A LaTeX file or a zip of a LaTeX project is also taken on the hosted service since 2026-11-04, but the PDF is the main path; Beamer source is not taken (upload the PDF), nor is a zip of several documents (upload the files together).
- Wording rules (CONTRIBUTING.md): the tool assists; no claim of conformance, guaranteed accessibility or checked results; numbers carry their sample size and say what they do not show; no document content in logs.
- The owner has handed over the copy: whoever changes a page writes its words, in plain language, by the wording rules above and the vocabulary in `DESIGN.md`.

## Brand Commitments
- Name: ReadableSTEM (formerly a11y-stem). Built and maintained by Harish Manoharan; MIT code; OpenStax material CC BY 4.0.
- Two-tone focus ring (dark outline with yellow halo) is kept as is.

## Evidence on Hand
- Held-out and development results in `PROOF.md` and `docs/results.md` (the README has the short version), with sample sizes; reports under `proof/`.
- A stored real conversion with its source PDF: `src/readablestem/web/demo/` (OpenStax Physics 2.3, untagged PDF).
- No testimonials, customer names or press exist; none may be invented.

## Product Principles
1. Show the real output next to the real source rather than describing it.
2. Every number names its set, sample size and date; the tool never claims to beat or certify.
3. Accessibility is the first product feature: readable text, visible focus, no information by color alone, works with forced colors and 200% zoom.
4. The instructor decides; the interface makes the decisions easy to scan.

## Accessibility & Inclusion
Text contrast of at least 7:1, a visible two-tone focus ring, forced-colors support, reduced-motion support, usable at 200% zoom and 320px width, keyboard-complete flows. The site's own pages should be a fair example for an accessibility office to read.
