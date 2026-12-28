# Security policy

ReadableSTEM is a web service that takes PDF uploads from instructors, so security reports
are welcome and taken seriously. It is a pre-1.0 beta with a single maintainer; there is
no bug bounty.

## Supported versions

Only the latest commit on `main` is supported. There are no backports.

## Reporting a vulnerability

Please report privately, not in a public issue or pull request.

1. Preferred: use GitHub's private vulnerability reporting (the repository's Security tab,
   "Report a vulnerability").
2. Otherwise email hello@readablestem.com with "ReadableSTEM security" in the subject.

Include the commit you tested, the steps to reproduce, and what an attacker gains. Please
do not attach real student records or anyone else's documents; a small synthetic PDF is
enough. The maintainer aims to acknowledge a report within a week and to say what will
happen next within two. This is a best-effort promise from one person, not a service
level.

Please test against a local checkout (`docs/web.md`, "Run it locally") rather than the
hosted beta whenever you can, and do not run load tests against the hosted beta or touch
documents that are not yours. The hosted beta is open to anyone with a Google account (and, for some universities, a Microsoft one), so
you can make an account of your own to test with; make one, not many, and delete it from the
Account page when you are done.

## What is in scope

- The web app: sign-in and sessions, CSRF, upload handling, the review screen, access
  to other people's jobs, retention and deletion. When sign-up is open: the limits on new
  accounts (the daily cap on accounts, the lower daily limits of a new account and its
  separate share of the spend budget), blocking, and deleting your own account.
- The conversion of untrusted PDFs: crashes, hangs or memory blow-ups from a crafted
  file, and any way document content reaches HTML, logs or a model request without the
  checks described below.
- The generated HTML: script or markup injection through MathML, alt text, headings or
  filenames.
- Secrets in the repository, its history, the CI workflows or the deploy scripts.

Out of scope: findings that need an already compromised account or machine, volumetric
denial of service, social engineering, and problems in OpenAI, Anthropic, Railway, Google or Microsoft
services (report those to the provider). A wrong equation or a poor alt text is a
quality bug, not a vulnerability, unless it also leaks data. Please open an ordinary issue
for those.

## What the design assumes

The threat model, every control with the test that exercises it, and the findings of the
pre-launch audit are in [docs/security.md](docs/security.md).

These are design statements that the tests exercise; they are not guarantees.

- **PDFs and everything extracted from them are untrusted.** A PDF is first opened in a
  child process with a 30 second timeout, so a crash or hang in the PDF library kills the
  child and not the server (`docs/web.md`, "Uploads and limits"). Document text reaches a
  model only through a fenced context field. Model output is validated before use: LaTeX
  against an allowlist, MathML parsed with `defusedxml` and re-serialised from an
  allowlisted tree, alt text checked, and all HTML escaped.
- **The converted document is served in a sandbox.** It gets its own Content Security
  Policy (`sandbox; default-src 'none'`), so it cannot run scripts, submit forms or read
  the app's cookies. App pages carry no inline scripts, and no inline styles but one
  element of the review screen, allowed by its hash (`docs/web.md`,
  "Security headers").
- **No telemetry.** ONNX Runtime, which runs PyMuPDF's layout and table models, sends usage
  telemetry to Microsoft by default; every process turns it off (`ORT_DISABLE_TELEMETRY`,
  set when the package is imported and in every PDF child's environment).
- **Logs carry no document content.** Event names, ids, counts, costs and category codes
  only; exceptions are logged as their type and code location, never their message.
- **Uploads are short-lived.** They are stored in the database, not in files (some steps write a temporary copy to a private
  folder, removed when the step ends), and are deleted
  24 hours after the last activity (7 days if the user keeps it, 30 days from upload if they also let the developer look).
- **Spend is capped** per job and per day, and every model request reserves its worst-case
  cost before it is sent. OpenAI requests are sent with `store=False`; Anthropic's retention
  is described in `docs/security.md`.
- **Secrets stay out of the repository.** `.env` is git-ignored, CI scans the full history
  with gitleaks, and production secrets live in Railway's service variables (`docs/deploy-railway.md`).

## Dependencies

Dependabot proposes updates monthly for Python packages, GitHub Actions and the base image.
PyMuPDF is pinned to an exact version on purpose (`docs/decisions/0003-pdf-library-agpl.md`).
A vulnerability in PyMuPDF itself is best reported to its maintainers (Artifex) as well.
