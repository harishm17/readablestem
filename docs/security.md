# Security

The threat model, the controls that answer it, what the pre-launch audit found, and how to
report a problem. The controls are exercised by tests, named below; where a statement here and
a test disagree, the test is right and this page is the bug. The policy for reporters is in
[SECURITY.md](../SECURITY.md).

## What is protected, and from whom

**Assets.** Instructors' course PDFs and what is made from them (copyrighted, and occasionally
carrying a student's name by mistake); the email addresses and names of people with an account; the session
cookie; the model provider's API key and the daily spend it can create; the database.

**Who might attack.**

| Actor | What they can do | Main controls |
|---|---|---|
| Anyone on the internet | Reach public pages, the sign-in routes and the cron route; send anything | Sign-in (the allowlist, or with `SIGNUP_MODE=open` a verified Google or allowed Microsoft identity), CSRF, rate limits, body-size caps, security headers |
| Someone who makes many accounts (open sign-up) | Use the free quota again and again, run up model spend, fill the database | A verified identity, 5 new accounts an hour per address, `MAX_NEW_ACCOUNTS_PER_DAY` for the service, lower daily pages and model reads for a new account, a separate spend pool inside the daily cap, block on `/admin` |
| A signed-in instructor (curious or malicious) | Call every route with other people's ids, send hostile files, send floods | Owner check on every job and course route, 404 for strangers, per-person quotas and queue caps |
| A crafted PDF | Crash or stall the parser, balloon memory, smuggle text that becomes HTML or a prompt | Isolated probe process with time and memory limits, the conversion itself in a killable child with memory, CPU and time limits, page and size limits, escaping and allowlists on everything that reaches HTML |
| The model's output | Contain markup, script, unsafe URLs, wrong content | Validation before use; HTML built by escaping and by rebuilding MathML from an allowlisted tree |
| A person with read access to logs, traces or the aggregate tables | Read document content if it were there | Content-free logging by construction; no document text in events, aggregates or traces |
| A compromised dependency or a leaked key | Run code, spend money | Locked and audited dependencies, pinned CI actions, spend caps, secrets only in Railway's service variables (never in the repository; `.railway/railway.ts` lists names only) |

**Not defended:** a compromised instructor account or machine; a malicious operator; volumetric
denial of service (the host and its edge are the answer, not this app); the model
provider's own handling of what is sent to it (see "Where document data goes").

## Controls

### Sign-in and sessions

- Google and Microsoft (Entra ID) OpenID Connect through Authlib, with state, nonce and, for
  Microsoft, PKCE. Only a verified email is trusted from Google. Microsoft accounts must come
  from a tenant in `MS_ALLOWED_TENANTS`, the ID token is checked against that tenant's keys
  (`web/microsoft.py`), and an email whose domain the directory has not verified is not
  trusted. Once an address has signed in with a Google account, a Google sign-in for that
  address with another `sub` is refused (`login_refused reason=subject_mismatch`; docs/web.md,
  "Google"). Tests: `test_web_auth.py`, `test_web_auth_microsoft.py`.
- Another Google account for one instructor (T3-10): an admin links a second address to an
  allowed instructor (`web/linked_emails.py`). Google's verified email is still the only
  thing trusted; the instructor's own `is_allowed` decides on every request, so removing
  them ends the linked address too; a linked address can never also be another person's
  own address; unlinking ends the instructor's sessions. Tests: `test_web_linked_emails.py`.
- Email sign-in link (T3-10), **off** (`EMAIL_LOGIN_ENABLED=false`) and with **no email
  provider wired in**: the settings check refuses turning it on without a registered
  sender, and production refuses any sender not marked for production, of which there is
  none. When on: one answer for every address (no list of who is invited), a 32-byte random
  token of which only the SHA-256 is stored, one use, 15 minutes, a newer link replacing
  older ones, a button page so a mail scanner cannot use the link up, CSRF on the
  button, a limit of three messages per target address per 15 minutes besides the
  sign-in rate limits (a browser that has asked before is told how long to wait, in the same
  words for every address), the link made and sent after the page is answered so the answer
  takes the same time for a known and an unknown address, nothing about the address or token
  logged. Each way of starting a sign-in has its own rule (`login_google`, `login_microsoft`,
  `login_email`, `login_dev`), counted after the form's CSRF check, so an expired form uses no
  attempt and one way in does not block another. The CSRF token is made when a page prints
  it, so a page with no form sets no cookie. Tests:
  `test_web_email_login.py`, `test_web_signin_browser.py`.
- Access is `users.is_allowed`, checked on **every request**, so removing or blocking
  someone ends their session at once, and admin demotion likewise (`test_audit_auth.py`).
  With `SIGNUP_MODE=allowlist` (default) only people an admin added have a row; with `open`
  the first verified sign-in makes one (tier `open`), unless the day's accounts are used up,
  and a blocked account is refused and never made again. The tier sets the daily limits and
  the spend pool (`web/access.py`). Tests: `test_web_open_signup.py`, `test_web_open_spend.py`.
- A signed-in person can delete their own account (`/account/delete`, a confirmation, then a
  POST with the CSRF token): the same erasure as the command line, then signed out. Tests:
  `test_web_open_signup.py`.
- The session is a signed cookie: HttpOnly, SameSite=Lax, 7 days, and in production Secure
  with the `__Host-` prefix (browsers then refuse it unless it is Secure with Path=/ and no
  Domain). It is rotated at sign-in (a token seen before sign-in is worthless afterwards).
  Signing out bumps `users.session_version`, which ends every copy of the cookie, not only
  the one in the browser that clicked (`test_audit_headers.py`, `test_audit_csrf.py`,
  `test_web_auth.py`).
- The cookie is signed, not encrypted: its owner can read it. It holds the user id, the
  session version, the CSRF token and one-time notices that never contain document content.
- Dev login exists only when `ENV` is `dev` or `test` **and** `DEV_LOGIN_ENABLED` is set.
  Production refuses to start with it on, and the application context refuses it again when
  the environment is not dev or test (`test_audit_auth.py`).

### CSRF

Every state-changing route is a POST that checks a per-session token in the form body
(`deps.require_csrf`); the upload checks it after streaming the file, the cron route uses a
shared secret instead. `test_audit_csrf.py` posts to every one of them without a token, with
an empty one, with another session's, with the token in the query string or a header, and as
JSON, and checks nothing changed. GET routes change nothing the owner would notice (same
test). Because the route list in `test_audit_authz.py` must match the app's, a new route
cannot skip these checks unnoticed.

### Routes and who may call them

`tests/test_audit_authz.py::ROUTES` is the table; it is compared with the running app.

| Class | Routes |
|---|---|
| Public | `/`, `/demo`, `/demo/listen` (the stored demo's listening transcript; read-only, no user data), `/demo/source.pdf` (page 3 of the demo's source, CC BY 4.0), `/privacy`, `/privacy/retention` (the retention summary download), `/terms`, `/limits`, `/pricing`, `/security`, `/for-accessibility-offices` and its `/summary` download, `/help`, `/help/review`, `/help/posting`, `/help/latex`, `/status`, `/healthz`, `/healthz/ops` (the status word only), `/readyz`, `/login` (GET, POST), `/login/microsoft`, `/login/email` and `/login/email/confirm` (GET, POST; 404 unless `EMAIL_LOGIN_ENABLED`, which is off), `/auth/callback`, `/auth/microsoft/callback`, `/logout`, `/static/*`; `/dev-login` and `/style` (the design tokens and components; `noindex`, no data) exist only where `ENV` is `dev` or `test` and answer 404 in production (`web/dev_only.py`) |
| Signed-in user, owner or a person the owner shared the document with (below) | `/account`, `/account/delete` (GET, POST), `POST /account/keep-default` and `POST /account/name` (CSRF-checked; set the caller's own "keep 7 days by default" and name only), `GET /account/export` ("Download everything": the caller's own ready documents in each file type, their review records, courses and settings, built from the same rows as `/app/download`), `/app`, `/app/documents`, `/app/download`, `/app/batch/{id}` and `/app/batch/{id}/download` (the answer to an upload of several files, kept an hour; the uploader only), `POST /jobs`, `POST /sample`, everything under `/jobs/{id}/...`, everything under `/uploads/{id}` (a large file kept for choosing its pages, including the owner-only `GET /uploads/{id}/preview`), everything under `/courses/...` (including `/courses/{id}/download`, and the CSRF-checked `POST /courses/{id}/starter` and `POST /courses/{id}/documents`, which touch only the caller's own course and documents) |
| Admin | `/admin`, `/admin/health` (late scheduled tasks, storage, sandbox probe), `POST /admin/allowlist`, `POST /admin/allowlist/remove` and `POST /admin/users/block` (each answers with a question first and acts only with `confirm=yes`; the address is in the form, never in a URL), `POST /admin/users/unblock`, `POST /admin/linked-emails`, `POST /admin/linked-emails/remove`, `GET /admin/reports`, `POST /admin/reports/{report_id}/close` (the problem reports, readable by the operator only) |
| Analytics proxy (only with `ANALYTICS_ENABLED`) | `GET`/`POST /m/{path}`: no sign-in, no cookie, reaches PostHog's two hosts only (fixed in code, `..` refused), rate limited per address (`analytics`, 300 per 10 minutes), the visitor's address is not forwarded (PostHog sees the relay's own), bodies capped by the global 1 MiB limit; `tests/test_analytics.py` checks it. Absent from the route table above while the setting is off |
| Cron token | `POST /internal/cron/aggregate-and-purge` (header `X-Cron-Token`, constant-time compare; production refuses a `CRON_TOKEN` shorter than 32 characters; wrong tokens count against the cron limit below) |

`GET /s/{token}` (the class link, `FEATURE_CLASS_LINK`, off; `routes/class_link.py`) is the one route that returns a user's document content without a sign-in, and it returns only the published student copy of the one document its token was made for. It never calls `job_access` or touches the session (no cookie), answers every wrong, paused, removed, not-yet-open or closed token with one identical 404, is limited by address (`class_link`, `class_link_miss`), sends `X-Robots-Tag: noindex, nofollow`, `Referrer-Policy: no-referrer`, `Cache-Control: private, no-store` and the `/view` sandbox CSP, and stores only the token's SHA-256. The token is in the URL, so a browser history, a proxy or any log that records URLs holds it; the app's own request log records the route template, not the address. `POST /jobs/{id}/share/link` and `/share/link/pause`, `/resume`, `/remove`, `/update` are owner-only (not a person shared with, at any rank) and CSRF-checked; with the switch off all of them and `/s/...` answer 404 (docs/web.md, "The class link").

`GET /jobs/{id}/share` and `POST /jobs/{id}/share` and `/share/{share_id}/revoke` (who can open a document, below) are owner-only; the POSTs are CSRF-checked and not rate limited (they send nothing, and a document holds at most 10 shares).

`POST /jobs/{id}/cancel` ("Cancel", on a waiting or converting document) is owner-only, CSRF-checked and rate limited like the retry route; it stores a request and changes nothing else about the job. `POST /jobs/{id}/retry` ("Try again", and "Convert it again" for a finished document made by an older converter) is owner-only and CSRF-checked like every other write on a job, and rate limited; it refuses with 409 when the document is not stopped or has had its 3 tries, and with 429 when the person already has 10 documents waiting or converting.

The job page's three settings, `POST /jobs/{id}/title`, `/contact` and `/keep`, are owner-only
and CSRF-checked like every other write on a job. They are not rate limited: each costs one
re-render of the person's own document (the same as a review decision or a language change,
which are not limited either), the body limit applies, and the number of documents a person
can hold is capped. `/jobs/{id}/download/canvas`, `/jobs/{id}/download/cartridge` (the same page as an IMS Common Cartridge), `/jobs/{id}/download.docx` and `/jobs/{id}/download.epub` are GETs like `/download`: the owner and a person the document is shared with, even as a viewer, may take them (`job_access` with `VIEW`, through the same draft gate); a viewer's download restarts no clock and is recorded as the viewer's own. The Word file is made by pandoc in a child process (minimal environment, CPU, size and heap limits, 60 s, two at a time) from HTML that went through the EPUB's sanitiser, so it cannot fetch a picture or read a file (docs/output.md, "The Word export"). `/jobs/{id}/combine/parts` is the owner's page that lists the parts a combined file would hold and which are held back (`job_access` with `OWNER`; it builds nothing and restarts no clock). So is `/jobs/{id}/combine` (one file from the person's own finished, still-kept parts of one source; another person's part in the same group is never included, a part with a decision open is held back, and it restarts the clock of the parts it took and records the downloads, as "Download all" does). `/app/download`, `/courses/{id}/download` and `/jobs/{id}/combine` take `?format=docx` or `?format=epub` (any other value is a 400; the same owner checks, the same sanitised path and the same two-at-a-time pandoc limit as the single downloads; a Word zip holds at most 10 documents). A
download restarts the deletion clock of the person's own document (`retention.restart_clock`),
which is the one thing a GET changes. A HEAD request to a download or export route answers with
the GET's status and content headers and no body, and changes nothing: the file is not built,
the clock stays and no download is recorded (`routes.jobs.head_reply`).
`test_get_requests_change_nothing` allows the clock and no other change.

The review edits (T3-5, T3-11, T3-16) are owner-only and CSRF-checked like the decisions, and
each carries the review version its page was drawn at (a form from an out-of-date tab is
refused, nothing applied): `POST /jobs/{id}/edit/{element}` (the words of a paragraph or a
heading; a paragraph made a heading, a sidebar or a quotation; a paragraph left out and put back), `POST /jobs/{id}/pages/{n}/add` (a picture or an equation
the tool missed), `GET /jobs/{id}/pages/{n}/region.png` (the region about to be added),
`POST /jobs/{id}/pages/{n}/omit` and `/restore` (a page left out), `POST
/jobs/{id}/tables/accept-clean` and `POST /jobs/{id}/tables/{element}/read-cell`, and `POST /jobs/{id}/symbols` (one symbol written as another in the
handwritten equations, a single write that one Undo takes back; its redirect is built only from
the checked job id and a fixed view, `routes/review.symbols_url`). Like a
decision, a text edit, an omission or accepting the clean tables is not rate limited (it
changes the person's own document, the body limit applies, the document is capped). Two of them
cost something and are limited: adding a region cuts a crop in the render child (60 in 10
minutes per person, `abuse.RULES["edit_region"]`, plus the render slots every page image
needs), and a model read (an equation marked on a page, a table cell read) is 20 in 10 minutes
per person (`"reread"`), one at a time per person (`reread.ReadGate`), and reserves its
worst-case cost against the day's cap and the job's own caps before anything is sent
(`reread.ReadBudget`, the same conditional UPDATEs as the worker's); a refused reservation is a
sentence on the page, not an error. A question the model has already answered for the document
(the same crop, prompt version, model and text sent with it: `models.question.question_key`) is
answered from the document's step records (`web.step_cache`) with no call, no reservation, no
charge and no unit of the day's count; the records hold the model's answer and a hash key, and
go with the job (`ops.retention`). The rate limit still counts the request. Added pictures and equations are at most 30 a document.
Text the person types reaches the student file exactly as other review edits do: cleaned
(`validate.clean_alt` or the same without collapsing lines for code; NUL, controls and
invisible format characters out), checked (`check_alt` for alt text and descriptions), kept in
the stored result as data and written through `html.escape` by the assembler;
`tests/test_web_edit_page.py` and `tests/test_web_edit_describe.py` put markup, quotes,
control characters and the tool's own equation marks through every one of these fields.

Every route that takes a job, course or entry id loads it through one access check
(`routes.jobs.job_access` for a job, `notation.owned_course` for a course). A stranger gets the **same** 404 as for an id that does
not exist, so ids cannot be probed. Admins have no access to other people's documents.
`test_audit_authz.py` calls every such route as a second user, as an admin and anonymously,
with real ids, and compares the answer with the one for a made-up id.

### Sharing a document with named people (G1)

An owner can give one document to named people (`web/shares.py`, `routes/sharing.py`,
the `job_shares` table). It adds a way in, so it is described in full here.

- **Who.** Only a person signed in with the exact address the owner entered, and only when
  that sign-in *proved* it: Google's verified email, or the Microsoft directory's own
  verification of the `email` claim (`xms_edov`). Microsoft's `preferred_username` (a sign-in
  name, which `email_claims` still offers the allowlist as a fallback) never matches a share,
  and neither does an admin-linked second address. An emailed sign-in link does count, for the
  address it was sent to: it is random, single-use, expires in minutes, is delivered to the
  address and opened by the person, so using it proves control of that mailbox
  (`login_links.email`, migration `ecb0b22515e0`; the sign-in is verified only when that
  address is the account's own, so a link sent to a linked address does not count, nor does a
  link made before the column existed). Someone whose session proved nothing, and who opens a
  document whose share names their own address, gets a 403 page asking them to sign in again
  with Google or Microsoft (`job_access`); anyone else still gets the plain 404. The session records
  this (`CurrentUser.email_verified`, set at sign-in only when the proved address is the
  account's own), so no migration is needed; a session from before this release has no proof
  and must sign in again to use a share. The address is compared in lower case and whole: no
  domain rule, no `+tag` folding. Signing in is still the service's own gate (`users.is_allowed`,
  or open sign-up), so a share does not let anyone in who could not sign in. Nothing is emailed
  and there are no links that work without signing in.
- **What.** Two rights. `view`: the reader's job page (`job_reader.html`), `/view` preview,
  `/listen` (the listening transcript, a GET that only reads; no POST), the downloads, the
  crops and the review record. None of these hands a `view` sharee a draft: `/view`, `/listen`
  and every download ask the one export-state function (`output.shown`, `output.check`), so
  while a decision is open they refuse (a 403 page), and the page says only that the owner is
  still checking. `review`: also the review screen and every decision and edit. The owner alone
  can delete, retry, change the title, contact line, language or retention, answer the
  question of a file that looks cut off, upload a revision,
  combine parts, use "Download all", add or change or remove a share, or read the course
  notation. A person who is shared a document cannot share it further.
- **One check.** `job_access(session, job_id, user, need)` with `need` `view`, `review` or
  `owner` replaces `owned_job` at every call site. A stranger, a person whose share was removed
  and a made-up id all get the same 404; a shared person asking for more than they have gets a
  403 page. The share is read from the database on every request, so removing it works on the
  next click; the session holds no copy. A document past its retention time is refused to
  everyone before any share is read, and `ops.retention.delete_jobs` deletes its shares (and
  `erase_user` those that name the erased person's address). Erasing a reviewer's account also
  deletes their `ReviewEdit` rows on other people's documents (as for any erased account), so
  the owner's record loses those rows and the reviewer's decisions stay in the stored result.
- **Who did what.** `ReviewEdit.user_id` is the person who made the edit, and the review
  record's "Decided by" column and the review list's "Accepted by ..." text name them, with
  one function (`shares.names_of`): "you" for the person reading, and for anyone else a name
  ("the owner" or "a reviewer" when a person has no name). Only the owner sees email
  addresses: once at the top of the record ("Converted by"), a person with no name by their
  address, and the CSV has a "by" column in the owner's file only. The banner on a shared document and the "Shared with you" list name the owner
  the same way. The sharing page, which lists addresses, is owner-only.
- **Undo.** Undo takes back the last write only if the person asking made it; nobody undoes
  another person's write (the owner does not undo a reviewer's, nor the reverse).
- **Money and limits.** A re-read a reviewer asks for uses the owner's daily allowance, spend
  pool and the document's caps (`reread.read_equation`), and its rate limit is keyed by the
  owner (`enforce(..., "reread", job.user_id)`), so any number of reviewers share one budget
  and sharing never raises what a document can spend or how fast. The review screen says so
  beside each button that starts a read (`reread.SHARED_NOTE`), without the owner's name. One
  read at a time per person still applies to each asker. Only the owner's own actions restart the deletion clock
  (`routes.jobs.restart_owner_clock`): not a viewer's download, nor a reviewer's decision.
- **Logs.** `share_set`, `share_revoked` and `share_refused` carry the job id, the right and a
  category; never an address. The flash notices on the sharing page are text without addresses,
  because they live in the session cookie.
- **Tests.** `tests/test_job_shares.py` runs every job route against the owner, a viewer, a
  reviewer, a person whose share was removed and a stranger; and the new routes are in
  `test_audit_authz.py::ROUTES` and the CSRF list of `test_web_auth.py`.

### Course grants (WS27.1)

An owner can give a person every document of one course, now and later (`web/shares.py`, the
`course_grants` table, `FEATURE_COURSE_GRANTS`, off). It adds a second way into a document, so
it is described here. The rule of "Sharing a document with named people" holds unchanged: a
person's right is whatever `shares.role_of` returns, and nothing else decides it.

- **The rule.** `role_of` returns the highest of: owner; the person's `job_shares` row on the
  document; the person's `course_grants` row on `job.course_id`. The grant is read only when all
  of these hold: the setting is on (`shares.grants_in_force`, from `session.info`, which the app
  factory fills from the live settings, so an unconfigured session is off), the document has a
  course, the course belongs to the document's owner (`Course.user_id == Job.user_id`), and the
  person's sign-in *proved* the address (`CurrentUser.email_verified`, as for a share). With
  the setting off a row gives nothing, so turning the setting off is a complete switch.
- **Consequences, each with its path.** A document added to the course later is covered, because
  the lookup is by `job.course_id` at each request. A document taken out of the course (the
  column is cleared or set to another course) or a deleted course (`notation.delete_course`
  clears the column and deletes the grants; the foreign key cascades too) is not covered. A
  revised version keeps its course. `job_access` refuses an expired document before it calls
  `role_of`, so no grant is read for it. Rank never goes above `review`: the table only holds
  `view` and `review`. `is_owner`, delete, retry, title, retention, revision, combine, share,
  the course notation and "Remember for" stay owner-only; the course pages and the People
  section stay owner-only. Listings scoped by `Job.user_id` stay owner-scoped; "Shared with you"
  is the one listing that adds grant-reached documents.
- **Unproven address.** A person whose session proved nothing gets the plain 404 for a document
  they reach only through a course (`names_unproved` looks at `job_shares` only), the same as a
  stranger, so a course's membership is not revealed.
- **Who sees addresses.** The owner, on the People section and on the document's share page.
  A grantee sees no address; the review record keeps its rule.
- **Money.** A grantee's re-read is the owner's (`reread.read_equation`, `job.user_id`).
- **Logs.** Ids, the right and a category, never an address.
- **Tests.** `tests/test_job_shares.py` (the course actors in the matrix of every job route; the
  setting off; moved out; expired; unproven; the limit; erasure), and the new routes are in the
  CSRF list of `test_web_auth.py`.

### Headers and the served document

Every response carries (`web/security.py`, `test_audit_headers.py`): a Content-Security-Policy
with `script-src 'self'` and `style-src 'self'` and no `unsafe-inline`; `frame-ancestors
'none'` and `X-Frame-Options: DENY`; `X-Content-Type-Options: nosniff`; `Referrer-Policy:
same-origin`; a Permissions-Policy that turns off camera, microphone, geolocation and payment;
Cross-Origin-Opener-Policy and Cross-Origin-Resource-Policy `same-origin`; `Cache-Control:
no-store` except for `/static/` (public files: a year for names that carry a hash or a version,
an hour with an ETag for the rest, `web/assets.py`) and the demo and showcase pages (an hour with an
ETag, the same for everyone); and, in production, HSTS. That includes error pages, the 413
for an oversized body, the 500 page, redirects, `HEAD`, 404s from the static route and the
sandboxed document.

The converted document (`/view`, `/download`, `/demo`) is served under `sandbox;
default-src 'none'; img-src data:; style-src 'unsafe-inline'`: it cannot run scripts, submit
forms or read the app's cookies even if its markup were hostile. The downloaded file is
opened elsewhere without that header, so it is also built to be inert on its own: no script,
no external resource, no event handler (below). `test_audit_browser.py` loads a document that
does contain a script, an inline handler, a `javascript:` link and a form in Chromium and checks
that none runs, the cookie is unreadable and the form does not submit; it also shows that a
script injected into an app page is refused by the policy.

### Uploads and abuse limits

| Limit | Value | Where |
|---|---|---|
| Request body, any route but the upload | 1 MiB, cut off while streaming | `RequestSizeLimitMiddleware` |
| Upload size | `MAX_UPLOAD_MB` a file converted at once, `MAX_LARGE_UPLOAD_MB` a file kept for choosing its pages and the whole request; checked while streaming, never spooled to disk (a Word or PowerPoint file is written to a private temporary directory by the converter for the seconds it takes: below) | `web/uploads.py` |
| Pages per upload | `MAX_PAGES_PER_JOB` converted at once, `MAX_SOURCE_PAGES` for a file kept for choosing its pages; the quota counts only the pages converted | the probe, before quota or model |
| Page size | 5000 pt a side | probe |
| Uploads in progress | 3 per instance, 1 per person; each is held once while it is read and twice more by the database driver when it is stored, so at most about 900 MB at the largest size (`MAX_LARGE_UPLOAD_MB`) | `UploadGate` |
| Stored bytes per person | `STORAGE_PER_USER_MB` (300, invited) or `STORAGE_OPEN_TIER_MB` (250, open tier): everything they have stored (the uploaded file, whether a PDF, a LaTeX source or a Word file, or the PDF made from a PowerPoint or Word file; crops, results, kept large files) that is not past its deletion time, counted in the same transaction as the job with the person's row locked, so two uploads cannot both pass; a new upload that would go over is refused (413) with how much is used and to delete documents. The old worst case was 2.2 GB a person | `web/storage.py`, `web/intake.py`, `web/pending.py` |
| Stored upload bytes, whole service | `STORAGE_GLOBAL_MAX_MB` (2000): over it new uploads get a plain 503 before the body is read, and `/healthz/ops` goes 503 (`/admin/health` names `storage`), until the hourly purge has deleted enough | `web/storage.py`, `routes/jobs.py`, `web/health.py` |
| Files in one upload | 30 for invited people and pilots, 10 for an account made by open sign-up (`access.files_per_upload`, also the cap on documents waiting or converting); the request, files together, at most `MAX_LARGE_UPLOAD_MB` (100); each file after the first counts as an upload for `upload_user`, and a file that is refused (or a part that is not started) gives its count back, so the per-person rule counts accepted files only while the per-address `upload` rule stays on requests; the probes of one request share 120 s | `web/uploads.py`, `web/access.py`, `routes/jobs.py` |
| Zip of documents (`FEATURE_BATCH_ZIP`) | The zip rules of LaTeX source (20 MB, 500 entries, no links, absolute or `..` paths, nested zips, EPS or SVG, an extension allowlist) with one unpacked budget per request (twice the upload limit, shared by all its zips), the documents read one at a time and a PDF over the upload limit refused unread (docs/web.md, "memory, per request"); a member that does not read, or a header that lies about its size, is a refusal; each document is then held to every control an upload has; the zip counts once for the upload rate limit | `web/batch_intake.py`, `web/archive_intake.py` |
| Large files kept for choosing their pages | 2 per person, up to 100 MB and 500 pages, deleted after `RETENTION_HOURS`; their parts are held to the page quota and the caps below | `web/pending.py`, `web/intake.py` |
| LaTeX source (`FEATURE_LATEX_SOURCE`) | A `.tex` file or a zip of at most 20 MB, 100 MB unpacked, 500 entries, 50 MB a file, expansion at most 200 times, depth 8; no symlinks, absolute or `..` paths, encrypted members, nested zips, EPS or SVG; an extension allowlist; the lint; checked again in the conversion child; LaTeXML in the sandbox below | `web/archive_intake.py`, `source/intake.py`, `source/lint.py`, `source/convert.py` |
| Zip of ready documents | 25 documents and 80 MB, in memory | `web/bundle.py` |
| Answers to an upload of several files | one row per upload, names and numbers only, kept 1 hour, deleted with the person; readable by its owner only (404 for anyone else) | `web/upload_result.py`, `ops.retention.purge_upload_results` |
| Word and PowerPoint files of one upload | their conversions share 180 s (`OFFICE_BUDGET_S`); the rest are refused with a reason | `routes/jobs.py` (`_place_files`) |
| Sample document | one per person, outside the quota, the spend and the caps; `sample` rate rule 10 per 10 minutes per address | `web/sample.py` |
| Probe children | 30 s together (two thirds to the `move` child, which writes the PDF with its structure tree moved off the catalog, the rest to the page checks), 768 MiB address space (the move child: the file plus 8 times its size), minimal environment | `inspect_upload` (an upload), `inspect_pdf_isolated` (a cut part), `pdf_probe` |
| Conversion child | The whole conversion, in its own process and process group: `CONVERSION_MEMORY_MB` (3072) plus twice the PDF of address space, CPU time 4 times the job's time limit, no core file, killed at the job's time limit, on cancel or shutdown, dies with the web process; minimal environment (no keys, no database URL), model requests and every database write made by the parent; a crash fails that job at once (`conversion_crashed`, `conversion_oom`) | `convert_isolated`, `conversion_child` |
| Word and PowerPoint (T3-30) | File checks in a child with a minimal environment and a 768 MiB cap (a ZIP of more than 3000 entries, 500 MB unpacked or an entry over 250 MB is refused unopened: with the 100 MB upload limit that is the same room for compression as the 200 MB and 30 MB were; the sizes are read from the ZIP's directory, nothing is unpacked to check); LibreOffice in its own session and process group with 2 GiB address space, CPU, output-size and open-file limits and `OFFICE_TIMEOUT_S` (90 s) then killed; one conversion at a time per instance; the PDF it makes is probed like any upload | `convert_office_isolated`, `office_convert` |
| Daily pages per person | `PER_USER_DAILY_PAGE_QUOTA` (invited), `OPEN_TIER_DAILY_PAGE_QUOTA` (open tier); not given back when a job fails, except a file the conversion finds is only scans or handwriting (the upload refuses it uncounted when its probe can tell), and a document canceled before it began | `web/quota.py`, `web/access.py`, `web/worker.py` |
| Model reads from review per person per day (open tier) | `OPEN_TIER_DAILY_REREADS`, counted before the read and given back when it reads nothing | `web/quota.py` (`try_consume_reread`, `give_back_reread`), `web/reread.py` |
| New accounts (open sign-up) | `MAX_NEW_ACCOUNTS_PER_DAY` a UTC day for the service, not given back when an account is deleted; 5 an hour per address; an address deleted today comes back with the day's pages, reads and place already used (a keyed hash of the address, kept to the end of the day) | `web/quota.py` (`try_take_signup`), `web/abuse.py` (`signup`), `web/tombstones.py` |
| Spend holds of a dead process | Recorded per hold (`spend_holds`) and given back by job attempt when a lease runs out (a later attempt's holds stay; a hold with no attempt, made by a re-read or by 0.5.26, only by age) and by age at start-up | `web/spend.py` (`release_holds`), `web/worker.py` |
| Waiting or running documents per person | 30 for invited people and pilots, 10 for an account made by open sign-up (`access.files_per_upload`) | `web/intake.py` (every route that makes a job: the upload and the parts of a large file) |
| Kept documents per person | 40 (the sample document does not count) | `web/intake.py`; "Keep for 7 days" (`routes/job_settings.py`) refuses with a 429 page when it would exceed it |
| Daily and per-job model spend | `DAILY_SPEND_CAP_USD`, per-job caps | `web/spend.py` |
| Daily spend of open-tier accounts | `OPEN_TIER_DAILY_SPEND_CAP_USD`, a pool inside the daily cap, held and settled by the same conditional UPDATE; their queued jobs wait when it is spent | `web/spend.py`, `web/worker.py` |
| Tries again of one document | 3 | `web/retry.py`; "Try again" never touches the page quota, the job's spend caps cover all tries |
| "Try again" requests, per address / per person | 20 / 10 per 10 minutes | `web/abuse.py` |
| Regions added to a document (T3-5), per person | 60 per 10 minutes; at most 30 added per document | `web/abuse.py` (`edit_region`), `web/page_edits.py` |
| Model reads from the review (an equation marked on a page, a table cell), per person | 20 per 10 minutes, one at a time, under the job's and the day's spend caps | `web/abuse.py` (`reread`), `web/reread.py` |
| Sign-in starts, per address | 10 per 5 minutes | `web/abuse.py` |
| Emailed sign-in links, per target address (off) | 3 per 15 minutes, whoever asks | `web/abuse.py` (`email_link`) |
| Sign-in callbacks, per address | 20 per 5 minutes | `web/abuse.py` |
| Uploads, per address / per person | 30 / 15 per 10 minutes | `web/abuse.py` |
| Zip downloads, per person (`/app/download`, `/courses/{id}/download`, `/app/batch/{id}/download`, `/account/export`: one allowance for the four) | 15 per 10 minutes | `web/abuse.py` (`zip_user`), counted in `routes/bundle.py` |
| Cron route, per address (every call counts, so wrong tokens are limited too) | 10 per 5 minutes | `web/abuse.py` |
| Analytics relay `/m/` (only with `ANALYTICS_ENABLED`), per address | 300 per 10 minutes | `web/abuse.py` (`analytics`) |

A zip build loads every ready document of the person and builds each one's files, which takes a
minute or more for a large set; 15 in 10 minutes is more than anyone downloads by hand (the
upload rule's size). The count is taken when the build starts and is not given back when the
build fails or answers 409 ("nothing ready"): the work was already done, so refunding would
let a script repeat a failing build without limit. A HEAD request builds nothing and does not
count. The refusal is a 429 page that says how long to wait (`Retry-After`). The single-document
project and source zips (`routes/jobs.py`) build one document's files and are not on this rule.

Compression and BREACH (`web/security.py`, `CompressionMiddleware`): text responses over 1 KB
are gzip-compressed when the browser asks, but never a page that printed the CSRF token
(`deps.csrf_token` marks the request `carries_secret`), so a page that holds a secret next to
text an attacker can influence is never compressed. That leaves the signed-in form pages
(including the review screen) uncompressed. Downloads (`Content-Disposition: attachment`),
streamed answers (no `Content-Length`) and answers over 8 MiB are passed through unchanged.

The rate limit is on by default and production refuses to start with `RATE_LIMITS_ENABLED=false`. It is in memory, per instance: with two instances the allowance is doubled, and a
restart forgets it. It is a seatbelt for a few people, not a flood defence. The address is the
entry `TRUSTED_PROXY_HOPS` places from the right of `X-Forwarded-For` (1 with Railway's edge alone, which is production; 2 if another proxy such as Cloudflare's sits in
front as well); entries further left are written by the client and never
believed. **If this is set wrong the limits are shared by everyone or by no one**.
Two checks help catch it. At run time, an `X-Forwarded-For` with more than
`TRUSTED_PROXY_HOPS + 1` entries logs `proxy_hops_unexpected` once per process (the two counts,
never an address): a proxy is missing from the setting, or a client is forging the header. And
`readablestem ops launch-check` lists `TRUSTED_PROXY_HOPS=0` in production, which makes every
visitor share the platform's address. Launch-check runs from the repo and the settings, so it
cannot see the live header; the log line is the only live check.

### Running uploaded TeX (sandbox)

A `.tex` file is a program, so a LaTeX upload (the switch is `FEATURE_LATEX_SOURCE`; production's value is in `src/readablestem/ops/production.profile.toml`)
runs LaTeXML only inside `core/sandbox.py`: bubblewrap with a minimal read-only root (no
application, no `/home`, `/proc/1/environ` hidden), the project mounted read-only and one output
folder writable, a new network namespace (no network), a new pid namespace that dies with the
caller, an empty environment, a seccomp filter (`core/seccomp.py`: `ptrace`, `mount` and the new
mount API, `unshare`, `setns`, `clone` with namespace flags, `keyctl`, `bpf`, `perf_event_open`,
`userfaultfd`, `io_uring_*`, `kexec_*`, module loading, `process_vm_*` answer EPERM; `clone3` answers
ENOSYS; x86-64 and arm64 only) and `prlimit` caps. **What is capped, exactly:** address space
(512 MB for LaTeXML), CPU time (120 s), the size of any one file (50 MB) and open files (256) are
limits **per process**. The sandbox joins its cgroup before it starts bubblewrap, so when the
container delegates a cgroup v2 (the probe says `sandbox_cgroup=ok`) the memory limit (512 MB) and
the pids limit hold for the whole tree. Without one, the total is bounded by arithmetic: at most 4
tasks (LaTeXML needs 3, measured: the sandbox's init, `prlimit` becoming perl, perl; counted inside
the sandbox's own user namespace on kernels from 5.14, else as this user's tasks now plus 4) times
512 MB of address space each (a 29-page equation-heavy document needs between 256 and 384 MB), and
one source conversion runs at a time on the machine (`sandbox.exclusive`, a file lock), so the
bound is 4 x 512 MB = 2 GB for the whole server. `ops sandbox-probe` prints it as
`sandbox_total_bound_mb` (the cgroup's limit, else tasks x address space) and, with
`--require-latexml`, fails when it is over `SOURCE_SANDBOX_MAX_TOTAL_MB` (2048). **Residual:** address
space is more than memory in use, so the bound is loose, and it can only be approached by code that
runs inside LaTeXML's Perl first (a LaTeXML bug); the container's memory limit and the host's OOM
killer are what is left behind it. The caller kills the group at a wall-clock limit
(120 s) or when the output folders and the program's log pass 200 MB. Where bubblewrap cannot start (no unprivileged user namespaces, as on Railway) the second backend
("Landlock backend" below) is used; where neither can, the run is refused: there is no unsandboxed
fallback (a plain child of the web process shares its user, so it could read the web process's
files). Whether the platform allows it is checked on the deployed
image by `readablestem ops sandbox-probe` (docs/operations.md, "Sandbox probe"; the web process also runs it at start-up and LaTeX source is
refused with a 503 unless it passed, `web/sandbox_status.py`); a FAIL there means
LaTeX upload must stay off. In production (2026-11-04) the probe passes on the Landlock backend, so `FEATURE_LATEX_SOURCE`
is on; `FEATURE_BEAMER_SOURCE` and `FEATURE_BATCH_ZIP` stay off until real decks and course sources
have been tried. `FEATURE_WORD_SOURCE` (off) puts pandoc on an uploaded Word file: it is given a rebuilt working copy and never the upload (`source/docx_package.py`), runs under the same sandbox and lock, with `--sandbox` and limits of its own, and each of a zip bomb, a member name that leaves the package, an outside reference in a relationship, a macro part, an embedded object and an XML entity is refused or made inert before pandoc sees the file (`tests/workflows/test_wf49_hostile_input.py`). The residual risks below, and under "Residual risks, accepted for the beta", still hold.

**Landlock backend** (`core/landlock_exec.py`, `core/sandbox.py`; `tests/test_sandbox_landlock.py`).
Chosen automatically when bubblewrap cannot start (`sandbox.backend()`; `READABLESTEM_SANDBOX_BACKEND`
= `bwrap` or `landlock` limits the choice, for tests and the probe) and gated by the same probe. It
has no mount, pid or network namespace, and the program is the same user as the web app. What holds
is a launcher run as `python -I -S` in a process of its own: a supervisor that forks the program
and, in the child, in this order: closes every inherited descriptor, builds a Landlock ruleset that
handles every filesystem right of the kernel's ABI, sets `no_new_privs`, applies
`landlock_restrict_self`, installs the strict seccomp filter, sets the rlimits and `execve`s with
exactly the environment named. **ABI 6 or later is required** (path rights, `REFER` and `TRUNCATE`
from 2 and 3, TCP bind and connect rules from 4, `IOCTL_DEV` from 5, and from 6 the scopes that stop
a signal or an abstract unix socket from leaving the sandbox); an older kernel leaves LaTeX source
off.

What the two layers cover:

- **Files (Landlock).** Readable and executable: `/usr`, `/bin`, `/sbin`, `/lib*` and the LaTeXML
  tree under them. Readable: the job's input folder, and of `/etc` only `ld.so.cache`,
  `ld.so.conf(.d)`, `alternatives`, `perl`, `texmf`, `xml`, `fonts`, `ImageMagick-6` and `-7`, and
  `/var/lib/texmf` (what Perl, TeX and ImageMagick read; `sandbox._SYSTEM_FILES`). Readable and
  writable: the job's output folder and a private scratch folder (`HOME` and `TMPDIR`; an
  environment value of exactly `/tmp` becomes it), made for the run and deleted after it. Devices:
  `/dev/null` read and write, `/dev/zero`, `/dev/urandom`, `/dev/random` read. Nothing else is
  readable or writable: not `/app`, not `/etc/passwd` or `/etc/shadow`, not `/home`, not another
  job's folder, **not `/proc` at all** (so not any process's `environ`, `mem`, `maps` or `fd`),
  not `/tmp`. The input folder cannot be changed and an input file cannot be hard-linked or
  renamed out of it.
- **Signals (Landlock scopes, ABI 6).** The program can signal only processes of its own sandbox
  domain, so not the supervisor and not the web process, by `kill`, `tkill`, `tgkill`,
  `rt_sigqueueinfo` or a pidfd; it cannot connect to an abstract unix socket outside it.
- **Network (seccomp, with Landlock's TCP rules behind it).** `socket` of every family,
  `socketpair`, `connect`, `bind`, `listen`, `accept`, `accept4` answer `EPERM`.
- **Other processes of the user (seccomp).** `ptrace` and `process_vm_*` (the base filter),
  `pidfd_open`, `pidfd_getfd`, `pidfd_send_signal`, `process_madvise`, `process_mrelease`, `kcmp`,
  `setpriority`, `ioprio_set` are denied; `prlimit64`, `sched_setscheduler`, `sched_setparam`,
  `sched_setattr` and `sched_setaffinity` are allowed only on the caller itself (pid 0). Without
  these a program could `prlimit` the web process to one second of CPU, or to three open files,
  or idle-schedule it, with no signal at all (the review's probe `basic.pl`: the web process's
  `PR_SET_DUMPABLE=0` does not stop a same-user `prlimit`).
- **Memory and disk outside the counters (seccomp).** `memfd_create`, `memfd_secret`, System V
  shared memory, message queues and semaphores (`shm*`, `msg*`, `sem*`), POSIX message queues
  (`mq_*`) are denied, as is `execveat` with `AT_EMPTY_PATH` (running an open file, such as one
  the program wrote): the review's anonymous 1.4 GB in two seconds and four 256 MB System V
  segments that outlive the sandbox, and a program written to disk and run, are closed. `/dev/shm`
  and `/tmp` are not granted by Landlock. `fallocate` is denied too (with `FALLOC_FL_KEEP_SIZE` it
  reserves gigabytes of blocks with a size of 0, which `RLIMIT_FSIZE` and a size count miss; it
  was not needed by any fixture). The budget counts the larger of size and blocks for every file,
  files unlinked while still open (`sandbox.deleted_open_bytes`) and deleted files still mapped
  (`deleted_mapped_bytes`, from `/proc/<pid>/maps`), and the number of entries in the writable
  folders is capped (`Limits.max_entries`, 5000); the job's folders are removed after the run.
- **File metadata (seccomp).** `chmod`, `fchmod`, `fchmodat(2)`, `chown`, `fchown`, `lchown`,
  `fchownat`, `utime`, `utimes`, `futimesat`, `utimensat` and the extended-attribute setters
  answer `EPERM`: Landlock (to ABI 8) does not govern them, and the user owns the uploads volume.
- **Process control (seccomp).** `setsid` and `setpgid` are denied, so a program cannot leave its
  process group to outlive the kill; `landlock_*` are denied once the launcher is done with them.
  The launcher is the subreaper of what the program starts, watches the pid of its caller (not
  `PR_SET_PDEATHSIG`, which fires when the starting *thread* exits) and takes the group down when
  it is gone, and kills what the program leaves behind when it exits.
- **Zombies and pid 1.** On a stop (the caller's deadline or its death) the supervisor kills and
  reaps the program's whole tree itself (`SIGTERM` to the supervisor first, the group kill is the
  backstop), so nothing is left behind by the sandbox; the supervisor's own exit status is
  collected by its caller, or, when the caller was killed, by pid 1. The image's ENTRYPOINT is
  `tini` so that pid 1 reaps (docs/deploy-railway.md): without an init the web app is pid 1, and
  each caller crash leaves one defunct launcher behind. A hostile document cannot make more
  than that: it can cause a conversion child to be killed at its deadline, and no more.
- **Keys.** The web process and the conversion child call `PR_SET_DUMPABLE=0` at start
  (`sandbox.make_undumpable`), so even a same-user process that could open `/proc` could not read
  their `environ` or memory; the probe checks the property (`dumpable0_protects_environ`) and that
  the program's own environment holds only what the caller named.
- **A busy machine.** The supervisor (not the program) watches the user's task count: when it
  is at the `RLIMIT_NPROC` limit while the program has not used its own allowance, what filled
  the room is not the program, and if the program then ends in failure the supervisor makes a
  marker file in a folder no grant covers; the conversion fails as `source_busy` ("The server is
  busy ... Try again"), not as a bad document. Nothing the program prints or exits with is read:
  a document that prints "Resource temporarily unavailable", or a program that hits its own task
  limit, is an ordinary failure.
- **Limits.** `RLIMIT_AS` 512 MB per task, CPU, file size, no core, 256 files, and `RLIMIT_NPROC`
  set to the user's tasks at that moment (**as the kernel counts them**: the launcher finds the
  count by asking `fork_fits`, a search for the smallest limit under which a throwaway child's
  fork works, because the kernel counts every task of the user in the user namespace, including
  ones this container's `/proc` does not show; reading `/proc` undercounted on Railway and made
  every fork fail, see docs/deploy-railway.md) plus 2 (what LaTeXML needs: one task, the program,
  measured on every fixture: peak 2 with the supervisor) plus 2 of slack, because the web app's
  own threads come and go meanwhile and the limit counts them. One conversion at a time (the
  `flock`); the caller kills the whole group at the wall-clock limit, the output budget or the
  entry cap.
- **The program's own task count is bounded by the supervisor, not by the limit.** `RLIMIT_NPROC`
  is worked out from the user's tasks when the program starts; if other tasks of the user exit
  afterwards, the limit gives room the program was never meant to have (a program waiting for that
  made 411 children). The supervisor therefore checks the program's tree every 0.05 s and, over
  the allowance (`Limits.task_bound`), writes the step `over_tasks`, kills and reaps the tree and
  ends; the caller's poll (0.1 s) checks the same as a backstop (`Outcome.over_tasks`). The probe
  checks it (`sandbox_task_growth`: 120 threads exist while the limit is worked out and go a
  second later, then the program tries 60 children). So the task count that `sandbox_total_bound_mb`
  assumes holds after the next check, not within it: in the 0.05 s before the supervisor looks, a
  program that has been waiting for that room can make as many tasks as the room allows (the
  review's probe: 411), each limited to 512 MB of address space and, together, to the group memory
  poll's 768 MB; they are killed and reaped at the check. This is a residual of the Landlock
  backend (a cgroup's `pids.max` has no such window).
- **Worst case for memory, without a cgroup.** At most 4 tasks (`Limits.task_bound`) times 512 MB
  of address space is 2048 MB, which is what `ops sandbox-probe` prints as
  `sandbox_total_bound_mb` and, with `--require-latexml`, **fails on** when it is over
  `SOURCE_SANDBOX_MAX_TOTAL_MB` (2048). It is a hard bound on what the kernel will map, but not on
  what is touched in a short time: every 0.1 s the resident memory of the program and its
  descendants is added up and the group is killed over 768 MB (`sandbox_group_poll_cap_mb`), so
  between two polls the four tasks can touch what native code writes in 0.1 s (memory bandwidth
  is some GB/s, so up to the 2 GB of address space within a few polls is possible) before the
  kill. The container's own memory limit and the host's OOM killer are what is left behind that.
  Under a cgroup the bound is the cgroup's limit and none of this applies. The native code
  that makes the burst fast is the loader residual below ("The dynamic loader can run a
  file the program wrote").
- **Why it did not start.** When the Landlock backend is refused, the launcher reports which
  setup step failed as a fixed code and the errno's name, through a pipe the program never has
  (close-on-exec) and a file in a folder no grant covers. The supervisor's own checks have codes
  too (`caller_gone`: its parent is not the process that started it, `supervisor_gone`,
  `count_tasks`: `/proc` could not be read to work out the task limit, `launcher_exception`: a bug
  in the launcher), so no failure ends silently. The launcher does not assume anything about its
  caller's pid: the web process can be pid 1 in a container. If the subreaper right is refused, the
  process group is killed instead (the program cannot leave it). The step codes: `abi_below_min`, `chdir`, `fork`,
  `landlock_create_ruleset`, `landlock_add_rule:<exec|read|write|files_rw|files_read>`,
  `no_new_privs`, `landlock_restrict_self`, `seccomp_install`, `prlimit_<as|cpu|fsize|core|nofile|nproc>`
  or `exec` (`sandbox.backend_failure`). Only text of that shape is read; nothing the program
  prints or exits with can set it. The probe shows it as `landlock_step=`, `landlock_errno=` and
  `landlock_exit=` (`landlock_step=no_report` when the launcher ended without naming a step,
  `not_tried` when bubblewrap worked first) and tries each call the launcher needs once in a
  throwaway child that inherits this container's own seccomp filter: `can_landlock_create_ruleset`,
  `can_landlock_restrict_self`, `can_no_new_privs`, `can_seccomp_syscall`, `can_seccomp_prctl`
  and `can_prlimit_self`, each `yes` or `no` with `can_<name>_errno=`. All are information: they
  change nothing about what the sandbox allows or what the probe requires, and they go to the
  log line and to `/admin/health` with the other checks.
- **Probe.** `backend=bwrap|landlock`, and from inside the sandbox that `/etc/passwd`,
  `/etc/shadow` and `/app` cannot be read, `/proc/1/environ` and the parent's are unreadable, a TCP
  connect fails, nothing beside the job's folder can be written, a denied call answers `EPERM`
  (including `socket`), the group memory cap kills, and `dumpable0_protects_environ`; PASS needs
  all of it and the total bound.

What neither covers (residual risks of this backend, which a platform without user namespaces
leaves):

- **The dynamic loader can run a file the program wrote.** Landlock does not check `PROT_EXEC`
  mappings, and the kernel needs the right to execute the loader (`/lib*/ld-linux*`) to start
  any dynamically linked program (granting `EXECUTE` only on Perl makes Perl itself fail with
  `EACCES`), so `ld.so /out/file` runs native code. Not mitigated: it is the same ruleset and
  filter as for Perl, so it reads nothing Perl cannot and makes no call Perl cannot; the output
  folder has no execute right, so the file cannot be executed directly. This is also what
  makes the memory burst above fast: native code (not Perl) is what can touch gigabytes
  within one 0.1 s poll, so the burst figure under "Worst case for memory" and this
  residual are one risk, bounded by the address-space cap per task and the container's
  memory limit, not by anything that could stop the first poll.
- **Same user, same pid and network namespaces.** There is no namespace between the program and
  the web process. What keeps it out is the ruleset (no `/proc`, no files of the app), the
  scopes, the filter's denial of every call that names another process, and
  `PR_SET_DUMPABLE=0`. A flaw in Landlock, in seccomp, or a call that reaches another process of
  the user and is not on the lists above would be met by a program that is not otherwise
  contained. The list is a deny-list of what was found by review, not an allow-list: a system
  call that is new in a later kernel is allowed until it is added.
- **The network is closed by seccomp** (no network namespace): a socket by a call the filter does
  not list could connect out; Landlock's TCP rules back it up for TCP only.
- **Metadata is visible.** Landlock does not restrict `stat`, so the program learns that a file
  exists and its size, owner and mode, though it cannot read it; directory listings are denied.
- **Memory is bounded by address space and a poll, not by a cgroup** (above).
- **Disk is bounded by a poll** too: the output budget (200 MB, 50 MB a file, 256 files open,
  unlinked files counted) is checked every 0.1 s, so a burst can pass it by what the disk writes
  in that time; the filesystem's own free space is behind it.
- **Other users' data on this machine** is out of reach by the file rules, but the machine's
  own kernel is shared: a kernel vulnerability is outside every layer here.

What each layer is for, and what is tested (`tests/test_source_escapes.py` runs these through the
real sandbox, on both backends, with the lint switched off):

| Layer | Stops | Not relied on for |
|---|---|---|
| Zip rules (`web/archive_intake.py`) | a bomb, a path that leaves the folder, a link, a device, a nested zip, a file kind that is not on the list | what is in a `.tex` file |
| Lint (`source/lint.py`) | the plain forms: `\write18`, `\openout`, `\input{|...}`, `\directlua`, absolute and `..` paths | anything: `\catcode` and `\csname` rebuild any command |
| The conversion child (`web/conversion_child.py`) | keys and database address (not in its environment), runaway memory and CPU of the reader | TeX: it runs below the child, in the sandbox |
| The sandbox (`core/sandbox.py`) | reading a file of this machine (`/etc/passwd`, `/proc/1/environ`, a file of the web app, a link out of the project), writing outside its folders, running a program, the network, running for ever, using all memory or disk | a platform that forbids user namespaces: then the probe fails and the switch stays off |

Tested closed: `\input` of an absolute path, of `/etc/passwd`, of `/proc/1/environ` and of a
relative path out of the project; a symlink in the project; a `\catcode` and a `\csname` rebuild
of `\input`; `\write18`; `\openout` outside the output folders and into the read-only project; a
document writing a forged `doc.xhtml` into step one's output; `\input` of a URL with a local server
listening; an infinite loop and an `\openin` loop (the time cap); a runaway macro (the memory
cap); runaway output (the output cap). Each step's output folder is separate: step two reads
step one's read-only.

### Rotating the session secret

`SESSION_SECRET` signs the session cookie. To change it without signing everyone out:

1. Generate a new value (`python -c 'import secrets; print(secrets.token_urlsafe(48))'`).
2. Set `SESSION_SECRET_PREVIOUS` to the old value (several, comma-separated, if rotating
   again before step 4), set `SESSION_SECRET` to the new one, and redeploy. New cookies are
   signed with the new secret; a cookie signed with a listed old one is still accepted, and is
   re-signed the next time the session changes. Production refuses an entry shorter than 32
   characters.
3. Wait 7 days (the cookie's lifetime), after which no cookie signed with the old secret is
   valid anyway.
4. Remove `SESSION_SECRET_PREVIOUS` and redeploy.

Leaked secret: skip the wait. Rotate with `SESSION_SECRET_PREVIOUS` unset, so every session
ends. The secret is also the key of two HMACs that do not accept an old key: the upload
fingerprints in usage events (`web/events.py`, after rotation a repeat upload no longer counts
as the same file again) and the deleted-account tombstones (`web/tombstones.py`, a person
deleted before the rotation who signs up again the same day is no longer matched to the
earlier use). Both are only statistics and quota carry-over for that day.

`CRON_TOKEN` and the provider keys rotate by changing the variable on the service (and on the
scheduler that calls the route, if any); the token needs at least 32 characters in production.

A Word or PowerPoint file (T3-30) is handled the same way, with more care because
LibreOffice is far larger than MuPDF and, unlike it, reads files and not pipes. In a child
with no secrets in its environment (`web/office_convert.py`, `test_office_convert.py`,
`test_web_office.py`): the ZIP is checked before LibreOffice sees it (entry count, unpacked
size, encrypted entries, exactly one Word document or presentation, no macros, no DOCTYPE
or ENTITY declaration or UTF-16 in any XML part, and no relationship that points outside
the file except an ordinary hyperlink, because **LibreOffice fetches a linked picture's
address when it converts**: tested with a listening socket, and refused before it can); then
LibreOffice runs headless with macros off, links never updated and an unreachable proxy for
every protocol (a second line of defence: with the check skipped, the socket still sees no
connection), a private profile in a private directory that is removed afterwards, resource
limits, and its process group killed at the timeout. The upload exists on disk, in a
directory only the child can read, for the seconds the conversion takes (LibreOffice cannot
read from a pipe); the container's file system is not kept across restarts. Hostile files end in a category,
never an exception or a hang; byte-mutated files never escape as another exception. The PDF
that comes out is probed like any upload, and only it is stored.

The PDF is opened first in a child process (`python -m readablestem.web.pdf_probe`) that has no
secrets in its environment, caps its own memory and is killed at its timeout; MuPDF is C code
reading bytes from the internet and is never run in the web process on first contact. The
conversion that follows is run the same way (`web/isolated_convert.py`, `web/conversion_child.py`): a
file that passes the probe and still crashes, exhausts memory or hangs MuPDF in a later step
fails that one job and nothing else, where it used to take the whole web process (every session,
the worker, and again on each retry) down. The child has no API key, no database URL and no
token; it asks the parent for model requests and progress over a socket, and what it sends is
JSON and bytes that the parent validates and never unpickles. The parent kills it at the job's
time limit, when the job is deleted or taken over, and at shutdown.

An empty environment is not enough on its own: the child runs as the same user as the web
process, and `/proc/1/environ` (tini, the image's pid 1, is not made undumpable) and the web
process's own environ hold the keys. So every child that parses uploaded bytes (the PDF probe,
the outline, part and page-move children in `web/uploads.py`, the page images, the conversion
child, the Word check and LibreOffice's child) is started through `sandbox.confined`: the
Landlock launcher of the LaTeX sandbox (`core/landlock_exec.py`) with the parser seccomp filter
(`core/seccomp.py`, `program(parser=True)`). Under it the child reads and runs only the system
trees, the interpreter's folders, its own program and LibreOffice's install folder (wherever
`SOFFICE_PATH` puts it), reads the model folder, writes only a private folder that is removed
when it ends, cannot read another process's environ or memory (Landlock's scope: a
process outside its domain), cannot open a socket other than AF_UNIX, cannot use the calls that
act on another process (pidfd, `process_madvise`, `kcmp` and the like), and from Landlock ABI 6
cannot signal a process outside its domain. LibreOffice's child may also make a Unix socket in
`/tmp` and nothing else there: LibreOffice puts its single-instance pipe there whatever `TMPDIR`
says and will not start without it; the parent removes it afterwards, and the profile names
LibreOffice's build so that it does not restart itself and trip over its own pipe
(`web/office_convert.py`, `_build_id`). What the child starts itself (the layout probes,
LibreOffice, the LaTeX sandbox of a source job) inherits all of it. A child that runs too long
or is cancelled is stopped through its launcher (`sandbox.stop`: SIGTERM, which the launcher
answers by killing and reaping everything the program started; then SIGKILL to the group as the
backstop), so nothing it started is left behind. Railway has no user
namespaces, so bubblewrap is not used here; Landlock and seccomp are what the deployed kernel
has (the probe passed on the Landlock backend, 2026-11-04). `ops sandbox-probe` starts such a
child and fails when it can read `/proc/1/environ` or this process's environ
(`pid1_environ_readable`) or open an INET socket (`parser_child_inet_socket`); a machine without
Landlock or seccomp starts the child unconfined, as before, and fails the probe.
`tests/test_childenv_limits.py` checks the same from a test.

So a compromised child can do what a conversion of that document could: ask for requests under
the job's spend caps (only models the deployment is configured with, only the steps' own
schemas, a bounded number of requests, bounded frames), and return a result; and it can read
what the system trees, the interpreter's folders and the model folder hold (no keys are kept in
files). The exposure that remains is the model request itself (a compromised child could choose
its text and images) and what is listed under "Residual risks, accepted for the beta".
`test_audit_uploads.py` feeds it a decompression bomb, a page tree that points at itself, a
page count that lies, a page a million points wide, a stream length past the end of the file,
truncated and garbage files, and files that are not PDFs; each ends in a category, never an
exception or a hang. File names are reduced to a plain base name (control and bidi
characters dropped, 200 characters), are shown only to their owner, escaped, and never reach
a header or a log.

### Pixel budget

A small file can hold a huge picture: a one-color canvas of 20,000 x 20,000 pixels is a few
hundred bytes in a PDF and takes seconds and hundreds of megabytes to decode. Every place
that decodes an image reads its width and height first (the PNG or image header with Pillow,
the PDF object's `Width` and `Height` with MuPDF) and does not decode one over
`core.images.MAX_IMAGE_PIXELS` (40 million): the layout step treats it as "not plain" and
keeps the picture, the figure and image-page steps leave the image as it is, and the docx
export and the proof replay skip it. The sites are `pipeline/layout/figures.py`,
`pipeline/image_page.py`, `pipeline/image_page_check.py`, `pipeline/figure_images.py`,
`pipeline/export_docx.py`, `source/figures.py`, `models/images.py`,
`models/math_readers/local_reader.py`, `proof/replay.py` and `eval/invented/figures.py`; new
code opens images through `core.images.open_within_budget`. In the layout step a page's
picture list is read once per document (a picture shown on every page is decoded or hashed
once, not once per page), and the time spent decoding is summed against `DECODE_BUDGET_S`
(30 s); over it the job fails with `image_too_large`. The upload probe refuses a PDF whose
embedded picture is over `MAX_UPLOAD_IMAGE_PIXELS` (100 million, above a 600 dpi A3 scan)
with the same code (422), before any quota is spent.

### Content budget

A page's drawing instructions are compressed in the file and inflated every time MuPDF
reads the page, and every step that reads it (the upload probe's text pass, the layout,
the crash probe, the tagged-structure and page-type reads) parses all of them again. A
260 KB file can hold a page that inflates to 256 MB: before the budget it took 6.8 s of the
upload request and 24 s of the worker, and the time grows with the inflated size.
`core/content_budget.py` counts, before anything parses a page, how far each page's content
inflates: its content streams (one or an array) and every stream they draw (form XObjects,
tiling patterns, Type3 glyph procedures, annotation appearances, followed through their
resources; a stream drawn twice on a page counts once, a stream shared by pages once for the
document, and forms that draw each other in a loop are followed once). Each stream is read
through MuPDF's own decoders, so every filter MuPDF applies counts (Flate, LZW, RunLength,
ASCII85 and ASCIIHex, chains of them, and the decryption of a file with only an owner
password), and its output is skipped in 1 MB steps and never kept: counting stops one byte
past the budget. The object streams are counted the same way, from the cross-reference
entries alone, before the page tree is read, since reading it loads them.

The budgets are 32 MiB for a page and 128 MiB for a document, about ten times the largest
measured in the development corpus on 2026-11-11 (3.0 MiB on a page, 9.9 MiB in a document;
the reasoning is beside the constants). Over either, the upload probe refuses the file with
`content_too_large` (422), before any quota is spent (the 256 MB page is refused in 0.36 s,
most of it the child process starting). `layout.analyze` checks the pages it is given the
same way before any step reads them, so a job, `readablestem convert` and the evals stop
with the same code whatever the file passed before, and a PDF figure of a LaTeX project over
the page budget is left without a picture (`source/figures.py`).

**What a file's links and structure tree may cost** (`core/structure_move.py`,
`core/structure_bound.py`). MuPDF reads a page's `/Annots` when it loads the page, and an array
that is an object of its own and shared by many pages is read again for each of them. A page that
lists more than 5,000 annotations, or the 100 largest pages together more than 50,000 (a shared
array counted for each page that names it), is refused with `too_many_links` (422), before a page
is loaded; a real course file had at most 165 on a page and 22,844 in a document (321 of the 400
census files, 2026-12-05).

MuPDF also does structure work for every page it runs when the catalog has a `/StructTreeRoot`:
it looks a marked-content number up in the tree, finds the element again at each change of the
marked element over the siblings before it in its parent's `/K`, and does the same for each form,
pattern cell, annotation appearance and soft-mask group it runs. That work is inside calls no
budget of ours can stop (a render, the text layer with its structure collected). Four reviews each
found another file of 1 to 40 KB that made it cost 8 to 34 s a page, and counting it (a table of
which key MuPDF walks with in each kind of stream) was never complete. The bound is that it never
happens: **MuPDF never runs a page of a file whose catalog has a `/StructTreeRoot`.**

- `structure_move.move` turns PDF bytes into bytes MuPDF may run: the catalog's tree is moved to
  the private key `RSStructTreeRoot`, the file is written (object streams and deflate, every
  object number kept, the `/ID` set before the write, so the same bytes for the same file), at
  most 4 times the upload's size (1 MB at least) and no more than the upload limit, over which
  the upload is refused as too large (the child's output is read no further than that), and
  the bytes are reopened to check that the
  catalog has no `/StructTreeRoot`, that MuPDF did not repair them and that every page is still
  there with its contents entry. A file MuPDF cannot write with object streams is written again
  from its original bytes without them. Where the check fails the file is read as untagged. A
  move whose memory runs out, while the file is opened, checked, edited or written, ends there:
  it is refused as too large and is not tried again without object streams (which holds the
  same objects); the child writes its answer line and the moved bytes one after the other, with
  no copy of the whole output, and the parent takes the bytes only from a child that ended with
  exit code 0. The pages are decided on the file as MuPDF has it once its object streams are
  loaded (the object check) and the pages counted, which is where a lost page tree is repaired;
  a file whose pages appear only when it is written is refused as having none, the safe
  direction. It never gives back the bytes it was given: a file with a password or with no page
  is refused, not passed on. No key a file carries is
  trusted: `for_pages` passes bytes through only where `move` made them in this process or the
  server vouches for them, and moves every other bytes, so a file that says it was moved, or that
  MuPDF repairs lazily and so reads its tree back from a later copy of the catalog, is moved like
  any other. Moving bytes moved before keeps the tree under the private key.
- The upload runs it in a child (`pdf_probe move`, with the checks that load no page) and stores the
  moved bytes, so the stored file, a part cut from it (`tagged_cut`, `pdf_probe.extract`, which
  carry the private key across `Document.select`), a review image, a conversion child and an
  evaluation all run moved bytes. The page checks of the upload's probe run on the move child's
  bytes (the file is moved once). The server keeps the digest of the stored moved bytes with the
  job (`blobs.moved_sha256`); where it opens them for a child (`db.upload_of`) and they still
  have it, the child is told (an environment variable the parent sets, never anything in the
  bytes) and reads them as they are. A child given any other bytes (a file stored before the
  record existed, a part, the CLI, a PDF figure of a LaTeX project, or stored bytes whose digest is
  not the record's) moves them itself, at the start of its work (`access.runnable`,
  `for_pages`), with the address space the upload's move child has (the probe's 768 MiB and 8
  times the file), and a child given vouched bytes has the probe's.
- The reader of the structure tree is ours (`pipeline/layout/stated.py`): it reads the tree from
  the private key with object reads only, and every loop over what the file controls (an element's
  `/K`, a chain of `/P` links, the `ParentTree`'s nodes and entries, resources, operators) counts
  against `MAX_TREE_WORK` for a page and `MAX_DOC_WORK` for a document. The `ParentTree` is
  indexed once for a document (`structure_move.read_number_tree`, shared with `web/tagged_cut.py`)
  and each entry is charged as it is read, so a number tree of 800,000 entries with the page's keys
  missing, or 20,000 forms each naming a key it has not, costs what its entries cost and no more.
  A sequence whose `MCID` is not a non-negative integer with its own slot in the array under its
  key is unowned: the reader never searches for it.
- A file the tree of which MuPDF's table hunt needs (a page whose hunt faults without it) is not
  a case: the hunt reads moved bytes, and the copy fallback (`hunt_failures`) is gone.
- `structure_ignored` (a catalog key `IGNORED_KEY`, `structure_bound.REASONS`) remains for files and
  parts stored before the move, whose tree was dropped for its cost then; new uploads never have
  it. `structure_unread` is gone with the count it reported.

Measured 2026-12-07: a render and a structure text pass of a 100,000-listing page that alternates
two elements 4,000 times took 3.9 s and 4.4 s with the tree under `/StructTreeRoot` and 0.01 s each
once it is moved. Every hostile file of reviews 109, 111, 112 and 113 is moved at upload and its
pages converted in the time its stripped file takes (the table is in the wave-15 result, T1h).

**A real paper over the page budget** (measured 2026-11-19 on a public 23-page, 11.8 MB paper
from the development set, the one real file the corpus work found refused by it). One page
inflates to 71.5 MiB (the next largest 2.9 MiB; the document 77.5 MiB, under its budget). The
page holds one content stream, two forms that inflate to about 31 and 41 MiB, 8 pictures and
18 fonts, no annotations. The check that refuses it is the page budget of
`content_budget.check`, reached first from the upload probe (`web/pdf_probe.py`) and again from
`layout.analyze`; the person is told what every `content_too_large` file is told ("...is too
large to read: a page of it, or the file as a whole, holds far more drawing instructions than a
course document does. Save it as a PDF again (Print to PDF makes a simpler file), or split it
into parts, and upload that."). The smallest budget that accepts it is 72 MiB, and the count
itself is cheap there (the probe's check passes in 0.2 s, 64 MB), but a second limit then
stops the page: the layout step's own child process (`access.PROBE_MEMORY_BYTES`, 768 MB plus
twice the file) refuses it as `too_complex` ("the PDF needs more memory than a page may use"),
and at 1024 MB the child dies ("could not be rendered"). With both raised (72 MiB and 1536 MB)
`layout.analyze` of the document took 102 to 106 s on one CPU of that box and the converting
process peaked at 1.32 GB, with a 1.12 GB child beside it: well past the 0.4 to 0.9 GB that
docs/deploy-railway.md plans for one conversion. The budget stays at 32 MiB. A budget that
admits this paper would have to come with a memory plan for the layout child.

Not bounded by the budget, and what stops each (measured 2026-11-19 on a box running 3 to 5
times slower than normal, with generated files; times are as measured there):

- **One form drawn many times.** A form is counted once per page, but each `Do` runs it
  again. A 1 MB form of white space drawn 300 times (5.4 KB file) took the upload probe 11.5 s,
  600 times 21.8 s, 1000 times 38.1 s, with 69 MB of memory in every case. The probe's own
  limit stops it: past `INSPECT_TIMEOUT_S` (30 s) the upload is refused as `unreadable`
  ("could not be opened. It may be damaged."), and the address-space cap of 768 MB bounds
  memory. A file the probe takes is converted inside the job's time limit (180 s and 30 s a
  page): the 600-draw file took 141.8 s in a conversion with the model steps stubbed (child
  peak 105 MB), and a slower one ends with the time-limit message. Bounding the draws
  themselves needs the drawing operators counted, which means scanning every page's content
  for them; the three limits above are what stop a larger file until then.
- **A stored document opened on the review screen.** The page picture is made from the stored
  upload in the probe's child (`web/page_images.py`), which has the same 768 MB cap and its
  own time limit, `RENDER_TIMEOUT_S` (20 s). The same 600-draw file took 9.0 s and 78 MB; the
  1000-draw file took 14.2 s, though the upload refuses it. A render past the limit gives
  "The image could not be made." (503) for that picture and leaves the review screen working.
  A stored document was taken by the probe first, so its render is no longer than its probe.
- **MuPDF's repair path.** A file with no usable cross-reference table is rebuilt by
  scanning for objects, including every object stream. A file that lists 80,000 objects took
  the probe 11.6 s and 85 MB; 200,000 objects (451 KB), 4 million objects in one stream
  (9.3 MB) and 4 million across 2,000 streams (17 MB) did not finish in 40 s and were
  killed at the probe's 30 s limit in the app: refused as `unreadable`, with memory
  under 90 MB at the point of the kill. The upload size limit and the probe's time limit and
  address-space cap are the bounds; no code of its own.

### Hostile-input set

`tests/workflows/hostile_set.py` lists 36 files made to hurt the app (oversized pages and
pictures, page counts, broken and encrypted PDFs, scripts and markup planted in text,
properties and links, text that instructs a model, zips that leave their folder or lie
about their size, LaTeX that loops or reaches for a file of the host) with the one way each
must end, and `tests/workflows/test_wf49_hostile_input.py` runs them through the app under
production's size limits, the LaTeX ones under bubblewrap and under Landlock (docs/eval.md,
"The hostile-input set").

The set found one missing limit, on how far a page's content inflates (F-559): its file is
now refused at upload by the content budget (above).

### Output escaping

Jinja autoescape is on for every template. Everything a model or a PDF controls and that
reaches the converted file passes through `html.escape` or is rebuilt from a parsed tree:
MathML is parsed with defusedxml (no DTDs or entities), checked against an element allowlist
and re-serialised, never pasted; link targets from a PDF must be http, https or mailto
(`core.types.Link`); language tags must match a BCP 47 pattern; LaTeX is checked against a
command allowlist before conversion. `test_audit_escaping.py` fills **every** free-text field
(title, headings, paragraphs, list markers, captions, alt text, long descriptions, table cells
and captions, equation labels, speech, LaTeX, MathML, notices, the source note, the language)
with markup that would run script or break out of an attribute, renders the document, and
parses the result: no script-capable element, no event handler, no URL that is not an ordinary
link, images only as `data:image/png`. It also feeds 12 hostile MathML strings (entity
bombs, an external entity, `mglyph`, `annotation-xml`, `maction`, XLink, style URLs) to the
sanitizer and to the renderer, and shows the review screen hostile alt text and LaTeX.

Text a person cannot see never becomes content, so it cannot carry instructions into a
prompt through the page's rows: render mode 3, 5 % opacity or less, under 2 pt, in the color
of the background (white on white, navy on a navy box), or painted over (`docs/layout.md`,
"Hidden text and page types"). The glyph context of an equation's line skips the first three
kinds only.

PDF text reaches a model only inside a fenced context field. The model has no tools and no
way to act; its output is validated as above. A prompt injection in a PDF can at worst make
a wrong alt text or equation, which the instructor reviews.

### Privacy, retention and erasure

- Logs carry event names, ids, counts and category codes only. A key denylist drops anything
  that names content, exception messages are never logged (type and code location only),
  uvicorn's access log is off, and third-party libraries cannot write below WARNING; the
  Anthropic and OpenAI SDKs' `*_LOG=debug`, which would print request bodies, is switched off
  at start. Events, error aggregates and quota rows have no free-text column.
  `test_audit_privacy.py` runs a canary document (a marker in the PDF text, file name, LaTeX,
  alt text, caption, heading and an error message) through upload, conversion, review,
  download, failure and deletion and finds the markers in no log record, stdout line, cookie,
  response header, event, aggregate or quota row. `test_web_ops.py` does the same for logs
  alone.
- Retention: 24 hours by default (`RETENTION_HOURS`), 7 days when the person checks "Keep for 7 days" (or sets it as the default on the Account page), 30 days with the opt-in checkbox. A document past its time
  answers 404 immediately, and the hourly purge (cron, with the worker as a backstop) deletes
  the job, its blobs and review edits. `test_audit_privacy.py` moves a clock through the
  upload route, the job page and the cron endpoint to check 23 h 59 min, 24 h 1 min, 29 days
  and 30 days 1 min. "Delete now" removes the same rows at once.
- The same clock covers what is made from a document: a large file kept while its pages are
  chosen (`pending_uploads`, `RETENTION_HOURS` after it was made), the answer page of a
  multi-file upload (`upload_results`, an hour after it was made) and the sample document. Usage
  events are deleted after 400 days or with the person. The keyed hash kept for the rest of
  the day after an account is deleted (so the day's limits are not reset) is deleted the next
  day. Accounts, the daily spend and quota counters and the content-free aggregates are kept
  until a person deletes the account (counters and aggregates hold no content or link to
  them). Details: docs/operations.md, "Retention".
- Problem reports (`reports` table, "Report this item" and the stopped job's report line): ids,
  the item's kind and page, a failure code, the pipeline version and up to 1,000 typed
  characters; no picture and no item text. Written by the owner or a person with the Review
  right (5 per 10 minutes per account), read by admins only at `/admin/reports`, text escaped
  and never made a link. Deleted 30 days after being closed, 180 days after being made whatever
  the state, and with the sender's account (`ops.retention.purge_closed_reports`,
  `purge_old_reports`, `erase_user`). The privacy page states the numbers from
  `web.reports`.
- Erasure of a person (`readablestem users delete EMAIL --yes`, or the person's own "Delete my
  account", `ops.retention.erase_user`)
  removes their jobs, blobs, review edits, courses and notation, events, sign-in identities,
  quota rows (with the person's daily model spend) and the user. Only content-free aggregates and
  global daily spend remain, and one ledger row (`erasure_ledger`: a SHA-256 of the random user id
  and the time) so that restoring a backup can erase the account again (`readablestem ops
  replay-erasures`, docs/operations.md "Backups and restore"). The ledger cannot be turned back into
  a person; its limit is the window after the newest dump if the whole database is lost. A test
  fails when a table with a user id is added without being listed there.
- **What deletion does not reach:** Postgres keeps dead rows until vacuum; the daily database
  backups hold every document that existed when they ran (the `backup` service on Railway keeps
  the last 6 dumps, no point-in-time recovery, so up to about a week after a deletion); Railway's
  own request logs hold URLs (job ids, and for one moment an OAuth `code`) and client
  addresses, for a time that depends on the plan; and the model provider's copy (below).

### Where document data goes

| Recipient | What | How long |
|---|---|---|
| Railway (the web service, Railway Postgres and the `backup` volume) | The PDF, results and HTML while retained; sessions; logs without content | Until the retention time; backups up to about a week more |
| The model provider (`MODEL_PROVIDER`; production's is in `src/readablestem/ops/production.profile.toml`) | What `web/recipients.py` `sent_material` lists for the settings: always, images cut from the page (equations and figures) with a short fenced piece of nearby text, and the review screen's regions and table cells (below); tables with `FEATURE_TABLES`; a course's notation with `FEATURE_NOTATION_MEMORY`; a picture of each scanned or handwritten page the instructor asks to have converted with `FEATURE_IMAGE_PAGES`; a picture of each whole page with its lines of text as a numbered list; a picture of each page the page reader takes, with its text layer, and a 400 dpi close-up of a figure that needs one, with `FEATURE_PAGE_READER` (the same provider, on `PAGE_READER_MODEL`; whole typed pages that hold math, also when they have handwriting or a picture on them; scanned or handwritten pages only when the instructor asks to have them converted, and to the page reader only with `PAGE_READER_SCANS`; typed pages with no math that hold a table or a figure, or characters the file gives no reading for, only with `PAGE_READER_NO_MATH_PAGES`, which is off; `docs/page-reader.md`). No file name, no email, not the PDF file. A production start is refused while a setting that sends one of these is on and the privacy page does not state it with its date, or before the day the page says the sending starts (`ops.launch.sent_material_problems`) | OpenAI: requests are sent with `store=False`. Anthropic: per its published policy, deleted from its systems within 30 days (longer for material its safety systems flag); zero retention only by agreement |
| A handwriting reader (`MATH_READER_CLAUDE_ENABLED`, `MATH_READER_OPENAI_ENABLED`; off; the pipeline calls one only when `IMAGE_PAGES_SECOND_READER` names it, and in the hosted conversion child only the local reader can run) | One tight crop of an expression, no text | Anthropic: deleted within 30 days (longer if flagged). OpenAI: sent with `store=False`. Turning one on can add a recipient to this table and to the privacy page (`docs/math-readers.md`). The local reader (`MATH_READER_LOCAL_ENABLED`) runs in the conversion child, sends nothing and adds no recipient |
| Langfuse (only if tracing is on) | Timings, model names, token counts, costs, error categories, random ids; payloads are masked | Set in the Langfuse project |

Two review actions send the model provider the same kind of material after the conversion has
finished (T3-5, T3-11): marking a region of a page as an equation sends its image with the
short fenced piece of nearby text, and "Read this cell with the model" sends the cell's image.
Nothing else leaves the server, they are the same "what is sent" as the table above, and they
are under the same spend caps (docs/web.md, "What the model costs here").

The privacy page's wording for the model provider is the beta wording.
What is known as of the audit is above; re-read the provider's policy page on the day of
launch. No zero-data-retention agreement is requested for the beta. A document deleted here
can remain at the provider for up to 30 days.

## Pre-launch audit: findings

This section and "Scanners" are a dated record of the audit, kept as history: the numbers and addresses in them are those of 2026-10-14 and are not re-measured. The current limits are in "Uploads and abuse limits".

Audit date 2026-10-14, branch `feat/launch-audit`, from `feat/public-proof`. Findings 1 to 6
have regression tests; 7 to 9 are wording.

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | Medium | No rate limit anywhere: sign-in starts and callbacks, uploads (each non-PDF still costs a probe process) and the cron token were unlimited | Per-address and per-person limits (`web/abuse.py`), 429 page with `Retry-After`; `test_audit_ratelimit.py` |
| 2 | Medium | One person could queue or keep any number of documents (bounded only by the daily page count, which one-page files stretch) | Caps of 10 waiting or running and 40 kept (waiting or running is now 30 invited, 10 open tier); `test_audit_uploads.py` |
| 3 | Low | The three child processes that read untrusted PDFs inherited the server's whole environment (session secret, API keys, database URL) | `core/childenv.py`: a minimal environment; `test_audit_uploads.py` |
| 4 | Low | Setting `ANTHROPIC_LOG=debug` or `OPENAI_LOG=debug` makes the SDKs log whole request bodies (document text and images); the Anthropic logger was not clamped | Variables removed and the loggers clamped at start; `test_audit_privacy.py` |
| 5 | Low | The session cookie had no `__Host-` prefix in production | Prefix in production; `test_audit_headers.py` |
| 6 | Low | No `Cross-Origin-Resource-Policy` | Added; `test_audit_headers.py` |
| 7 | Low | The privacy page did not say that a document deleted here can remain with Anthropic for up to 30 days | Stated; the wording is final for the beta |
| 8 | Info | The privacy page had no "how it is protected", "where it is processed" or "changes" section, and the terms had no accounts, institution or changes section | Sections added; the defaults are now the wording |
| 9 | Info | SECURITY.md names a different email address (outlook) from the project metadata (gmail) | Left for Harish to confirm (on 2026-11-04 SECURITY.md and `pyproject.toml` name the same address) |

Checked and found sound (tests added as regression guards, no code change): headers on
every response kind; CSRF on every state-changing route; owner checks and IDOR on all 29
routes that take an id; admin routes; session fixation and cross-copy sign-out; dev login in
production; Microsoft tenant and Google allowlist behavior; size, page and probe limits
including a 1 GiB decompression bomb; hostile PDFs; file name handling; escaping of every
model and PDF field; no document content in logs, events, aggregates, cookies or headers;
the retention clock and erasure; no 500 for junk in any parameter of any route.

## Scanners

| Tool | Result |
|---|---|
| `uv audit` (lockfile, 89 packages) | No known vulnerabilities, no adverse project statuses |
| `pip-audit` on the exported lockfile | No known vulnerabilities |
| `bandit -r src` | 0 high, 9 medium, 55 low (triage below) |
| `ruff check --select S src` | 43 findings, the same set as bandit plus asserts (triage below) |
| `semgrep` (`p/python`, `p/secrets`, `p/flask`, `p/owasp-top-ten`; 265 rules, 224 files, including the Dockerfile and deploy script) | 2 findings, both false positives |
| Secrets in history | A regex scan of every added line in 695 commits (keys, tokens, private keys, connection strings with passwords, Google client secrets) found only the placeholders that tests use to prove secrets are not printed |

Triage of what the scanners reported:

| Rule | Where | Verdict |
|---|---|---|
| B704 / S704 `Markup` (4) | `web/mathml.py`, `routes/review.py`, `web/table_card.py` (2) | False positives: each wraps the output of the allowlisting serialisers (`sanitize_mathml`, `render_table`, `text_html`), not raw input; covered by `test_audit_escaping.py` |
| B314 / S314 `xml.etree` parse (3) | `eval/equations.py`, `gold/openstax.py` | Real pattern, not reachable from the server: developer tools parsing the project's own gold data. Every parse on the server path uses defusedxml with DTDs forbidden |
| B405 `xml.etree` import (13) | `pipeline/*`, `web/*` | False positives: the import builds elements or provides types; parsing goes through defusedxml |
| B310 / S310 `urlopen` (2) | `eval/render.py`, `gold/openstax.py` | Developer tools fetching fixed https sources; not part of the server |
| B603, B607, B404, S603, S607 `subprocess` (10) | `uploads.py`, `page_images.py`, `layout.py`: fixed argv, `sys.executable`, no shell, the PDF over stdin, minimal environment. `proof/*`, `eval/reproduce.py`: developer tools | False positives for the server; developer tools run only on the developer's machine |
| B105 / S105 hardcoded password (13) | `pipeline/vendor/rapid_table.py`, `core/notation.py`, `web/compare.py`, others | False positives: variables named `token` that hold text tokens, and the OAuth `code_challenge_method` constant |
| B311 / S311 `random` (6) | evaluation sampling, retry back-off in `models/openai_client.py` | False positives: no token, id or secret is made with `random` (ids use `uuid4`, tokens use `secrets`) |
| B101 / S101 `assert` (5) | exception-handler type narrowing | False positives: not used for authorisation or validation |
| semgrep `plaintext-http-link` (2) | `web/demo/index.html` | False positive: the Creative Commons license link inside the OpenStax attribution the license requires; a link, not a resource |

## Residual risks, accepted for the beta

- Word and PowerPoint input puts LibreOffice, a large C++ program, in front of files from
  the internet. The checks, the limits and the unreachable proxy reduce that and do not remove
  it: a bug in LibreOffice's own parsers is contained by the child's confinement, limits and
  timeout, not prevented. Turning `OFFICE_INPUT_ENABLED` off, or not installing LibreOffice
  (the production image does not unless built with it), removes the exposure.
- The emailed sign-in link (when it is switched on) is in a URL: Railway's request logs and
  the recipient's mail provider hold it until it expires or is used, and anyone who reads the
  mailbox can sign in.
- Rate limits and the upload gate are per instance and in memory.
- LaTeX source (when `FEATURE_LATEX_SOURCE` is on) puts LaTeXML, a Perl program, in front of files from the
  internet. The sandbox contains it; a flaw in bubblewrap or in the kernel's namespaces is not
  prevented by anything here. The lint is not a defence. The image has the distribution's LaTeXML, so
  a security update of it arrives with the next build (`apt`, not pinned).
- `/healthz/ops` is public and has no rate limit: it reads two rows and a sum of stored sizes, and answers with the status word `ok` or `stale` and nothing else (no task name, no count, no path, no version). Which task is late, the stored and allowed megabytes and the last sandbox probe result (`sandbox`: check names and one-word answers) are admin only (`/admin/health`, the admin page), so an outside reader learns neither which isolation layers exist nor when a backup stopped. Scheduled-task failures are found by a GitHub Actions job
  that stops after 60 days without a commit to the public repository, unless re-enabled.
- The session cookie is readable by its owner (signed, not encrypted).
- A copy of the converted HTML opened from disk has no CSP; it is built to need none.
- Ingress is the public internet; nothing here is behind an identity-aware proxy.
- Deleted documents live on in the database's dead rows and in the daily backups for up to about a week (the last 6 dumps are kept),
  and at the model provider for up to 30 days.
- Prompt injection in a PDF can degrade a conversion (not leak or act); review catches it.
- A compromised parser child (`sandbox.confined`, "Uploads and abuse limits") still runs as the
  web process's user. It can connect to a pathname Unix socket that user may open (none is
  served in the image), and LibreOffice's child can make socket files in `/tmp`; before
  Landlock ABI 6 it could signal the user's processes; it can
  read the system trees, the interpreter's folders and the model folder; the conversion child
  of a LaTeX or Word source job can write in this process's cgroup folder (its own sandbox
  makes its cgroup there). Its CPU, memory and time are bounded by its own limits, as before.
  Where Landlock or seccomp is missing the child starts unconfined; the probe fails there.
- pandoc run on our own HTML for the Word export (`pipeline/export_docx.py`) is not confined:
  its input is the converted HTML, not the upload, and pandoc is written in a memory-safe
  language.
- The Google binding (`sub` per address) holds from the migration (d2b6e8a41c57) for a user
  with no linked address. For a user who has one, the migration cannot tell which address an
  older identity row signed in with, so each address is bound at its next Google sign-in.

## How to report a problem

Follow [SECURITY.md](../SECURITY.md): GitHub private vulnerability reporting first, otherwise
email the address given there with "ReadableSTEM security" in the subject. Test against a local
checkout, use a synthetic PDF, and do not touch other people's documents. If you find a
document of yours somewhere it should not be, say which page it was on and when; the
maintainer can then check the logs, which hold ids and times but never content.
